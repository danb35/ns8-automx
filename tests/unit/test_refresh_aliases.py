#
# Copyright (C) 2026 Dan Brown
# SPDX-License-Identifier: GPL-3.0-or-later
#
# imageroot/bin/refresh-aliases: which domains' aliases go into the map,
# now that resolve_aliases can be set per domain (DESIGN.md 12, 0.4).

import importlib.machinery
import json
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(REPO_ROOT, "imageroot", "pypkg"))
sys.path.insert(0, HERE)
import stub_agent  # noqa: E402

os.environ.setdefault("AGENT_INSTALL_DIR", os.path.join(REPO_ROOT, "imageroot"))

_agent = stub_agent.build()
with mock.patch.dict(sys.modules, {"agent": _agent}):
    _loader = importlib.machinery.SourceFileLoader(
        "refresh_aliases", os.path.join(REPO_ROOT, "imageroot", "bin", "refresh-aliases")
    )
    _spec = importlib.util.spec_from_loader("refresh_aliases", _loader)
    refresh = importlib.util.module_from_spec(_spec)
    _loader.exec_module(refresh)

ADDRESSES = [
    {"local": "fred.flintstone", "atype": "wildcard", "destinations": [{"dtype": "user", "name": "fred"}]},
]


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        patcher = mock.patch.object(refresh.state, "STATE_DIR", self.tmpdir.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def build(self, settings, domains_state):
        refresh.state.save_settings(settings)
        refresh.state.save_domains(domains_state)
        agent = stub_agent.build(
            tasks_run=lambda agent_id, action, data, **kw: {"exit_code": 0, "output": {"addresses": ADDRESSES}},
        )
        with mock.patch.object(refresh, "agent", agent):
            return refresh.build("mail1", {"a.example", "b.example"}), agent

    def test_default_on_maps_every_enabled_domain(self):
        alias_map, _agent = self.build({}, {"a.example": {"enabled": True}, "b.example": {"enabled": True}})
        self.assertEqual(alias_map, {"fred.flintstone@a.example": "fred", "fred.flintstone@b.example": "fred"})

    def test_domain_turned_off_is_left_out(self):
        alias_map, _agent = self.build(
            {},
            {"a.example": {"enabled": True}, "b.example": {"enabled": True, "overrides": {"resolve_aliases": False}}},
        )
        self.assertEqual(alias_map, {"fred.flintstone@a.example": "fred"})

    def test_domain_turned_on_with_the_default_off(self):
        alias_map, _agent = self.build(
            {"resolve_aliases": False},
            {"a.example": {"enabled": True}, "b.example": {"enabled": True, "overrides": {"resolve_aliases": True}}},
        )
        self.assertEqual(alias_map, {"fred.flintstone@b.example": "fred"})

    def test_all_off_asks_the_mail_module_nothing(self):
        alias_map, agent = self.build({"resolve_aliases": False}, {"a.example": {"enabled": True}})
        self.assertEqual(alias_map, {})
        agent.tasks.run.assert_not_called()


class MainTests(unittest.TestCase):
    # main() also notices a mail domain added or removed (ns8-mail publishes
    # no event for either, DESIGN.md 3.2) and reconciles only then.

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        for target, attr, value in (
            (refresh.state, "STATE_DIR", self.tmpdir.name),
            (refresh, "ALIASES_DIR", os.path.join(self.tmpdir.name, "aliases")),
            (refresh, "ALIASES_PATH", os.path.join(self.tmpdir.name, "aliases", "aliases.json")),
            (refresh, "agent", stub_agent.build(
                tasks_run=lambda agent_id, action, data, **kw: {"exit_code": 0, "output": {"addresses": ADDRESSES}},
            )),
        ):
            patcher = mock.patch.object(target, attr, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.reconcile = mock.patch.object(refresh.reconcile, "reconcile_locked", return_value={}).start()
        self.addCleanup(mock.patch.stopall)
        refresh.state.save_settings({})
        refresh.state.save_domains({"a.example": {"enabled": True}, "b.example": {"enabled": True}})

    def serve(self, *domains):
        with open(os.path.join(self.tmpdir.name, "automx.conf"), "w", encoding="utf-8") as f:
            f.write("[automx]\nprovider = ns8.example\ndomains = %s\n\n[global]\nscript = x %%u %%d %%s\n" % ", ".join(domains))

    def run_main(self, info=None, error=None):
        with mock.patch.object(refresh.mail, "get_instance_info", return_value=info, side_effect=error):
            refresh.main()

    def alias_map(self):
        with open(refresh.ALIASES_PATH, encoding="utf-8") as f:
            return json.load(f)

    def test_nothing_changed_does_not_reconcile(self):
        self.serve("a.example", "b.example")
        self.run_main(("mail1", "mail.example", "ad.example", {"a.example", "b.example", "c.example"}))
        self.reconcile.assert_not_called()
        self.assertEqual(set(self.alias_map()), {"fred.flintstone@a.example", "fred.flintstone@b.example"})

    def test_domain_removed_from_mail_reconciles(self):
        self.serve("a.example", "b.example")
        self.run_main(("mail1", "mail.example", "ad.example", {"a.example"}))
        self.reconcile.assert_called_once()
        self.assertEqual(self.alias_map(), {"fred.flintstone@a.example": "fred"})

    def test_enabled_domain_added_back_reconciles(self):
        self.serve("a.example")
        self.run_main(("mail1", "mail.example", "ad.example", {"a.example", "b.example"}))
        self.reconcile.assert_called_once()

    def test_mail_module_gone_reconciles_and_empties_the_map(self):
        self.serve("a.example", "b.example")
        self.run_main(error=refresh.mail.MailNotFound())
        self.reconcile.assert_called_once()
        self.assertEqual(self.alias_map(), {})

    def test_failed_mail_call_changes_nothing(self):
        # A list-domains failure is not "no domains": automx keeps serving.
        self.serve("a.example", "b.example")
        self.run_main(error=RuntimeError("mail list-domains failed"))
        self.reconcile.assert_not_called()
        self.assertFalse(os.path.exists(refresh.ALIASES_PATH))

    def test_failed_reconcile_still_refreshes_the_map(self):
        self.reconcile.side_effect = RuntimeError("boom")
        self.serve("a.example", "b.example")
        self.run_main(("mail1", "mail.example", "ad.example", {"a.example"}))
        self.assertEqual(self.alias_map(), {"fred.flintstone@a.example": "fred"})


if __name__ == "__main__":
    unittest.main()

#
# Copyright (C) 2026 Dan Brown
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Secrets in task records (issue #82). ns8-core keeps every task's input,
# output and stderr in Redis for hours. Before storing the input it masks the
# values of keys ending in password, secret, token, key or pass
# (obscureTaskInput() in core/agent/htask.go); output and stderr are stored
# as they are. So:
#
# - automx's own actions must not output a secret, and an input that holds
#   one must use a masked suffix;
# - every action automx starts on another module puts that module's output
#   in Redis, so each one is listed below with what its output holds. A new
#   call fails this test until its output has been checked and listed.

import glob
import json
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
IMAGEROOT = os.path.join(HERE, "..", "..", "imageroot")

# Action -> what its output holds, checked against the module's source.
REVIEWED_CALLS = {
    # ns8-mail
    "list-domains": "mail domains and their flags",
    "list-addresses": "addresses and their destinations",
    # ns8-core node and cluster
    "get-fqdn": "the node's host and domain name",
    "bind-user-domains": "nothing",
    # ns8-traefik
    "set-route": "the route as set",
    "get-route": "a route's host, path and URL",
    "delete-route": "nothing",
    # Holds the certificate's PRIVATE KEY, in clear. Called only when the
    # material render-automx-conf already holds cannot be reused (its
    # held_signing()), and only while profile signing is on. Removing the
    # copy left in Redis needs ns8-traefik to seal its output.
    "get-certificate": "certificate chains with their private keys",
    # ns8-dnshelper: DNS data and policy answers, never provider credentials
    "has-zone": "zone and access answers",
    "get-records": "DNS records",
    "append-records": "the records changed",
    "set-records": "the records changed",
    "delete-records": "the records changed",
}

# Actions automx must never start: their output holds a secret automx can
# do without. ns8-mail's get-configuration returns the user domain's
# descriptor with its LDAP bind password; automx reads the hostname and
# user domain from Redis instead (automx/mail.py).
FORBIDDEN_CALLS = {"get-configuration", "reveal-master-credentials"}

# Wrappers in the agent package that start a task, by the action they run
AGENT_HELPERS = {"set_route": "set-route", "get_route": "get-route", "bind_user_domains": "bind-user-domains"}

SECRET_NAME = re.compile(r"password|passwd|secret|token|key|pass$|credential", re.I)
MASKED_SUFFIXES = ("password", "secret", "token", "key", "pass")


def sources():
    paths = glob.glob(os.path.join(IMAGEROOT, "pypkg", "automx", "*.py"))
    paths += glob.glob(os.path.join(IMAGEROOT, "bin", "*"))
    paths += glob.glob(os.path.join(IMAGEROOT, "actions", "*", "[0-9]*"))
    paths += glob.glob(os.path.join(IMAGEROOT, "events", "*", "[0-9]*"))
    paths += glob.glob(os.path.join(IMAGEROOT, "update-module.d", "*"))
    for path in sorted(paths):
        # Files only: other tests' imports leave __pycache__ directories
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            yield path, f.read()


def code(text):
    """text without comment lines, so a mention in prose is not a call"""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def called_actions():
    found = {}
    for path, text in sources():
        text = code(text)
        names = re.findall(r"""\baction\s*=\s*["']([a-z0-9-]+)["']""", text)
        names += re.findall(r"""\b_call\(\s*\w+,\s*["']([a-z0-9-]+)["']""", text)
        names += [action for helper, action in AGENT_HELPERS.items() if re.search(rf"\bagent\.{helper}\(", text)]
        for name in names:
            found.setdefault(name, set()).add(os.path.relpath(path, IMAGEROOT))
    return found


def schema_properties(schema, prefix=""):
    """Every property name in a JSON schema, with its path."""
    if isinstance(schema, dict):
        for name, sub in (schema.get("properties") or {}).items():
            yield prefix + name, name
            yield from schema_properties(sub, prefix + name + ".")
        for key in ("items", "additionalProperties"):
            if isinstance(schema.get(key), dict):
                yield from schema_properties(schema[key], prefix + "[]." if key == "items" else prefix)
        for key in ("oneOf", "anyOf", "allOf"):
            for sub in schema.get(key) or []:
                yield from schema_properties(sub, prefix)
        for sub in (schema.get("definitions") or {}).values():
            yield from schema_properties(sub, prefix)


class TaskCallTests(unittest.TestCase):
    def test_the_scan_finds_the_known_calls(self):
        # Guards the scan itself: if it stopped matching, the tests below
        # would pass on nothing.
        found = called_actions()
        for action in ("list-domains", "get-certificate", "has-zone", "set-route"):
            self.assertIn(action, found)

    def test_every_action_started_on_another_module_is_reviewed(self):
        unreviewed = {a: sorted(p) for a, p in called_actions().items() if a not in REVIEWED_CALLS}
        self.assertEqual(
            unreviewed, {},
            "check what these actions output (it is stored in Redis in clear, issue #82) "
            "and list them in REVIEWED_CALLS",
        )

    def test_no_action_whose_output_holds_an_avoidable_secret(self):
        found = called_actions()
        self.assertEqual({a: sorted(found[a]) for a in FORBIDDEN_CALLS if a in found}, {})

    def test_get_certificate_has_a_single_caller(self):
        # automx.signing.fetch(), which render-automx-conf calls only when
        # the material it holds cannot be reused
        self.assertEqual(called_actions()["get-certificate"], {"pypkg/automx/signing.py"})
        callers = [os.path.relpath(p, IMAGEROOT) for p, text in sources() if "signing.fetch(" in code(text)]
        self.assertEqual(callers, ["bin/render-automx-conf"])


class OwnActionSchemaTests(unittest.TestCase):
    def schemas(self, kind):
        for path in sorted(glob.glob(os.path.join(IMAGEROOT, "actions", "*", f"validate-{kind}.json"))):
            with open(path, encoding="utf-8") as f:
                yield path.split(os.sep)[-2], json.load(f)

    def test_the_scan_finds_properties(self):
        names = {n for _a, schema in self.schemas("output") for _p, n in schema_properties(schema)}
        self.assertIn("domains", names)

    def test_no_output_field_is_a_secret(self):
        secret = [
            f"{action}: {path}"
            for action, schema in self.schemas("output")
            for path, name in schema_properties(schema)
            if SECRET_NAME.search(name)
        ]
        self.assertEqual(secret, [], "core stores task output in Redis unmasked (issue #82)")

    def test_a_secret_input_has_a_masked_name(self):
        unmasked = [
            f"{action}: {path}"
            for action, schema in self.schemas("input")
            for path, name in schema_properties(schema)
            if SECRET_NAME.search(name) and not name.lower().endswith(MASKED_SUFFIXES)
        ]
        self.assertEqual(unmasked, [], "core masks only input keys ending in " + ", ".join(MASKED_SUFFIXES))


if __name__ == "__main__":
    unittest.main()

#
# Copyright (C) 2026 Dan Brown
# SPDX-License-Identifier: GPL-3.0-or-later
#
# automx.service must keep trying to start until it can. Found on a real
# node, 2026-12-18: after a reboot the render failed with a 404 because the
# mail module's agent was not up yet, systemd's default start limit was used
# up within seconds, and automx stayed down for 22 hours (DESIGN.md 4.1).

import os
import re
import shlex
import stat
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
UNITS = os.path.join(HERE, "..", "..", "imageroot", "systemd", "user")


def read_unit(name):
    """[(section, key, value)] of a unit file, continuation lines joined."""
    with open(os.path.join(UNITS, name), encoding="utf-8") as f:
        text = "\n".join(line for line in f.read().splitlines() if not line.startswith(("#", ";")))
    entries = []
    section = None
    for line in text.replace("\\\n", " ").splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line.strip("[]")
        elif line:
            key, value = line.split("=", 1)
            entries.append((section, key, value))
    return entries


def values(name, section, key):
    return [v for s, k, v in read_unit(name) if (s, k) == (section, key)]


class StartLimitTests(unittest.TestCase):
    def test_automx_retries_without_limit_at_a_slow_pace(self):
        self.assertEqual(values("automx.service", "Service", "Restart"), ["always"])
        self.assertEqual(values("automx.service", "Unit", "StartLimitIntervalSec"), ["0"])
        # Without a limit, the default 100ms would be a busy loop.
        (delay,) = values("automx.service", "Service", "RestartSec")
        self.assertGreaterEqual(int(delay), 5)

    def test_timer_restarted_with_automx_has_no_limit(self):
        # PartOf= restarts the timer with every automx restart.
        self.assertEqual(values("automx-aliases.timer", "Unit", "PartOf"), ["automx.service"])
        self.assertEqual(values("automx-aliases.timer", "Unit", "StartLimitIntervalSec"), ["0"])


class StartConditionTests(unittest.TestCase):
    """Runs the ExecCondition= command itself with a stand-in runagent."""

    def condition_status(self, renderer_status):
        (command,) = values("automx.service", "Service", "ExecCondition")
        argv = [arg.replace("$$", "$") for arg in shlex.split(command)]
        with tempfile.TemporaryDirectory() as bindir:
            runagent = os.path.join(bindir, "runagent")
            with open(runagent, "w", encoding="utf-8") as f:
                f.write(f'#!/bin/sh\n[ "$*" = render-automx-conf ] || exit 99\nexit {renderer_status}\n')
            os.chmod(runagent, stat.S_IRWXU)
            env = {"PATH": bindir + os.pathsep + os.environ["PATH"]}
            return subprocess.run(argv, env=env).returncode

    def test_rendered_starts_the_service(self):
        self.assertEqual(self.condition_status(0), 0)

    def test_nothing_to_render_skips_the_start(self):
        with open(os.path.join(UNITS, "..", "..", "bin", "render-automx-conf"), encoding="utf-8") as f:
            nothing = int(re.search(r"^EXIT_NOTHING_TO_RENDER = (\d+)$", f.read(), re.M).group(1))
        self.assertIn(self.condition_status(nothing), range(1, 255))

    def test_any_other_error_is_a_failure_systemd_retries(self):
        # 1 is what an unhandled exception gives; systemd would take it as
        # "skip, don't retry".
        for status in (1, 3, 127, 255):
            with self.subTest(status=status):
                self.assertEqual(self.condition_status(status), 255)


if __name__ == "__main__":
    unittest.main()

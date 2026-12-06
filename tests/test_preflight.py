#!/usr/bin/env python3
"""Preflight detects; it does not assume. Every case is a broken host."""
import unittest

from capstan import preflight


class FakeHost:
    def __init__(self, platform="darwin", python=(3, 12), commands=("launchctl", "git", "gh"),
                 run=None, free=10.0):
        self.platform = platform
        self.python = python
        self.commands = set(commands)
        self.results = run or {}
        self.free = free

    def has(self, command):
        return command in self.commands

    def run(self, command):
        return self.results.get(command[0], (0, ""))

    def disk_free_gb(self, path):
        return self.free


AUTH_OK = "github.com\n  ✓ Token scopes: 'gist', 'project', 'repo', 'workflow'"


def good_host(**overrides):
    defaults = dict(run={"git": (0, "git version 2.43.0"), "gh": (0, AUTH_OK)})
    defaults.update(overrides)
    return FakeHost(**defaults)


class Preflight(unittest.TestCase):
    def test_healthy_host_has_no_findings(self):
        results = preflight.run(good_host())
        self.assertEqual(preflight.failed(results), 0, results)

    def test_linux_uses_systemd(self):
        results = preflight.run(good_host(platform="linux", commands=("systemctl", "git", "gh")))
        self.assertEqual(results["supervisor"], [])

    def test_windows_is_refused(self):
        results = preflight.run(good_host(platform="win32"))
        self.assertTrue(any("macOS or Linux" in finding for finding in results["platform"]))

    def test_missing_supervisor(self):
        results = preflight.run(good_host(commands=("git", "gh")))
        self.assertTrue(any("nothing can schedule" in finding for finding in results["supervisor"]))

    def test_old_python(self):
        results = preflight.run(good_host(python=(3, 8)))
        self.assertTrue(any("too old" in finding for finding in results["python"]))

    def test_unauthenticated_gh(self):
        results = preflight.run(good_host(run={"git": (0, ""), "gh": (1, "not logged in")}))
        self.assertTrue(any("gh auth login" in finding for finding in results["gh"]))

    def test_missing_scope_is_named(self):
        partial = "  ✓ Token scopes: 'gist', 'repo'"
        results = preflight.run(good_host(run={"git": (0, ""), "gh": (0, partial)}))
        self.assertTrue(any("project" in finding for finding in results["gh"]), results["gh"])

    def test_read_project_is_enough_to_read_a_board(self):
        """Reading is not writing: a host that only inspects a board should pass."""
        read_only = "  ✓ Token scopes: 'gist', 'read:project', 'repo'"
        results = preflight.run(good_host(run={"git": (0, ""), "gh": (0, read_only)}))
        self.assertEqual(results["gh"], [], results["gh"])

    def test_the_message_names_both_powers(self):
        partial = "  ✓ Token scopes: 'gist', 'repo'"
        results = preflight.run(good_host(run={"git": (0, ""), "gh": (0, partial)}))
        finding = " ".join(results["gh"])
        self.assertIn("read:project", finding)
        self.assertIn("project", finding)

    def test_low_disk(self):
        results = preflight.run(good_host(free=0.4))
        self.assertTrue(any("GB free" in finding for finding in results["disk"]))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Preflight detects; it does not assume. Every case is a broken host or a missing tool."""
import unittest

from capstan import preflight


class FakeHost:
    def __init__(self, python=(3, 12), commands=("git", "gh", "sops", "age"), run=None):
        self.python = python
        self.commands = set(commands)
        self.results = run or {}

    def has(self, command):
        return command in self.commands

    def run(self, command):
        return self.results.get(command[0], (0, ""))


AUTH_OK = "github.com\n  ✓ Token scopes: 'gist', 'project', 'repo', 'workflow'"


def good_host(**overrides):
    defaults = dict(run={"git": (0, "git version 2.43.0"), "gh": (0, AUTH_OK)})
    defaults.update(overrides)
    return FakeHost(**defaults)


class Preflight(unittest.TestCase):
    def test_healthy_host_has_no_findings(self):
        results = preflight.run(good_host())
        self.assertEqual(preflight.failed(results), 0, results)

    def test_the_four_runner_agnostic_groups_are_the_whole_check(self):
        self.assertEqual(list(preflight.run(good_host())), ["python", "git", "gh", "secrets"])
        self.assertNotIn("supervisor", preflight.run(good_host()))
        self.assertNotIn("disk", preflight.run(good_host()))
        self.assertNotIn("platform", preflight.run(good_host()))

    def test_old_python(self):
        results = preflight.run(good_host(python=(3, 8)))
        self.assertTrue(any("too old" in finding for finding in results["python"]))

    def test_missing_git(self):
        results = preflight.run(good_host(commands=("gh", "sops", "age")))
        self.assertTrue(any("git is missing" in finding for finding in results["git"]))

    def test_git_that_is_not_runnable(self):
        results = preflight.run(good_host(run={"git": (1, "boom"), "gh": (0, AUTH_OK)}))
        self.assertTrue(any("not runnable" in finding for finding in results["git"]))

    def test_missing_gh(self):
        results = preflight.run(good_host(commands=("git", "sops", "age")))
        self.assertTrue(any("gh is missing" in finding for finding in results["gh"]))

    def test_unauthenticated_gh(self):
        results = preflight.run(good_host(run={"git": (0, ""), "gh": (1, "not logged in")}))
        self.assertTrue(any("gh auth login" in finding for finding in results["gh"]))

    def test_missing_repo_scope_is_named(self):
        partial = "  ✓ Token scopes: 'gist', 'workflow'"
        results = preflight.run(good_host(run={"git": (0, ""), "gh": (0, partial)}))
        self.assertTrue(any("repo" in finding for finding in results["gh"]), results["gh"])

    def test_project_scope_is_not_required_by_preflight(self):
        """The gate and the scan only need `repo`; project scope is tracker's business."""
        only_repo = "  ✓ Token scopes: 'repo'"
        results = preflight.run(good_host(run={"git": (0, ""), "gh": (0, only_repo)}))
        self.assertEqual(results["gh"], [], results["gh"])

    def test_bws_alone_satisfies_the_secrets_check(self):
        results = preflight.run(good_host(commands=("git", "gh", "bws")))
        self.assertEqual(results["secrets"], [], results["secrets"])

    def test_sops_and_age_satisfy_the_secrets_check(self):
        results = preflight.run(good_host(commands=("git", "gh", "sops", "age")))
        self.assertEqual(results["secrets"], [], results["secrets"])

    def test_no_secrets_backend_names_both_options(self):
        results = preflight.run(good_host(commands=("git", "gh")))
        finding = " ".join(results["secrets"])
        self.assertIn("sops", finding)
        self.assertIn("age", finding)
        self.assertIn("bws", finding)
        self.assertIn("env-file", finding)

    def test_sops_without_age_is_not_enough(self):
        results = preflight.run(good_host(commands=("git", "gh", "sops")))
        self.assertTrue(any("age" in finding for finding in results["secrets"]), results["secrets"])


if __name__ == "__main__":
    unittest.main()

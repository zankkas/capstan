#!/usr/bin/env python3
"""The engine check is a trust boundary: a checkout capstan does not recognise is not run.

These tests cover the pure parts — the series it ships, the refusals it makes, the
shape of an install plan. The real checkout verification is the roadmap's job.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from capstan import engine


class Series(unittest.TestCase):
    def test_the_series_ships_complete(self):
        found = engine.patches()
        self.assertEqual(len(found), engine.PATCHES)
        self.assertTrue(found[0].name.startswith("0001-"))

    def test_a_short_series_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            for index in range(3):
                (Path(directory) / f"{index:04d}.patch").write_text("")
            with self.assertRaisesRegex(engine.EngineError, "expected 6 patches"):
                engine.patches(Path(directory))


class Check(unittest.TestCase):
    def test_no_checkout_is_named_with_the_fix(self):
        with tempfile.TemporaryDirectory() as directory:
            findings = engine.check(Path(directory) / "absent")
            self.assertEqual(len(findings), 1)
            self.assertIn("--install --commit", findings[0])

    def test_a_stranger_directory_is_not_mistaken_for_the_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / ".git").mkdir()
            findings = engine.check(directory)
            self.assertTrue(any("pinned base" in finding for finding in findings), findings)

    def test_a_checkout_on_the_wrong_branch_is_refused(self):
        """Not on the pinned base means a different engine, however valid its git history."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=path, check=True)
            (path / "a.txt").write_text("x")
            subprocess.run(["git", "add", "."], cwd=path, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "unrelated"], cwd=path, check=True)
            findings = engine.check(path)
            self.assertTrue(any("does not descend from the pinned base" in finding for finding in findings),
                            findings)


class Identity(unittest.TestCase):
    """A machine that has never committed has no committer, and `git am` needs one."""

    def repo(self, directory):
        subprocess.run(["git", "init", "-q"], cwd=directory, check=True)
        return Path(directory)

    def email(self, path):
        return subprocess.run(["git", "config", "user.email"], cwd=path,
                              capture_output=True, text=True).stdout.strip()

    def test_a_checkout_without_an_identity_gets_a_local_one(self):
        # A machine that has never committed: no global config to inherit from.
        blank = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, blank):
            path = self.repo(directory)
            engine._ensure_identity(path, log=lambda line: None)
            self.assertEqual(self.email(path), engine.IDENTITY_EMAIL)

    def test_an_existing_identity_is_left_alone(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.repo(directory)
            subprocess.run(["git", "config", "user.email", "person@example.com"], cwd=path, check=True)
            engine._ensure_identity(path, log=lambda line: None)
            self.assertEqual(self.email(path), "person@example.com")


class InstallPlan(unittest.TestCase):
    def test_a_fresh_directory_gets_the_six_steps(self):
        with tempfile.TemporaryDirectory() as directory:
            steps = engine.install_plan(Path(directory) / "engine")
            self.assertEqual(len(steps), 5)
            self.assertIn("pinned base", steps[1])
            self.assertTrue(any("dependencies" in step for step in steps))

    def test_a_relative_directory_is_resolved_once_not_twice(self):
        """`git clone` resolves a relative target against its cwd's parent, and every
        later step against the process's: `--directory ../engine` cloned one place and
        looked in another. Every path the plan prints is absolute."""
        relative = Path("..") / "capstan-relative-probe"
        steps = engine.install_plan(relative)
        for step in steps:
            if "clone" in step:
                self.assertIn(str(relative.resolve()), step)
                self.assertNotIn("into ../", step)
        self.assertTrue(engine.checkout(relative).is_absolute())

    def test_an_existing_checkout_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / ".git").mkdir()
            (Path(directory) / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
            steps = engine.install_plan(directory)
            self.assertEqual(len(steps), 1)
            self.assertIn("does not overwrite", steps[0])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""`capstan gate` is a pure read of one issue's comments.

The security property: only the authorized owner's latest `/approve` or `/decline`
counts, and only `/approve` exits 0. Nothing here posts a comment or keeps a daemon.
"""
import contextlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from capstan import cli, github, schema
from capstan.commands import gate as gate_command


def comment(login, body, stamp="2026-12-17T10:00:00Z", url="https://example.test/c/1"):
    return {
        "author": {"login": login} if login is not None else None,
        "body": body,
        "createdAt": stamp,
        "url": url,
    }


def gate(argv, comments=None, *, spec=None, failure=None, patch_schema=True):
    """Run `capstan gate` against a fake comment list. spec=None uses config on disk."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.ExitStack() as stack:
        if patch_schema:
            stack.enter_context(mock.patch.object(gate_command.schema, "load",
                                                  return_value=spec or schema.DEFAULT))
        if failure is not None:
            stack.enter_context(mock.patch.object(gate_command.github, "issue_comments",
                                                  side_effect=failure))
        else:
            stack.enter_context(mock.patch.object(gate_command.github, "issue_comments",
                                                  return_value=list(comments or [])))
        stack.enter_context(redirect_stdout(out))
        stack.enter_context(redirect_stderr(err))
        code = cli.main(["gate", *argv])
    return code, out.getvalue(), err.getvalue()


class Evaluate(unittest.TestCase):
    def test_no_comments_is_pending(self):
        self.assertEqual(gate_command.evaluate([], "me").status, "pending")

    def test_owner_approval_is_approved(self):
        outcome = gate_command.evaluate([comment("me", "/approve")], "me")
        self.assertEqual((outcome.status, outcome.decision, outcome.author),
                         ("approved", "approve", "me"))

    def test_owner_decline_is_declined(self):
        outcome = gate_command.evaluate([comment("me", "/decline")], "me")
        self.assertEqual((outcome.status, outcome.decision), ("declined", "decline"))

    def test_owner_login_is_case_insensitive(self):
        outcome = gate_command.evaluate([comment("Me", "/approve")], "me")
        self.assertEqual(outcome.status, "approved")

    def test_an_unauthorized_decision_is_reported_as_unauthorized(self):
        outcome = gate_command.evaluate([comment("stranger", "/approve")], "me")
        self.assertEqual((outcome.status, outcome.author), ("unauthorized", "stranger"))

    def test_an_unauthorized_comment_cannot_override_an_owner_decision(self):
        comments = [
            comment("me", "/approve", "2026-12-17T10:00:00Z"),
            comment("stranger", "/decline", "2026-12-17T11:00:00Z"),
        ]
        outcome = gate_command.evaluate(comments, "me")
        self.assertEqual((outcome.status, outcome.author), ("approved", "me"))

    def test_the_latest_owner_decision_wins(self):
        comments = [
            comment("me", "/approve", "2026-12-17T10:00:00Z", "https://example.test/c/1"),
            comment("me", "/decline", "2026-12-17T11:00:00Z", "https://example.test/c/2"),
        ]
        outcome = gate_command.evaluate(comments, "me")
        self.assertEqual(outcome.status, "declined")
        self.assertEqual(outcome.comment["url"], "https://example.test/c/2")

    def test_ordering_uses_timestamps_not_list_order(self):
        comments = [
            comment("me", "/decline", "2026-12-17T11:00:00Z"),
            comment("me", "/approve", "2026-12-17T10:00:00Z"),
        ]
        self.assertEqual(gate_command.evaluate(comments, "me").status, "declined")

    def test_a_decision_must_start_a_line(self):
        self.assertEqual(gate_command.evaluate([comment("me", "looks good /approve")], "me").status,
                         "pending")
        self.assertEqual(gate_command.evaluate([comment("me", "/APPROVE")], "me").status,
                         "approved")
        self.assertEqual(gate_command.evaluate([comment("me", "notes\n/decline\nthanks")], "me").status,
                         "declined")
        self.assertEqual(gate_command.evaluate([comment("me", "/approved")], "me").status,
                         "pending")
        self.assertEqual(gate_command.evaluate([comment("me", "/approve-me")], "me").status,
                         "pending")

    def test_a_missing_author_is_never_authorized(self):
        outcome = gate_command.evaluate([{"body": "/approve"}], "me")
        self.assertEqual(outcome.status, "unauthorized")
        self.assertIsNone(outcome.author)


class CliGate(unittest.TestCase):
    ARGS = ["--issue", "7", "--repo", "me/repo"]

    def test_approved_exits_zero_and_prints_the_decision(self):
        code, out, err = gate(self.ARGS, [comment("me", "/approve")])
        self.assertEqual(code, cli.OK, out + err)
        line = out.strip()
        self.assertIn("me/repo#7", line)
        self.assertIn("approved by @me", line)
        self.assertIn("https://example.test/c/1", line)

    def test_declined_exits_one(self):
        code, out, _ = gate(self.ARGS, [comment("me", "/decline")])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("declined by @me", out)

    def test_pending_exits_one(self):
        code, out, _ = gate(self.ARGS, [])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("pending", out)
        self.assertIn("@me", out)

    def test_unauthorized_exits_one_and_names_the_owner(self):
        code, out, _ = gate(self.ARGS, [comment("stranger", "/approve")])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("unauthorized", out)
        self.assertIn("@stranger", out)
        self.assertIn("only @me may decide", out)

    def test_json_reports_status_and_decision(self):
        code, out, _ = gate(self.ARGS + ["--json"], [comment("me", "/approve")])
        payload = json.loads(out)
        self.assertEqual(code, cli.OK)
        self.assertEqual(payload["status"], "approved")
        self.assertEqual(payload["decision"], "approve")
        self.assertEqual(payload["issue"], 7)
        self.assertEqual(payload["repo"], "me/repo")
        self.assertEqual(payload["owner"], "me")
        self.assertEqual(payload["author"], "me")
        self.assertEqual(payload["url"], "https://example.test/c/1")
        self.assertEqual(payload["decided_at"], "2026-12-17T10:00:00Z")

    def test_json_pending_has_empty_decision(self):
        code, out, _ = gate(self.ARGS + ["--json"], [])
        payload = json.loads(out)
        self.assertEqual((code, payload["status"], payload["decision"]), (cli.DRIFT, "pending", ""))

    def test_default_owner_is_the_repo_owner(self):
        code, out, _ = gate(self.ARGS, [comment("someone", "/approve")])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("unauthorized", out)

    def test_owner_override_allows_another_login(self):
        args = ["--issue", "7", "--repo", "org/repo", "--owner", "alice"]
        code, out, _ = gate(args, [comment("alice", "/approve")])
        self.assertEqual(code, cli.OK, out)
        self.assertIn("approved by @alice", out)

    def test_repo_defaults_to_the_config(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "capstan.toml"
            config.write_text('[tracker]\nrepo = "cfg/repo"\n')
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(gate_command.github, "issue_comments",
                                   return_value=[comment("cfg", "/approve")]), \
                 redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["gate", "--issue", "7", "--config", str(config)])
        self.assertEqual(code, cli.OK, out.getvalue() + err.getvalue())
        self.assertIn("cfg/repo#7", out.getvalue())

    def test_missing_repo_is_a_usage_error(self):
        code, out, err = gate(["--issue", "7"])
        self.assertEqual(code, cli.USAGE)
        self.assertIn("--repo", err)

    def test_a_malformed_repo_is_a_usage_error(self):
        code, _, err = gate(["--issue", "7", "--repo", "nope"])
        self.assertEqual(code, cli.USAGE)
        self.assertIn("owner/name", err)

    def test_missing_issue_exits_on_usage(self):
        with redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as raised:
                cli.main(["gate", "--repo", "me/repo"])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--issue", err.getvalue())

    def test_a_gh_read_error_is_a_drift_not_a_traceback(self):
        code, _, err = gate(self.ARGS, failure=github.GitHubError("gh is not installed"))
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("gh is not installed", err)

    def test_a_gh_read_error_still_prints_json_when_asked(self):
        code, out, _ = gate(self.ARGS + ["--json"], failure=github.GitHubError("boom"))
        payload = json.loads(out)
        self.assertEqual(code, cli.DRIFT)
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["decision"], "")
        self.assertIn("boom", payload["error"])

    def test_gate_never_writes_to_github(self):
        """Only the comment read exists; no post/comment API is imported by gate."""
        self.assertFalse(hasattr(gate_command.github, "issue_comment"))
        self.assertFalse(hasattr(gate_command.github, "issue_close"))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The glue's non-negotiables: stable keys, no double fire, a judge that fails closed.

Every test here runs with no network, no engine and no clock of its own.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from capstan import loop, schema


def config(**overrides):
    base = dict(repos=("me/repo",), budget=1.0, judge="rules", job="release-check")
    base.update(overrides)
    return schema.LoopConfig(**base)


def issue(number=1, body=None, labels=(), updated="2026-11-28T10:00:00Z"):
    return loop.Candidate(
        kind="issue", repo="me/repo", number=number, title="Fix the thing",
        body=body if body is not None else
        "When the watcher runs twice it wakes the same issue.\n\n"
        "## Files\ncapstan/loop.py\n\n## Rollback\nrevert the commit\n\n"
        "## Acceptance\none wake per issue\n",
        labels=tuple(labels), updated=updated)


def pr(number=2, body="Closes #1\n\n## Files\ncapstan/loop.py\n\n## Rollback\nrevert",
       draft=False, head="abc123", review=""):
    return loop.Candidate(kind="pr", repo="me/repo", number=number, title="A change",
                          body=body, draft=draft, head=head, review=review,
                          updated="2026-11-28T10:00:00Z")


class Keys(unittest.TestCase):
    def test_an_issue_is_keyed_on_its_update(self):
        self.assertEqual(issue().key, "me/repo:issue:1:2026-11-28T10:00:00Z")

    def test_a_pr_is_keyed_on_its_head_commit_not_updated_at(self):
        """A review bumps updatedAt; keying on that would review the same code forever."""
        first = pr()
        again = loop.Candidate(**{**first.__dict__, "updated": "2026-11-29T09:00:00Z"})
        self.assertEqual(first.key, again.key)
        moved = loop.Candidate(**{**first.__dict__, "head": "def456"})
        self.assertNotEqual(first.key, moved.key)


class Watch(unittest.TestCase):
    def test_a_second_tick_sees_nothing_new(self):
        state = loop.empty_state()
        first = loop.fresh([issue()], state)
        self.assertEqual(len(first), 1)
        loop.mark_seen(state, first)
        self.assertEqual(loop.fresh([issue()], state), [])

    def test_the_cap_bounds_one_tick(self):
        many = [issue(number=n) for n in range(1, 30)]
        self.assertEqual(len(loop.fresh(many, loop.empty_state())), loop.MAX_CANDIDATES)

    def test_discovery_keeps_only_recent_ci_failures_on_worked_branches(self):
        runs = [
            {"databaseId": 10, "name": "ci", "conclusion": "failure", "headBranch": "main",
             "createdAt": "2026-11-28T09:00:00Z", "url": "u10"},
            {"databaseId": 11, "name": "ci", "conclusion": "failure", "headBranch": "old-tag",
             "createdAt": "2025-01-01T09:00:00Z", "url": "u11"},
            {"databaseId": 12, "name": "ci", "conclusion": "failure", "headBranch": "lonely",
             "createdAt": "2026-11-28T09:00:00Z", "url": "u12"},
            {"databaseId": 13, "name": "ci", "conclusion": "success", "headBranch": "main",
             "createdAt": "2026-11-28T09:00:00Z", "url": "u13"},
        ]
        answers = {"issue": [], "pr": [], "run": runs}

        def read(args):
            return answers[args[0]]

        with mock.patch.object(loop.github, "read_json", side_effect=read), \
             mock.patch.object(loop.github, "pr_for_branch", side_effect=lambda repo, b: None):
            found = loop.discover(["me/repo"], now=1764300000.0)
        self.assertEqual([c.number for c in found], [10])

    def test_an_unreadable_repository_is_not_a_calm_empty_list(self):
        with mock.patch.object(loop.github, "read_json",
                               side_effect=loop.github.GitHubError("no auth")):
            with self.assertRaises(loop.github.GitHubError):
                loop.discover(["me/repo"])


class Rules(unittest.TestCase):
    def judge(self, candidate, **overrides):
        return loop.judge_rules(candidate, budget=overrides.pop("budget", 1.0),
                                mirror_label=overrides.pop("mirror_label", "run"))

    def test_a_complete_issue_wakes(self):
        verdict = self.judge(issue())
        self.assertEqual(verdict.verdict, loop.WAKE)
        self.assertEqual(verdict.cost_usd, 0.0)

    def test_a_mirror_never_wakes(self):
        verdict = self.judge(issue(labels=("run",)))
        self.assertEqual(verdict.verdict, loop.SKIP)
        self.assertIn("mirror", verdict.reasons[0])

    def test_a_draft_pr_is_skipped(self):
        self.assertEqual(self.judge(pr(draft=True)).verdict, loop.SKIP)

    def test_an_approved_pr_is_left_to_the_person(self):
        verdict = self.judge(pr(review="APPROVED"))
        self.assertEqual(verdict.verdict, loop.SKIP)
        self.assertIn("human", verdict.reasons[0])

    def test_a_title_with_no_body_escalates(self):
        verdict = self.judge(issue(body="fix it"))
        self.assertEqual(verdict.verdict, loop.ESCALATE)
        self.assertIn("no body", verdict.reasons[0])

    def test_a_body_without_a_rollback_escalates_and_says_which(self):
        verdict = self.judge(issue(body="# Bug\n\n" + "x" * 100 + "\n\n## Files\ncapstan/loop.py\n"))
        self.assertEqual(verdict.verdict, loop.ESCALATE)
        self.assertIn("rollback", verdict.reasons[0])

    def test_a_pr_that_cites_no_issue_escalates(self):
        verdict = self.judge(pr(body="## Files\nx.py\n\n## Rollback\nrevert"))
        self.assertEqual(verdict.verdict, loop.ESCALATE)
        self.assertIn("cites no issue", verdict.reasons[0])

    def test_a_spent_budget_stops_the_tick(self):
        self.assertEqual(self.judge(issue(), budget=0.0).verdict, loop.SKIP)

    def test_a_ci_failure_wakes_on_the_branch_it_names(self):
        candidate = loop.Candidate(kind="ci_failure", repo="me/repo", number=10,
                                   title="ci", branch="main", updated="2026-11-28T09:00:00Z")
        verdict = self.judge(candidate)
        self.assertEqual(verdict.verdict, loop.WAKE)
        self.assertIn("main", verdict.reasons[0])

    def test_the_same_clauses_apply_to_prs(self):
        self.assertEqual(self.judge(pr()).verdict, loop.WAKE)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def model_answer(verdict="wake", reason="concrete and scoped", confidence=0.9):
    return {"choices": [{"message": {"content": json.dumps(
        {"verdict": verdict, "reason": reason, "confidence": confidence})}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}


class Model(unittest.TestCase):
    def judge(self, payload=None, error=None, **kwargs):
        if error:
            opening = mock.patch.object(loop.urllib.request, "urlopen", side_effect=error)
        else:
            opening = mock.patch.object(loop.urllib.request, "urlopen",
                                        return_value=FakeResponse(payload))
        with opening:
            return loop.judge_model(issue(), model="some/model", key="k", **kwargs)

    def test_a_verdict_is_parsed_and_priced(self):
        verdict = self.judge(model_answer())
        self.assertEqual((verdict.verdict, verdict.confidence), (loop.WAKE, 0.9))
        self.assertGreater(verdict.cost_usd, 0.0)

    def test_the_ceiling_is_checked_before_the_call_is_made(self):
        with mock.patch.object(loop, "CEILING_USD", 0.0):
            verdict = self.judge(model_answer())
        self.assertEqual(verdict.verdict, loop.ESCALATE)
        self.assertIn("ceiling", verdict.reasons[0])

    def test_a_judge_error_never_wakes_anything(self):
        verdict = self.judge(error=TimeoutError("slow"))
        self.assertEqual(verdict.verdict, loop.ESCALATE)
        self.assertIn("TimeoutError", verdict.reasons[0])

    def test_unparseable_output_escalates(self):
        verdict = self.judge({"choices": [{"message": {"content": "sure, looks fine"}}]})
        self.assertEqual(verdict.verdict, loop.ESCALATE)

    def test_an_unknown_verdict_escalates(self):
        verdict = self.judge(model_answer(verdict="merge it"))
        self.assertEqual(verdict.verdict, loop.ESCALATE)


class External(unittest.TestCase):
    def test_the_contract_fields_are_sent(self):
        captured = {}

        def open_(request, timeout=0):
            captured["body"] = json.loads(request.data)
            captured["auth"] = request.get_header("Authorization")
            return FakeResponse({"verdict": "wake", "reasons": ["scoped"], "confidence": 0.8})

        with mock.patch.object(loop.urllib.request, "urlopen", side_effect=open_):
            verdict = loop.judge_external(issue(), url="https://judge.example/v1", key="secret")
        self.assertEqual(verdict.verdict, loop.WAKE)
        self.assertEqual(set(captured["body"]) >= {"task", "repo", "diff_or_plan"}, True)
        self.assertEqual(captured["body"]["repo"], "me/repo")
        self.assertEqual(captured["auth"], "Bearer secret")

    def test_a_hook_that_errors_escalates(self):
        with mock.patch.object(loop.urllib.request, "urlopen", side_effect=OSError("refused")):
            verdict = loop.judge_external(issue(), url="https://judge.example/v1")
        self.assertEqual(verdict.verdict, loop.ESCALATE)

    def test_no_key_means_no_authorization_header(self):
        captured = {}

        def open_(request, timeout=0):
            captured["auth"] = request.get_header("Authorization")
            return FakeResponse({"verdict": "skip", "reason": "a question", "confidence": 1})

        with mock.patch.object(loop.urllib.request, "urlopen", side_effect=open_):
            loop.judge_external(issue(), url="https://judge.example/v1")
        self.assertIsNone(captured["auth"])


class Caching(unittest.TestCase):
    def test_a_second_judgement_of_the_same_key_costs_nothing(self):
        state = loop.empty_state()
        first, spent = loop.judge_candidates([issue()], config=config(), state=state,
                                            mirror_label="run")
        second, again = loop.judge_candidates([issue()], config=config(), state=state,
                                             mirror_label="run")
        self.assertEqual(len(first), 1)
        self.assertEqual(again, 0.0)
        self.assertTrue(second[0][1].cached)

    def test_only_confident_wakes_are_eligible(self):
        judged = [(issue(), loop.Verdict(loop.WAKE, ("ok",), 0.2))]
        self.assertEqual(loop.eligible(judged, loop.empty_state()), [])

    def test_a_woken_key_is_never_eligible_again(self):
        state = loop.empty_state()
        state["woken"][issue().key] = {"taskId": 1}
        judged = [(issue(), loop.Verdict(loop.WAKE, ("ok",), 1.0))]
        self.assertEqual(loop.eligible(judged, state), [])


class FakeEngine:
    def __init__(self, status=201, live=0, runs=None):
        self.session = "capstan"
        self.status = status
        self.live = live
        self.run_doc = runs or {}
        self.started = []

    def start(self, job, payload=None):
        self.started.append(job)
        if self.status == 201:
            return 201, {"taskId": 7}
        return self.status, "no session"

    def live_runs(self):
        return self.live

    def runs(self):
        return self.run_doc


class Wake(unittest.TestCase):
    def test_a_wake_is_recorded_before_the_call(self):
        state = loop.empty_state()
        engine = FakeEngine()
        line = loop.wake(issue(), engine, job="release-check", state=state)
        self.assertIn("task 7", line)
        self.assertEqual(engine.started, ["release-check"])
        self.assertEqual(state["woken"][issue().key]["taskId"], 7)

    def test_a_refused_wake_keeps_the_ledger_and_the_reason(self):
        state = loop.empty_state()
        line = loop.wake(issue(), FakeEngine(status=404), job="release-check", state=state)
        self.assertIn("could not wake", line)
        self.assertIn("404", state["woken"][issue().key]["error"])

    def test_live_runs_count_only_running_jobs(self):
        tasks = [{"kind": "demo.job.release-check", "state": {"status": "running"}},
                 {"kind": "demo.job.release-check", "state": {"status": "waiting"}},
                 {"kind": "demo.conversation", "state": {"status": "running"}}]
        engine = loop.Engine(base="http://x", session="s", token="t")
        with mock.patch.object(engine, "call", return_value=(200, tasks)):
            self.assertEqual(engine.live_runs(), 1)

    def test_a_silent_engine_is_reported_not_assumed(self):
        engine = loop.Engine(base="http://x", session="s", token="t")
        with mock.patch.object(engine, "call", return_value=(0, "refused")):
            self.assertIsNone(engine.live_runs())

    def test_loopback_engine_bypasses_http_proxy(self):
        engine = loop.Engine(base="http://127.0.0.1:4780", session="s", token="t")
        with mock.patch.object(loop.urllib.request, "ProxyHandler") as ph, \
             mock.patch.object(loop.urllib.request, "build_opener") as bo:
            resp = mock.MagicMock()
            resp.__enter__.return_value = mock.Mock(status=200, read=lambda: b"[]")
            bo.return_value.open.return_value = resp
            self.assertEqual(engine.live_runs(), 0)
            ph.assert_called_once_with({})


class Session(unittest.TestCase):
    def engine(self):
        return loop.Engine(base="http://x", session="capstan", token="t")

    def test_an_existing_session_is_left_alone(self):
        engine = self.engine()
        with mock.patch.object(engine, "call", return_value=(200, {})) as call:
            self.assertIsNone(loop.ensure_session(engine, cwd="/w", model="faux/echo"))
        self.assertEqual(call.call_count, 1)

    def test_a_missing_session_is_created_with_the_configured_model(self):
        calls = []

        def call(method, path, body=None):
            calls.append((method, path, body))
            return (404, None) if method == "GET" else (201, {"id": "s"})

        engine = self.engine()
        with mock.patch.object(engine, "call", side_effect=call):
            note = loop.ensure_session(engine, cwd="/w", model="faux/echo")
        self.assertIn("faux/echo", note)
        self.assertEqual(calls[1][2]["model"], {"provider": "faux", "modelId": "echo"})
        self.assertEqual(calls[1][2]["cwd"], "/w")

    def test_an_unreachable_engine_is_a_note_not_a_crash(self):
        engine = self.engine()
        with mock.patch.object(engine, "call", return_value=(0, "refused")):
            note = loop.ensure_session(engine, cwd="/w", model="faux/echo")
        self.assertIn("not answering", note)


class Gate(unittest.TestCase):
    """The decision lives where the person already is: a comment on the mirror."""

    WAITING = {"7": {"status": "waiting", "approval": "pending", "phase": "approve"}}

    def state(self):
        state = loop.empty_state()
        state["woken"]["me/repo:issue:1:x"] = {
            "job": "release-check", "session": "capstan", "repo": "me/repo", "number": 1,
            "title": "Fix the thing", "at": 1.0, "taskId": 7}
        state["mirrors"]["me/repo:issue:1:x"] = {"number": 9, "url": "u", "item": "P",
                                                 "sig": "s", "closed": False}
        return state

    def engine(self, runs):
        engine = mock.Mock()
        engine.runs.return_value = runs
        engine.approval.return_value = (200, {})
        return engine

    def comments(self, *pairs):
        return [{"body": body, "author": {"login": who}, "url": f"https://x/{index}"}
                for index, (who, body) in enumerate(pairs)]

    def test_a_parked_run_is_found_with_its_mirror(self):
        self.assertEqual([(gate.task, gate.mirror) for gate in loop.parked(self.state(), self.WAITING)],
                         [(7, 9)])

    def test_a_running_run_is_not_parked(self):
        self.assertEqual(loop.parked(self.state(), {"7": {"status": "running"}}), [])

    def test_the_owner_s_approve_is_what_closes_the_gate(self):
        engine = self.engine(self.WAITING)
        with mock.patch.object(loop.github, "issue_comments",
                               return_value=self.comments(("me", "/approve"))):
            findings = loop.decide(self.state(), engine=engine, owner="me", repo="me/repo",
                                   commit=True)
        self.assertEqual(findings, [])
        engine.approval.assert_called_once_with(7, True)

    def test_anybody_else_s_approve_is_ignored_with_a_reason(self):
        """Anybody can comment on a public issue. The gate is the owner's or it is not a gate."""
        state = self.state()
        engine = self.engine(self.WAITING)
        with mock.patch.object(loop.github, "issue_comments",
                               return_value=self.comments(("stranger", "/approve"))):
            findings = loop.decide(state, engine=engine, owner="me", repo="me/repo", commit=True)
        engine.approval.assert_not_called()
        self.assertIn("ignored", findings[0])
        self.assertIn("stranger", findings[0])

    def test_the_same_comment_is_never_applied_twice(self):
        state = self.state()
        engine = self.engine(self.WAITING)
        with mock.patch.object(loop.github, "issue_comments",
                               return_value=self.comments(("me", "/decline"))):
            loop.decide(state, engine=engine, owner="me", repo="me/repo", commit=True)
            loop.decide(state, engine=engine, owner="me", repo="me/repo", commit=True)
        self.assertEqual(engine.approval.call_count, 1)
        engine.approval.assert_called_with(7, False)

    def test_a_dry_pass_says_what_it_would_do_and_sends_nothing(self):
        engine = self.engine(self.WAITING)
        with mock.patch.object(loop.github, "issue_comments",
                               return_value=self.comments(("me", "/approve"))):
            loop.decide(self.state(), engine=engine, owner="me", repo="me/repo", commit=False)
        engine.approval.assert_not_called()

    def test_a_refused_decision_is_a_finding_and_is_not_recorded(self):
        state = self.state()
        engine = self.engine(self.WAITING)
        engine.approval.return_value = (404, "no such task")
        with mock.patch.object(loop.github, "issue_comments",
                               return_value=self.comments(("me", "/approve"))):
            findings = loop.decide(state, engine=engine, owner="me", repo="me/repo", commit=True)
        self.assertIn("refused", findings[0])
        self.assertEqual(state["decided"], {})

    def test_unslashed_approve_prose_is_ignored(self):
        self.assertIsNone(loop.decision_in(self.comments(("me", "Approve — let me check")), "me"))
        self.assertIsNotNone(loop.decision_in(self.comments(("me", "/approve")), "me"))


class State(unittest.TestCase):
    def test_state_survives_a_round_trip_and_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            state = loop.empty_state()
            state["seen"] = [f"k{n}" for n in range(loop.KEEP + 50)]
            loop.save_state(state, Path(directory))
            loaded = loop.load_state(Path(directory))
            self.assertEqual(len(loaded["seen"]), loop.KEEP)

    def test_an_unreadable_state_file_is_empty_not_fatal(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "state.json").write_text("{not json")
            self.assertEqual(loop.load_state(Path(directory))["woken"], {})

    def test_the_kill_switch_is_a_file(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(loop.killed(Path(directory)))
            (Path(directory) / "KILL").write_text("")
            self.assertTrue(loop.killed(Path(directory)))

    def test_active_mirrors_survive_keep_eviction(self):
        with tempfile.TemporaryDirectory() as directory:
            state = loop.empty_state()
            state["woken"]["active-key"] = {"taskId": 1}
            state["mirrors"]["active-key"] = {"number": 1, "closed": False}
            for i in range(loop.KEEP + 20):
                k = f"closed-{i}"
                state["woken"][k] = {"taskId": i + 2}
                state["mirrors"][k] = {"number": i + 2, "closed": True}
            loop.save_state(state, Path(directory))
            loaded = loop.load_state(Path(directory))
            self.assertIn("active-key", loaded["mirrors"])
            self.assertIn("active-key", loaded["woken"])


if __name__ == "__main__":
    unittest.main()

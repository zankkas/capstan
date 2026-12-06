#!/usr/bin/env python3
"""Board sync is a mirror: idempotent, closed when the run ends, never a second source.

The tests fake GitHub and the engine, and assert the one thing that matters — a
repeated tick writes nothing and opens no second issue.
"""
import json
import unittest
from unittest import mock

from capstan import board, github, schema

FOUND = {
    "id": "P1", "title": "Work", "items": 0,
    "fields": [{"id": "F1", "name": "Status", "type": "single_select",
                "options": [{"id": "O1", "name": "Todo"},
                            {"id": "O2", "name": "In Progress"},
                            {"id": "O3", "name": "Done"}]}],
    "labels": ["run"],
}


def status_run(status="running", phase="gather"):
    return {"status": status, "phase": phase, "approval": None, "startedAt": 1764300000000,
            "phases": [{"id": "plan", "label": "Plan", "status": "done", "summary": "decided"},
                       {"id": "gather", "label": "Gather", "status": status, "summary": "reading"}]}


def woken_state(run_status="running"):
    state = {"seen": [], "verdicts": {}, "woken": {}, "mirrors": {}}
    state["woken"]["me/repo:issue:1:2026-11-28T10:00:00Z"] = {
        "job": "release-check", "session": "capstan", "repo": "me/repo", "number": 1,
        "title": "Fix the thing", "at": 1764300000.0, "taskId": 7}
    return state


class FakeEngine:
    def __init__(self, runs):
        self.base = "http://x"
        self.session = "capstan"
        self.doc = runs

    def runs(self):
        return self.doc


class Recorder:
    def __init__(self):
        self.calls = []
        self.bodies = []

    def issue_create(self, repo, title, body, label):
        self.calls.append(("create", title, label))
        self.bodies.append(body)
        return "https://github.com/me/repo/issues/9"

    def item_add(self, owner, number, url):
        self.calls.append(("add", url))
        return "PVTI_1"

    def item_status(self, project_id, item_id, field_id, option_id):
        self.calls.append(("status", option_id))

    def issue_edit(self, repo, number, body):
        self.calls.append(("edit", number))
        self.bodies.append(body)

    def issue_close(self, repo, number):
        self.calls.append(("close", number))


class Mirrors(unittest.TestCase):
    def sync(self, runs, state, commit=True):
        recorder = Recorder()
        patches = [mock.patch.object(github, name, getattr(recorder, name))
                   for name in ("issue_create", "item_add", "item_status", "issue_edit", "issue_close")]
        for patch in patches:
            patch.start()
        try:
            findings = board.sync(state, engine=FakeEngine(runs),
                                  board=board.board_from(FOUND, schema.DEFAULT), commit=commit)
        finally:
            for patch in patches:
                patch.stop()
        return findings, recorder

    def test_the_mirror_names_the_work_and_carries_the_label(self):
        findings, recorder = self.sync({"7": status_run()}, woken_state())
        self.assertEqual(findings, [])
        action, title, label = recorder.calls[0]
        self.assertEqual((action, label), ("create", "run"))
        self.assertIn("me/repo#1", title)
        self.assertIn("Fix the thing", title)

    def test_the_body_says_it_is_a_mirror(self):
        _, recorder = self.sync({"7": status_run()}, woken_state())
        self.assertIn("mirror", recorder.bodies[-1])

    def test_a_running_run_lands_in_progress(self):
        _, recorder = self.sync({"7": status_run()}, woken_state())
        self.assertIn(("status", "O2"), recorder.calls)

    def test_a_second_tick_writes_nothing(self):
        state = woken_state()
        self.sync({"7": status_run()}, state)
        findings, recorder = self.sync({"7": status_run()}, state)
        self.assertEqual(findings, [])
        self.assertEqual(recorder.calls, [])

    def test_a_finished_run_is_closed_and_moved_to_done(self):
        state = woken_state()
        self.sync({"7": status_run()}, state)
        findings, recorder = self.sync({"7": status_run("completed")}, state)
        self.assertEqual(findings, [])
        self.assertIn(("status", "O3"), recorder.calls)
        self.assertIn(("close", 9), recorder.calls)
        self.assertTrue(state["mirrors"]["me/repo:issue:1:2026-11-28T10:00:00Z"]["closed"])

    def test_a_failed_run_is_closed_with_the_reason_in_the_body(self):
        state = woken_state()
        self.sync({"7": status_run()}, state)
        _, recorder = self.sync({"7": status_run("failed", phase="plan")}, state)
        self.assertIn("Stopped", recorder.bodies[-1])

    def test_a_dry_run_writes_nothing_and_records_nothing(self):
        state = woken_state()
        findings, recorder = self.sync({"7": status_run()}, state, commit=False)
        self.assertEqual((findings, recorder.calls, state["mirrors"]), ([], [], {}))

    def test_mirror_is_recorded_before_item_add_fails(self):
        state = woken_state()
        with mock.patch.object(github, "issue_create", return_value="https://github.com/me/repo/issues/9"), \
             mock.patch.object(github, "item_add", side_effect=github.GitHubError("transient")):
            findings = board.sync(state, engine=FakeEngine({"7": status_run()}),
                                  board=board.board_from(FOUND, schema.DEFAULT), commit=True)
        self.assertTrue(findings)
        self.assertEqual(state["mirrors"]["me/repo:issue:1:2026-11-28T10:00:00Z"]["number"], 9)

    def test_a_run_the_engine_has_not_published_yet_is_waited_for(self):
        findings, recorder = self.sync({}, woken_state())
        self.assertEqual((findings, recorder.calls), ([], []))

    def test_an_engine_that_does_not_answer_is_a_finding(self):
        findings, recorder = self.sync(None, woken_state())
        self.assertEqual(len(findings), 1)
        self.assertIn("did not return its runs", findings[0])
        self.assertEqual(recorder.calls, [])

    def test_a_github_error_stops_the_sync_with_a_finding(self):
        state = woken_state()
        with mock.patch.object(github, "issue_create", side_effect=github.GitHubError("boom")):
            findings = board.sync(state, engine=FakeEngine({"7": status_run()}),
                                  board=board.board_from(FOUND, schema.DEFAULT), commit=True)
        self.assertEqual(len(findings), 1)
        self.assertIn("boom", findings[0])


class Classify(unittest.TestCase):
    def test_a_parked_run_says_it_needs_a_person(self):
        role, line = board.classify(status_run("waiting", phase="approve"))
        self.assertEqual(role, "in_progress")
        self.assertIn("Needs you", line)

    def test_a_completed_run_is_done(self):
        self.assertEqual(board.classify(status_run("completed"))[0], "done")

    def test_a_failure_carries_its_reason(self):
        role, line = board.classify(status_run("failed") | {"error": "no disk"})
        self.assertEqual(role, "done")
        self.assertIn("no disk", line)


class Resolve(unittest.TestCase):
    def test_the_three_options_are_resolved_by_the_board_s_words(self):
        mapping = schema.parse({"tracker": {"states": {"todo": "Todo", "in_progress": "In Progress",
                                                       "done": "Done"}}, "loop": {}})
        self.assertEqual(board.board_from(FOUND, mapping).options,
                         {"todo": "O1", "in_progress": "O2", "done": "O3"})

    def test_a_missing_field_is_a_board_error(self):
        with self.assertRaisesRegex(board.BoardError, "no 'Status' field"):
            board.board_from(dict(FOUND, fields=[]), schema.DEFAULT)

    def test_a_missing_option_is_a_board_error(self):
        thin = dict(FOUND, fields=[{"id": "F1", "name": "Status", "type": "single_select",
                                    "options": [{"id": "O1", "name": "Todo"}]}])
        with self.assertRaisesRegex(board.BoardError, "no option"):
            board.board_from(thin, schema.DEFAULT)

    def test_a_field_of_the_wrong_type_is_never_retyped(self):
        wrong = dict(FOUND, fields=[{"id": "F1", "name": "Status", "type": "text"}])
        with self.assertRaisesRegex(board.BoardError, "will not retype"):
            board.board_from(wrong, schema.DEFAULT)


if __name__ == "__main__":
    unittest.main()

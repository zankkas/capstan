#!/usr/bin/env python3
"""The tracker check exists because a missing field fails silently.

The plan tests carry the other half: what `--create` would change, and — more
important — that it changes nothing on a board that already matches.
"""
import unittest

from capstan import schema, tracker

READY = schema.Schema(states={"todo": "Ready", "in_progress": "In progress", "done": "Done"})


def project(**overrides):
    base = {
        "title": "Work",
        "fields": [
            {"name": "Title", "type": "text"},
            {"name": "Status", "type": "single_select",
             "options": [{"name": "Todo"}, {"name": "In Progress"}, {"name": "Done"}]},
        ],
        "labels": ["run", "bug"],
    }
    base.update(overrides)
    return base


class Tracker(unittest.TestCase):
    def test_complete_project_passes(self):
        self.assertEqual(tracker.check_project(project()), [])

    def test_missing_status_field(self):
        findings = tracker.check_project(project(fields=[{"name": "Title", "type": "text"}]))
        self.assertTrue(any("no 'Status' field" in finding for finding in findings))

    def test_status_wrong_type(self):
        fields = [{"name": "Status", "type": "text"}]
        findings = tracker.check_project(project(fields=fields))
        self.assertTrue(any("not single-select" in finding for finding in findings))

    def test_missing_status_option(self):
        fields = [{"name": "Status", "type": "single_select",
                   "options": [{"name": "Todo"}, {"name": "Done"}]}]
        findings = tracker.check_project(project(fields=fields))
        self.assertTrue(any("In Progress" in finding for finding in findings))

    def test_labels_unknown_skips_that_check(self):
        findings = tracker.check_project(project(labels=None))
        self.assertFalse(any("label" in finding for finding in findings), findings)

    def test_missing_run_label(self):
        findings = tracker.check_project(project(labels=["bug"]))
        self.assertTrue(any("'run'" in finding for finding in findings))


class Mapping(unittest.TestCase):
    def test_board_using_its_own_word_passes_when_mapped(self):
        """The real case: a board with Ready where capstan says Todo."""
        fields = [{"name": "Status", "type": "single_select",
                   "options": [{"name": "Ready"}, {"name": "In progress"}, {"name": "Done"}]}]
        self.assertEqual(tracker.check_project(project(fields=fields), READY), [])

    def test_finding_names_the_mapped_option(self):
        fields = [{"name": "Status", "type": "single_select",
                   "options": [{"name": "In progress"}, {"name": "Done"}]}]
        findings = tracker.check_project(project(fields=fields), READY)
        self.assertTrue(any("Ready" in finding for finding in findings), findings)
        self.assertFalse(any("Todo" in finding for finding in findings), findings)

    def test_case_mismatch_is_hinted_not_renamed(self):
        """A board saying 'In progress' is not wrong, it is differently worded."""
        fields = [{"name": "Status", "type": "single_select",
                   "options": [{"name": "Todo"}, {"name": "In progress"}, {"name": "Done"}]}]
        findings = tracker.check_project(project(fields=fields))
        self.assertTrue(any("the board says 'In progress'" in finding for finding in findings),
                        findings)


class Plan(unittest.TestCase):
    def test_matched_board_plans_nothing(self):
        self.assertEqual(tracker.plan(project()), [])

    def test_matched_board_under_a_mapping_plans_nothing(self):
        fields = [{"name": "Status", "type": "single_select",
                   "options": [{"name": "Ready"}, {"name": "In progress"}, {"name": "Done"}]}]
        self.assertEqual(tracker.plan(project(fields=fields), READY), [])

    def test_bare_project_creates_field_and_label(self):
        steps = tracker.plan(project(fields=[], labels=[]))
        self.assertEqual([step.action for step in steps], ["create_field", "create_label"])
        field = steps[0].payload
        self.assertEqual(field["name"], "Status")
        self.assertEqual([option["name"] for option in field["options"]],
                         ["Todo", "In Progress", "Done"])
        self.assertTrue(all(option["color"] for option in field["options"]))
        self.assertEqual(steps[1].payload["name"], "run")

    def test_missing_option_is_added_without_touching_the_others(self):
        """New options are appended. Reordering a live board's menu is a change
        the user did not ask for, so existing options keep their order and ids."""
        fields = [{"name": "Status", "type": "single_select", "id": "F1", "options": [
            {"id": "1", "name": "Todo", "color": "GRAY", "description": "d1"},
            {"id": "3", "name": "Done", "color": "GRAY", "description": "d3"},
        ]}]
        steps = tracker.plan(project(fields=fields))
        self.assertEqual([step.action for step in steps], ["add_options"])
        sent = steps[0].payload["options"]
        self.assertEqual([option["name"] for option in sent], ["Todo", "Done", "In Progress"])
        self.assertEqual([option.get("id") for option in sent], ["1", "3", None])

    def test_existing_order_and_colours_survive(self):
        fields = [{"name": "Status", "type": "single_select", "id": "F1", "options": [
            {"id": "9", "name": "Done", "color": "PINK", "description": ""},
        ]}]
        steps = tracker.plan(project(fields=fields))
        first = steps[0].payload["options"][0]
        self.assertEqual((first["id"], first["color"]), ("9", "PINK"))

    def test_wrong_type_is_manual_not_destructive(self):
        fields = [{"name": "Status", "type": "text", "id": "F1"}]
        steps = tracker.plan(project(fields=fields))
        self.assertEqual([step.action for step in steps], ["manual"])
        self.assertEqual(tracker.writable(steps), [])

    def test_plan_applied_to_its_own_result_is_empty(self):
        """Idempotency, stated as a property: the plan is a fixed point."""
        steps = tracker.plan(project(fields=[], labels=[]))
        created = {step.target: step for step in steps}
        field = created["Status"].payload
        after = project(labels=["run"], fields=[{
            "name": "Status", "type": "single_select",
            "options": [{"name": option["name"]} for option in field["options"]],
        }])
        self.assertEqual(tracker.plan(after), [])
        self.assertEqual(tracker.check_project(after), [])

    def test_label_only_board_plans_only_the_label(self):
        steps = tracker.plan(project(labels=["bug"]))
        self.assertEqual([step.action for step in steps], ["create_label"])


if __name__ == "__main__":
    unittest.main()

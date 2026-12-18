#!/usr/bin/env python3
"""The mapping file exists so a live board keeps its own words."""
import os
import tempfile
import unittest
from pathlib import Path

from capstan import schema


def parse(tracker: dict, **root):
    return schema.parse({**root, "tracker": tracker})


class Defaults(unittest.TestCase):
    def test_no_file_means_capstans_own_words(self):
        with tempfile.TemporaryDirectory() as empty:
            cwd = os.getcwd()
            try:
                os.chdir(empty)
                self.assertEqual(schema.load().option_names(), ["Todo", "In Progress", "Done"])
            finally:
                os.chdir(cwd)

    def test_missing_explicit_file_is_an_error(self):
        with self.assertRaises(schema.SchemaError):
            schema.load("/nonexistent/capstan.toml")

    def test_no_file_has_no_workspace_root(self):
        with tempfile.TemporaryDirectory() as empty:
            cwd = os.getcwd()
            try:
                os.chdir(empty)
                self.assertIsNone(schema.resolve_workspace())
            finally:
                os.chdir(cwd)


class Parsing(unittest.TestCase):
    def test_full_mapping(self):
        spec = parse({"owner": "example", "number": 1, "repo": "example/project",
                      "field": "Status", "label": "run",
                      "states": {"todo": "Ready", "in_progress": "In progress", "done": "Done"}})
        self.assertEqual(spec.owner, "example")
        self.assertEqual(spec.number, 1)
        self.assertEqual(spec.option_names(), ["Ready", "In progress", "Done"])

    def test_partial_states_keep_the_rest_of_the_defaults(self):
        spec = parse({"states": {"todo": "Backlog"}})
        self.assertEqual(spec.option_names(), ["Backlog", "In Progress", "Done"])

    def test_option_payload_carries_the_mapped_name(self):
        spec = parse({"states": {"todo": "Backlog"}})
        self.assertEqual(spec.option("todo")["name"], "Backlog")
        self.assertEqual(spec.option("todo")["color"], "GRAY")


class Rejections(unittest.TestCase):
    def test_empty_file_is_rejected(self):
        with self.assertRaisesRegex(schema.SchemaError, "no \\[tracker\\] or \\[secrets\\] table"):
            schema.parse({})

    def test_the_retired_loop_table_is_rejected_not_ignored(self):
        """A v1 `[loop]` table must not look like configuration that still works."""
        with self.assertRaisesRegex(schema.SchemaError, "unknown table.*loop"):
            schema.parse({"loop": {"workspace": "."}})

    def test_a_secrets_only_file_is_valid(self):
        """Secrets can be installed before a board exists."""
        spec = schema.parse({"secrets": {"tier": 0}})
        self.assertEqual(spec.secrets_tier, 0)
        self.assertEqual(spec.option_names(), ["Todo", "In Progress", "Done"])

    def test_unknown_role_is_named(self):
        with self.assertRaisesRegex(schema.SchemaError, "unknown state role"):
            parse({"states": {"blocked": "Blocked"}})

    def test_unknown_key_is_named(self):
        with self.assertRaisesRegex(schema.SchemaError, "unknown key"):
            parse({"state": {"todo": "Todo"}})

    def test_two_roles_cannot_share_an_option(self):
        with self.assertRaisesRegex(schema.SchemaError, "both"):
            parse({"states": {"todo": "Done", "in_progress": "Doing", "done": "Done"}})

    def test_blank_option_name(self):
        with self.assertRaisesRegex(schema.SchemaError, "must name an option"):
            parse({"states": {"todo": "  "}})

    def test_repo_must_be_owner_name(self):
        with self.assertRaisesRegex(schema.SchemaError, "owner/name"):
            parse({"repo": "project"})

    def test_number_must_be_an_integer(self):
        with self.assertRaisesRegex(schema.SchemaError, "integer"):
            parse({"number": "1"})

    def test_newline_in_text_is_refused(self):
        with self.assertRaisesRegex(schema.SchemaError, "single line"):
            parse({"field": "Status\nExecStart=/bin/sh"})

    def test_malformed_toml_raises_schema_error(self):
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "capstan.toml"
            bad.write_text("[tracker\n")
            with self.assertRaisesRegex(schema.SchemaError, "invalid TOML"):
                schema.load(bad)

    def test_resolve_workspace_uses_config_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = Path(directory) / "capstan.toml"
            cfg.write_text('[secrets]\ntier = 0\n')
            self.assertEqual(schema.resolve_workspace(cfg), Path(directory).resolve())

    def test_resolve_workspace_uses_local_config(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = Path(directory) / "capstan.toml"
            cfg.write_text('[secrets]\ntier = 0\n')
            cwd = os.getcwd()
            try:
                os.chdir(directory)
                self.assertEqual(schema.resolve_workspace(), Path(directory).resolve())
            finally:
                os.chdir(cwd)


class ExampleConfig(unittest.TestCase):
    def test_the_shipped_example_loads_under_the_v2_schema(self):
        example = Path(__file__).resolve().parent.parent / "examples" / "capstan.toml"
        spec = schema.load(example)
        self.assertEqual(spec.owner, "<owner>")
        self.assertEqual(spec.number, 1)
        self.assertEqual(spec.option_names(), ["Ready", "In progress", "Done"])
        self.assertEqual(spec.provider_name, "sops-age")


class SecretsProviders(unittest.TestCase):
    def test_bitwarden_provider_parses_with_optional_project_and_server(self):
        spec = schema.parse({
            "secrets": {
                "provider": "bitwarden",
                "token_file": "~/.capstan/bws.token",
                "project_id": "proj-1",
                "server_url": "https://vault.example.com",
            }
        })
        self.assertEqual(spec.provider_name, "bitwarden")
        self.assertEqual(spec.bws_project_id, "proj-1")
        self.assertEqual(spec.bws_server_url, "https://vault.example.com")

    def test_unknown_provider_or_tier_conflict_is_rejected(self):
        with self.assertRaisesRegex(schema.SchemaError, "provider must be one of"):
            schema.parse({"secrets": {"provider": "1password"}})
        with self.assertRaisesRegex(schema.SchemaError, "conflicts with tier"):
            schema.parse({"secrets": {"provider": "bitwarden", "tier": 0}})

    def test_legacy_tier_zero_maps_to_env_file_provider(self):
        spec = schema.parse({"secrets": {"tier": 0}})
        self.assertEqual(spec.provider_name, "env-file")


class CheckConfig(unittest.TestCase):
    def test_no_check_table_keeps_safe_defaults(self):
        spec = parse({"owner": "example"})
        self.assertEqual(spec.protected_paths, [])
        self.assertEqual(spec.max_changed_lines, 0)
        self.assertEqual(spec.max_deleted_lines, 0)
        self.assertEqual(spec.required_commands, [])
        self.assertEqual(spec.risky_paths, list(schema.DEFAULT_RISKY_PATHS))
        self.assertEqual(spec.dependency_files, list(schema.DEFAULT_DEPENDENCY_FILES))

    def test_check_table_parses_every_key(self):
        spec = schema.parse({
            "check": {
                "protected_paths": ["secrets/**", "capstan.toml"],
                "max_changed_lines": 120,
                "max_deleted_lines": 40,
                "required_commands": ["python3 -m unittest"],
                "risky_paths": [".github/workflows/**"],
                "dependency_files": ["pyproject.toml"],
            }
        })
        self.assertEqual(spec.protected_paths, ["secrets/**", "capstan.toml"])
        self.assertEqual(spec.max_changed_lines, 120)
        self.assertEqual(spec.max_deleted_lines, 40)
        self.assertEqual(spec.required_commands, ["python3 -m unittest"])
        self.assertEqual(spec.risky_paths, [".github/workflows/**"])
        self.assertEqual(spec.dependency_files, ["pyproject.toml"])
        self.assertEqual(spec.check.max_changed_lines, 120)

    def test_check_only_config_is_valid(self):
        spec = schema.parse({"check": {"protected_paths": ["assets/**"]}})
        self.assertEqual(spec.protected_paths, ["assets/**"])

    def test_check_table_loads_from_a_file(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = Path(directory) / "capstan.toml"
            cfg.write_text('[check]\nmax_changed_lines = 9\n')
            spec = schema.load(cfg)
            self.assertEqual(spec.max_changed_lines, 9)

    def test_unknown_check_key_is_rejected(self):
        with self.assertRaisesRegex(schema.SchemaError, "unknown key.*\\[check\\]"):
            schema.parse({"check": {"protected_path": ["a"]}})

    def test_loop_table_is_still_rejected_next_to_check(self):
        with self.assertRaisesRegex(schema.SchemaError, "unknown table.*loop"):
            schema.parse({"check": {}, "loop": {"workspace": "."}})

    def test_check_lists_must_be_lists_of_non_empty_strings(self):
        for value in ("secrets/**", ["ok", ""], ["ok", 3]):
            with self.subTest(value=value):
                with self.assertRaisesRegex(schema.SchemaError, "protected_paths"):
                    schema.parse({"check": {"protected_paths": value}})

    def test_check_limits_must_be_non_negative_integers(self):
        for value in (-1, "10", True, 1.5):
            with self.subTest(value=value):
                with self.assertRaisesRegex(schema.SchemaError, "max_changed_lines"):
                    schema.parse({"check": {"max_changed_lines": value}})

    def test_check_table_must_be_a_table(self):
        with self.assertRaisesRegex(schema.SchemaError, "\\[check\\] must be a table"):
            schema.parse({"check": "on"})


if __name__ == "__main__":
    unittest.main()

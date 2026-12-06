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
        with self.assertRaisesRegex(schema.SchemaError, "no \\[tracker\\], \\[secrets\\] or \\[loop\\] table"):
            schema.parse({})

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


class Loop(unittest.TestCase):
    """The glue's parameters are validated where every other parameter is."""

    def test_defaults_are_usable(self):
        spec = schema.parse({"loop": {}})
        self.assertEqual(spec.loop.judge, "rules")
        self.assertEqual(spec.loop.repos, ())
        self.assertGreater(spec.loop.budget, 0)

    def test_the_four_parameters_are_read(self):
        spec = schema.parse({"loop": {"workspace": "~/w", "repos": ["me/repo"],
                                      "schedule": "every 5 minutes", "budget": 0.25}})
        self.assertEqual((spec.loop.workspace, spec.loop.repos, spec.loop.schedule,
                          spec.loop.budget), ("~/w", ("me/repo",), "every 5 minutes", 0.25))

    def test_an_unknown_key_is_named(self):
        with self.assertRaisesRegex(schema.SchemaError, "unknown key.*loop"):
            schema.parse({"loop": {"repo": ["me/repo"]}})

    def test_a_repo_must_be_owner_name(self):
        with self.assertRaisesRegex(schema.SchemaError, "owner/name"):
            schema.parse({"loop": {"repos": ["example"]}})

    def test_an_unknown_judge_is_named(self):
        with self.assertRaisesRegex(schema.SchemaError, "judge must be one of"):
            schema.parse({"loop": {"judge": "vibes"}})

    def test_external_needs_a_url_and_a_url_needs_external(self):
        with self.assertRaisesRegex(schema.SchemaError, "needs a judge_url"):
            schema.parse({"loop": {"judge": "external"}})
        with self.assertRaisesRegex(schema.SchemaError, "only used when judge"):
            schema.parse({"loop": {"judge": "rules", "judge_url": "https://x"}})

    def test_the_engine_must_be_a_url(self):
        with self.assertRaisesRegex(schema.SchemaError, "engine must be a URL"):
            schema.parse({"loop": {"engine": "localhost:4780"}})

    def test_the_model_names_its_provider(self):
        spec = schema.parse({"loop": {"model": "openrouter/z-ai/glm-5.3-flash"}})
        self.assertEqual(spec.loop.model, "openrouter/z-ai/glm-5.3-flash")

    def test_an_unknown_model_provider_is_refused(self):
        with self.assertRaisesRegex(schema.SchemaError, "not a provider"):
            schema.parse({"loop": {"model": "nope/model"}})

    def test_a_model_without_a_name_is_refused(self):
        with self.assertRaisesRegex(schema.SchemaError, "names no model"):
            schema.parse({"loop": {"model": "faux/"}})

    def test_a_negative_budget_is_refused(self):
        with self.assertRaisesRegex(schema.SchemaError, "budget must be a number"):
            schema.parse({"loop": {"budget": -1}})

    def test_malformed_toml_raises_schema_error(self):
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "capstan.toml"
            bad.write_text("[loop\n")
            with self.assertRaisesRegex(schema.SchemaError, "invalid TOML"):
                schema.load(bad)

    def test_newline_in_text_is_refused(self):
        with self.assertRaisesRegex(schema.SchemaError, "single line"):
            schema.parse({"loop": {"workspace": "/tmp\nExecStart=/bin/sh"}})

    def test_resolve_workspace_uses_config_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = Path(directory) / "capstan.toml"
            cfg.write_text('[loop]\nworkspace = "."\n')
            spec = schema.load(cfg)
            self.assertEqual(schema.resolve_workspace(spec, cfg), Path(directory).resolve())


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


if __name__ == "__main__":
    unittest.main()

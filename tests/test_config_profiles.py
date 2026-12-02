"""Tests for AgentFork quota/model tiering profiles, local config overrides, and CLI."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from agentfork.adapters.agy import handle_pre_tool_use
from agentfork.cli import main as cli_main
from agentfork.core import config as cfg_mod


class TestConfigProfiles(unittest.TestCase):
    def test_profile_presets_and_explicit_role_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "config.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "profile": "quality",
                        "roles": {"scout": {"cli": "agy", "model": "flash"}},
                    },
                    f,
                )
            cfg = cfg_mod.load_config(path=p)
            self.assertEqual(cfg["profile"], "quality")
            self.assertFalse(cfg["auto_route_flash"])
            # Explicit role override wins over profile preset
            self.assertEqual(cfg["roles"]["scout"]["model"], "flash")
            # Other roles inherit from quality preset
            self.assertEqual(cfg["roles"]["verifier"]["model"], "pro")

    def test_project_local_config_overrides_global(self):
        with tempfile.TemporaryDirectory() as tmp:
            global_cfg = os.path.join(tmp, "global.json")
            repo_dir = os.path.join(tmp, "repo")
            local_dir = os.path.join(repo_dir, ".agentfork")
            os.makedirs(local_dir, exist_ok=True)
            with open(global_cfg, "w", encoding="utf-8") as f:
                json.dump({"profile": "economy"}, f)
            with open(os.path.join(local_dir, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"profile": "quality"}, f)

            orig_cfg_path = cfg_mod.CONFIG_PATH
            orig_legacy = cfg_mod.LEGACY_TOKEN_GUARD_CONFIG
            try:
                cfg_mod.CONFIG_PATH = global_cfg
                cfg_mod.LEGACY_TOKEN_GUARD_CONFIG = os.path.join(tmp, "nonexistent.json")
                cfg = cfg_mod.load_config(work_dir=repo_dir)
                self.assertEqual(cfg["profile"], "quality")
                self.assertFalse(cfg["auto_route_flash"])
                self.assertEqual(cfg["roles"]["scout"]["model"], "pro")
            finally:
                cfg_mod.CONFIG_PATH = orig_cfg_path
                cfg_mod.LEGACY_TOKEN_GUARD_CONFIG = orig_legacy

    def test_quality_profile_disables_flash_downgrade_but_keeps_4x_guard(self):
        cfg = cfg_mod.load_config(path=None)
        cfg_mod._apply_layer(cfg, {"profile": "quality"})

        # Research subagent should NOT be overwritten to flash when auto_route_flash is False
        res = handle_pre_tool_use(
            {
                "modelName": "MODEL_GEMINI_4_NEON_HIGH",
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "research", "Role": "Codebase Scout", "Prompt": "Scan repo"},
                },
            },
            cfg=cfg,
        )
        self.assertEqual(res["decision"], "allow")
        self.assertNotIn("overwrite", res)

        # 4x custom agent guard must STILL block custom agents in quality mode
        blocked = handle_pre_tool_use(
            {
                "modelName": "MODEL_GEMINI_4_NEON_HIGH",
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "my-custom-agent", "Role": "Coder", "Prompt": "Edit"},
                },
            },
            cfg=cfg,
        )
        self.assertEqual(blocked["decision"], "deny")

    def test_cli_profile_set_local_and_rule_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = cli_main(["profile", "set", "quality", "--local", "--cwd", tmp])
            self.assertEqual(rc, 0)
            local_path = os.path.join(tmp, ".agentfork", "config.json")
            self.assertTrue(os.path.isfile(local_path))
            with open(local_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["profile"], "quality")
            self.assertFalse(saved["auto_route_flash"])
            self.assertEqual(saved["roles"]["scout"]["model"], "pro")

            # Sync rule block updates existing managed block idempotently
            rule_file = os.path.join(tmp, "AGENTS.md")
            with open(rule_file, "w", encoding="utf-8") as f:
                f.write("# User Rules\n")
            cfg_mod.sync_rule_block_file(rule_file, profile="balanced")
            cfg_mod.sync_rule_block_file(rule_file, profile="quality")
            with open(rule_file, "r", encoding="utf-8") as f:
                text = f.read()
            self.assertEqual(text.count("<!-- AGENTFORK:START -->"), 1)
            self.assertIn("<!-- profile: quality -->", text)
            self.assertIn("Quality-First Profile", text)


if __name__ == "__main__":
    unittest.main()

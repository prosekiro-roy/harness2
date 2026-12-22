# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""The checkout's own agent harness stays consistent across Claude Code, Codex and OpenCode."""

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = _load("agent_guard")
verify = _load("agent_verify")


def _event(kind: str, **tool_input) -> dict:
    return {"hook_event_name": kind, "cwd": str(ROOT), "tool_input": tool_input}


class AgentHarnessTest(unittest.TestCase):
    def test_checkout_harness_is_consistent(self):
        self.assertEqual(verify.harness_errors(), [])

    def test_drift_between_tools_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "checkout"
            copy.mkdir()
            for rel in ("AGENTS.md", "CLAUDE.md", ".agents", ".claude", ".codex", ".opencode"):
                src = ROOT / rel
                if src.is_dir():
                    shutil.copytree(src, copy / rel, symlinks=True)
                else:
                    shutil.copy(src, copy / rel)
            shutil.copytree(ROOT / "scripts", copy / "scripts")
            self.assertEqual(verify.harness_errors(copy), [])

            (copy / ".codex" / "hooks.json").write_text('{"hooks": {}}')
            (copy / ".opencode" / "agent" / "harness-reviewer.md").unlink()
            skill = copy / ".agents" / "skills" / "untriggered"
            skill.mkdir()
            (skill / "SKILL.md").write_text("---\ndescription: never named\n---\nbody\n")
            (copy / "CLAUDE.md").write_text("separate instructions\n")

            errors = " | ".join(verify.harness_errors(copy))
        self.assertIn("must declare the same hooks", errors)
        self.assertIn("harness-reviewer has no .opencode/agent/harness-reviewer.md", errors)
        self.assertIn("untriggered", errors)
        self.assertIn("CLAUDE.md must import @AGENTS.md", errors)


class AgentGuardTest(unittest.TestCase):
    def test_edits_to_credentials_and_downloads_are_refused(self):
        for tool_input in (
            {"file_path": ".env"},
            {"filePath": str(ROOT / "dependencies" / "opencode" / "package.json")},
            {"command": "*** Begin Patch\n*** Update File: dependencies/harvey-labs/a.py\n@@\n"},
        ):
            with self.subTest(tool_input=tool_input):
                self.assertIsNotNone(guard.decide(_event("PreToolUse", **tool_input)))

    def test_ordinary_edits_pass(self):
        for name in ("harness2/config.py", ".env.example", "dependencies/PINNED.md", "/tmp/.env"):
            with self.subTest(name=name):
                self.assertIsNone(guard.decide(_event("PreToolUse", file_path=name)))
                self.assertIsNone(guard.decide(_event("PostToolUse", file_path=name)))

    def test_changed_release_asset_gets_a_checksum_reminder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asset = root / "third_party" / "runner.py"
            asset.parent.mkdir()
            asset.write_text("changed\n")
            (root / "dependencies").mkdir()
            (root / "dependencies" / "ASSETS.json").write_text(
                json.dumps({"third_party/runner.py": "0" * 64})
            )
            old = guard.ROOT, guard.ASSETS
            guard.ROOT, guard.ASSETS = root, root / "dependencies" / "ASSETS.json"
            try:
                event = {
                    "hook_event_name": "PostToolUse",
                    "cwd": str(root),
                    "tool_input": {"file_path": "third_party/runner.py"},
                }
                self.assertIn("update-release-assets", guard.decide(event))
            finally:
                guard.ROOT, guard.ASSETS = old

    def test_hook_output_blocks_in_the_claude_code_schema(self):
        run = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "agent_guard.py")],
            input=json.dumps(_event("PreToolUse", file_path=".env")),
            capture_output=True,
            text=True,
            check=True,
        )
        out = json.loads(run.stdout)
        self.assertEqual(out["decision"], "block")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()

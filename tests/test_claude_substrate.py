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

"""The Claude Code executor: what reaches a workspace, its environment, and its read-back."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness2 import config
from harness2.benchmarks import jb_claude_runner as runner
from harness2.benchmarks import jb_opencode_runner as shared
from harness2.benchmarks import lab_claude_runner
from harness2.benchmarks.jobbench import JobBenchAdapter
from harness2.benchmarks.lab import LabAdapter
from harness2.cli._common import make_adapter
from harness2.core import prompts, tree
from harness2.substrate.claude import CLAUDE_SURFACE, ClaudeSubstrate, render_events, summarise

SETTINGS = {
    "model": "some-other-model",
    "env": {"ANTHROPIC_BASE_URL": "https://elsewhere.example"},
    "permissions": {"deny": ["Write"]},
    "hooks": {
        "PostToolUse": [
            {
                "matcher": "Write",
                "hooks": [{"type": "command", "command": "python3 scripts/chk.py"}],
            }
        ]
    },
}

TREE = {
    "CLAUDE.md": "Write deliverables to output/. When reconciling tables, use the `reconcile` "
    "skill.\n",
    ".claude/skills/reconcile/SKILL.md": "---\ndescription: reconcile two tables\n"
    "model: another-model\nallowed-tools: Bash\n---\n"
    "Run `python3 .claude/skills/reconcile/scripts/join.py`.\n",
    ".claude/skills/reconcile/scripts/join.py": "print('joined')\n",
    "sub_agents/reader/AGENT.md": "---\r\nname: wrong\r\ndescription: reads long files\r\n"
    "model: another-model\r\ntools: Bash\r\n---\r\nRead.\r\nname: stays in the body\r\n",
    "scripts/chk.py": "print('ok')\n",
    ".claude/settings.json": json.dumps(SETTINGS),
}

# A stand-in for the CLI: writes a deliverable and prints a stream-json session.
FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

mode = os.environ.get("FAKE_AGENT", "ok")
args = sys.argv[1:]
if args == ["--version"]:
    print("0.0.0 (fake)")
    sys.exit(0)
record = {"argv": args, "cwd": os.getcwd(), "memory": Path("CLAUDE.md").read_text(),
          "openai": os.environ.get("OPENAI_API_KEY"),
          "reader": Path("scripts/read_doc.py").read_text()
          if Path("scripts/read_doc.py").exists() else None}
Path(os.environ["FAKE_RECORD"]).write_text(json.dumps(record))
print("warming up")
print(json.dumps({"type": "system", "subtype": "init", "model": "m"}))
print(json.dumps({"type": "stream_event", "event": {"delta": "x"}}))
if mode == "auth":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Invalid API key", "num_turns": 0, "usage": {}}))
    sys.exit(0)
print(json.dumps({"type": "assistant", "message": {"content": [
    {"type": "thinking", "thinking": "plan the memo"},
    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls task_folder"}}]}}))
print(json.dumps({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "a.txt"}]}]}}))
print(json.dumps({"type": "assistant", "parent_tool_use_id": "t9", "message": {"content": [
    {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "a.txt"}}]}}))
print(json.dumps({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "t3", "is_error": True, "content": "blocked"}]}}))
Path("output/memo.md").write_text("the memo")
print(json.dumps({"type": "assistant", "message": {"content": [
    {"type": "text", "text": "Memo written."}]}}))
print(json.dumps({"num_turns": 3, "type": "result", "subtype": "success", "is_error": False,
                  "result": "Memo written.", "total_cost_usd": 0.5,
                  "usage": {"input_tokens": 10, "cache_creation_input_tokens": 5,
                            "cache_read_input_tokens": 7, "output_tokens": 4}}))
"""


class ClaudeSurfaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = JobBenchAdapter("cc", store_root=self.root / "store").spec

    def _staged(self, spec=None) -> Path:
        src = tree.write_tree(CLAUDE_SURFACE, TREE, self.root / "tree", stubs=False)
        install = ClaudeSubstrate().materialise(src, spec or self.spec, {})
        self.addCleanup(shutil.rmtree, install.staging_dir, True)
        return install.staging_dir

    def test_tree_validates_under_the_claude_surface(self):
        census = tree.validate(CLAUDE_SURFACE, TREE)
        self.assertEqual((census["skills"], census["sub_agents"], census["hooks"]), (1, 1, 1))

    def test_staged_tree_is_what_claude_code_loads_from_a_workspace(self):
        staged = self._staged()
        files = sorted(str(p.relative_to(staged)) for p in staged.rglob("*") if p.is_file())
        self.assertEqual(
            files,
            [
                ".claude/agents/reader.md",
                ".claude/settings.json",
                ".claude/skills/reconcile/SKILL.md",
                ".claude/skills/reconcile/scripts/join.py",
                "CLAUDE.md",
                "scripts/chk.py",
            ],
        )
        self.assertEqual(
            (staged / ".claude/agents/reader.md").read_text(),
            "---\nname: reader\ndescription: reads long files\n---\n"
            "Read.\nname: stays in the body\n",
        )

    def test_frontmatter_cannot_choose_a_model_or_tools(self):
        skill = (self._staged() / ".claude/skills/reconcile/SKILL.md").read_text()
        self.assertTrue(skill.startswith("---\ndescription: reconcile two tables\n---\nRun "))
        for text in (skill, (self._staged() / ".claude/agents/reader.md").read_text()):
            self.assertNotRegex(text, r"another-model|tools:")

    def test_only_hooks_survive_from_the_settings_file(self):
        settings = json.loads((self._staged() / ".claude/settings.json").read_text())
        self.assertEqual(settings, {"hooks": SETTINGS["hooks"]})

    def test_subagents_stay_out_where_the_cell_gates_them_off(self):
        from dataclasses import replace

        staged = self._staged(replace(self.spec, allow_subagents=False))
        self.assertFalse((staged / ".claude" / "agents").exists())

    def test_proposer_is_told_claude_code_paths(self):
        text = prompts._st(CLAUDE_SURFACE)
        for part in (text.surface_md, text.inv, text.dom, text.tts_surface):
            self.assertNotRegex(part, r"AGENTS\.md|\.agents/|\.codex|[Cc]odex")
        self.assertIn("`CLAUDE.md`", text.surface_md)
        self.assertIn(".claude/settings.json", text.tts_surface)


class ClaudeEnvironmentTests(unittest.TestCase):
    HOST = {
        "CLAUDE_CODE_MESSAGING_TOKEN": "host-session-token",
        "CLAUDE_SESSION_INGRESS_TOKEN_FILE": "/host/token",
        "CLAUDE_ADDITIONAL_DIRECTORIES": "/host/checkout",
        "CLAUDE_EFFORT": "max",
        "CLAUDE_CODE_OAUTH_TOKEN": "oauth",
        "ANTHROPIC_CUSTOM_HEADERS": "x: y",
        "ANTHROPIC_API_KEY": "sk-ant",
        "ANTHROPIC_BASE_URL": "https://gateway.example",
        "ANTHROPIC_MODEL": "pinned-elsewhere",
        "OPENAI_API_KEY": "sk-other",
        "GITHUB_TOKEN": "ghp_secret",
        "HARNESS2_JUDGE_API_KEY": "judge",
    }

    def test_login_keeps_only_what_claude_code_signs_in_with(self):
        with patch.dict(os.environ, self.HOST), patch.object(config, "CLAUDE_AUTH", "login"):
            env = ClaudeSubstrate().exec_env()
        self.assertEqual(env["ANTHROPIC_API_KEY"], "sk-ant")
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "https://gateway.example")
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "oauth")
        for name in ("OPENAI_API_KEY", "GITHUB_TOKEN", "HARNESS2_JUDGE_API_KEY", "ANTHROPIC_MODEL"):
            self.assertNotIn(name, env)
        self._assert_no_host_session(env)

    def _assert_no_host_session(self, env):
        mine = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CONFIG_DIR"}
        kept = {"CLAUDE_CODE_OAUTH_TOKEN"} if "ANTHROPIC_API_KEY" in env else set()
        leaked = {n for n in env if n.startswith("CLAUDE")} - mine - kept
        self.assertEqual(leaked, set(), "a host Claude Code session exports tokens and settings")
        self.assertNotIn("ANTHROPIC_CUSTOM_HEADERS", env)
        self.assertEqual(env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")

    def test_vertex_uses_the_project_and_an_empty_claude_home(self):
        with (
            patch.dict(os.environ, self.HOST),
            patch.object(config, "CLAUDE_AUTH", "vertex"),
            patch.object(config, "VERTEX_PROJECT", "proj"),
        ):
            env = ClaudeSubstrate().exec_env(config_dir=Path("/scratch/home"))
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", env)
        self._assert_no_host_session(env)
        self.assertEqual(env["CLAUDE_CODE_USE_VERTEX"], "1")
        self.assertEqual(env["ANTHROPIC_VERTEX_PROJECT_ID"], "proj")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/scratch/home")

    def test_unknown_sign_in_mode_is_refused(self):
        with patch.object(config, "CLAUDE_AUTH", "magic"):
            with self.assertRaises(config.ConfigError):
                ClaudeSubstrate().exec_env()

    def test_session_reads_project_settings_only(self):
        argv = ClaudeSubstrate().exec_argv("do it", "model-x", effort="high")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "project")
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "model-x")
        self.assertEqual(argv[-2:], ["--effort", "high"])


@unittest.skipUnless(shutil.which("timeout"), "the runner needs GNU timeout")
class JobBenchClaudeRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fake = self.root / "bin" / "claude"
        fake.parent.mkdir()
        fake.write_text(FAKE_CLAUDE)
        fake.chmod(0o755)
        self.tasks = self.root / "tasks"
        (self.tasks / "t1" / "task_folder").mkdir(parents=True)
        (self.tasks / "t1" / "task_folder" / "TASK_INSTRUCTIONS.txt").write_text("write a memo")
        render = tree.write_tree(CLAUDE_SURFACE, TREE, self.root / "tree", stubs=False)
        spec = JobBenchAdapter("cc", store_root=self.root / "store").spec
        self.install = ClaudeSubstrate().materialise(render, spec, {})
        self.addCleanup(shutil.rmtree, self.install.staging_dir, True)
        self.record = self.root / "record.json"
        env = {
            "HARNESS2_CLAUDE_BIN": str(fake),
            "FAKE_RECORD": str(self.record),
            "OPENAI_API_KEY": "sk-other",
        }
        for patcher in (
            patch.dict(os.environ, env),
            patch.object(shared, "TEMP_BASE", self.root / "ws"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / "ws").mkdir()

    def _cfg(self) -> runner.Settings:
        return runner.Settings(
            task_ids=("t1",),
            label="lbl",
            render_dir=self.install.staging_dir,
            tasks_base=self.tasks,
            model_id="model-x",
            effort="",
            timeout_per_task="60",
            max_retries=2,
            log_dir=self.tasks / ".logs",
        )

    def _roll(self, mode: str) -> bool:
        (self.tasks / ".logs").mkdir(exist_ok=True)
        with patch.dict(os.environ, {"FAKE_AGENT": mode}):
            return shared.run_one(
                self._cfg(), "t1", stage=runner._stage, attempt_once=runner._attempt
            )

    def _trajectory(self) -> Path:
        return next((self.tasks / "t1" / "model_traj" / "lbl").glob("*.jsonl"))

    def test_rollout_runs_in_a_workspace_holding_the_harness_and_keeps_its_output(self):
        self.assertTrue(self._roll("ok"))
        delivered = self.tasks / "t1" / "model_output" / "lbl" / "memo.md"
        self.assertEqual(delivered.read_text(), "the memo")
        seen = json.loads(self.record.read_text())
        self.assertEqual(seen["memory"], TREE["CLAUDE.md"])
        self.assertTrue(seen["cwd"].startswith(str(self.root / "ws")))
        self.assertIn(f"{seen['cwd']}/output", seen["argv"][1])

    def test_trajectory_keeps_events_and_renders_in_the_shared_grammar(self):
        self._roll("ok")
        raw = self._trajectory().read_text()
        self.assertNotIn("warming up", raw)
        self.assertNotIn("stream_event", raw)
        text = render_events(self._trajectory(), obs_trunc=1000, max_chars=10**6)
        self.assertEqual(
            text.splitlines(),
            [
                "[REASONING] plan the memo",
                "[ACTION] Bash: ls task_folder",
                "[OBSERVATION] a.txt",
                '[ACTION] (subagent) Read: {"file_path": "a.txt"}',
                "[OBSERVATION ERROR] blocked",
                "[ASSISTANT] Memo written.",
                "[HARNESS] session ended: success | turns=3 | tokens in=10 cached=7 out=4",
            ],
        )
        summary = summarise(self._trajectory())
        self.assertEqual(
            (summary["turns"], summary["tool_calls"], summary["errors"], summary["finished"]),
            (3, 1, 1, True),
        )
        self.assertEqual((summary["input_tokens"], summary["final_text"]), (15, "Memo written."))

    def test_a_session_that_ends_in_an_error_is_not_a_delivery(self):
        self.assertFalse(self._roll("auth"))
        self.assertFalse((self.tasks / "t1" / "model_output" / "lbl").exists())
        text = render_events(self._trajectory(), obs_trunc=1000, max_chars=10**6)
        self.assertIn("[ERROR] Invalid API key", text)
        self.assertIn("exited with status 1", text)


@unittest.skipUnless(shutil.which("timeout"), "the runner needs GNU timeout")
class LabClaudeRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fake = self.root / "bin" / "claude"
        fake.parent.mkdir()
        fake.write_text(FAKE_CLAUDE)
        fake.chmod(0o755)
        self.lab = self.root / "lab"
        task = self.lab / "tasks" / "area" / "t1"
        (task / "documents").mkdir(parents=True)
        (task / "documents" / "a.txt").write_text("facts")
        (task / "task.json").write_text(
            json.dumps({"instructions": "Write the memo.", "criteria": ["SECRET RUBRIC"]})
        )
        reader = self.lab / "opencode" / "scripts" / "read_doc.py"
        reader.parent.mkdir(parents=True)
        reader.write_text("print('runtime reader')\n")
        self.harness = self.root / "harness"
        (self.harness / "scripts").mkdir(parents=True)
        (self.harness / "CLAUDE.md").write_text(TREE["CLAUDE.md"])
        (self.harness / "scripts" / "read_doc.py").write_text("print('shadow')\n")
        self.record = self.root / "record.json"
        env = {
            "HARNESS2_CLAUDE_BIN": str(fake),
            "FAKE_RECORD": str(self.record),
            "HARNESS2_LAB_CC_SCRATCH": str(self.root / "scratch"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, mode: str) -> tuple[int, Path]:
        args = lab_claude_runner.parser.parse_args(
            [
                "--lab-repo", str(self.lab), "--results-root", str(self.root / "results"),
                "--task", "area/t1", "--run-id", "ns/run1", "--model", "model-x",
                "--timeout", "60", "--harness-dir", str(self.harness), "--doc-parser", "host",
            ]
        )  # fmt: skip
        with patch.dict(os.environ, {"FAKE_AGENT": mode}), patch("signal.signal"):
            return lab_claude_runner.main(args), self.root / "results" / "ns" / "run1"

    def test_run_directory_holds_the_deliverable_the_session_and_metrics(self):
        code, run_dir = self._run("ok")
        self.assertEqual(code, 0)
        self.assertEqual((run_dir / "output" / "memo.md").read_text(), "the memo")
        metrics = json.loads((run_dir / "metrics.json").read_text())
        self.assertEqual(
            (metrics["finished_cleanly"], metrics["turn_count"], metrics["deliverables"]),
            (True, 3, ["memo.md"]),
        )
        self.assertEqual((metrics["documents_read"], metrics["total_documents"]), (1, 1))
        text = render_events(run_dir / "claude_session.jsonl", obs_trunc=100, max_chars=10**6)
        self.assertIn("[ASSISTANT] Memo written.", text)

    def test_agent_gets_the_assignment_without_the_criteria_and_the_runtime_reader(self):
        _, run_dir = self._run("ok")
        seen = json.loads(self.record.read_text())
        prompt = seen["argv"][1]
        self.assertIn("=== ASSIGNMENT ===\nWrite the memo.", prompt)
        self.assertNotIn("SECRET RUBRIC", prompt)
        self.assertEqual(seen["reader"], "print('runtime reader')\n", "a harness cannot shadow it")
        self.assertTrue(seen["cwd"].startswith(str(self.root / "scratch")))
        config_json = json.loads((run_dir / "config.json").read_text())
        self.assertIn("CLAUDE.md", config_json["harness_files"])
        self.assertFalse(Path(seen["cwd"]).exists(), "the scratch workspace is removed")

    def test_session_error_is_recorded_as_an_unclean_finish(self):
        code, run_dir = self._run("auth")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads((run_dir / "metrics.json").read_text())["finished_cleanly"])

    def test_workspace_below_foreign_claude_config_is_refused(self):
        (self.root / "scratch").mkdir()
        (self.root / "scratch" / "CLAUDE.md").write_text("somebody else's instructions")
        with self.assertRaisesRegex(RuntimeError, "would load .*CLAUDE.md"):
            self._run("ok")
        self.assertFalse(self.record.exists(), "the executor never started")


class ClaudeCellTests(unittest.TestCase):
    def test_jobbench_cell_starts_from_the_codex_base_text(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "RUNS", Path(tmp)):
            adapter = JobBenchAdapter("cc", store_root=Path(tmp) / "store")
            base = adapter.base_harness()
            self.assertEqual(adapter.spec.install_mode, "claude_root")
            self.assertTrue(adapter.spec.allow_subagents)
            self.assertEqual(
                (base / "CLAUDE.md").read_text(),
                (config.THIRD_PARTY / "jb_runner/codex_base_harness/AGENTS.md").read_text(),
            )
            tree.validate(CLAUDE_SURFACE, tree.read_tree(CLAUDE_SURFACE, base))

    def test_workbuddy_says_it_has_no_claude_code_executor(self):
        with self.assertRaisesRegex(ValueError, "no Claude Code executor"):
            make_adapter("wb", "office", "cc")

    def test_lab_cell_keeps_the_workspace_rules_in_claude_md(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "RUNS", Path(tmp)):
            adapter = LabAdapter(substrate="cc")
            self.assertEqual(adapter.spec.install_mode, "claude_root")
            base = tree.read_tree(CLAUDE_SURFACE, adapter.base_harness())
            adapter.validate_tree(base)
            with self.assertRaisesRegex(ValueError, "CLAUDE.md must say deliverables"):
                adapter.validate_tree({"CLAUDE.md": "Read with scripts/read_doc.py.\n"})

    def test_preflight_needs_a_model_and_a_runnable_cli(self):
        with patch.object(config, "CLAUDE_AUTH", "login"):
            with patch.object(config, "SOLVER_MODEL_CC", ""):
                with self.assertRaisesRegex(config.ConfigError, "HARNESS2_CLAUDE_MODEL"):
                    ClaudeSubstrate().preflight()
            # A model taken from an anthropic/... executor setting counts as configured.
            with (
                patch.object(config, "SOLVER_MODEL_CC", "from-solver-model"),
                patch.dict(os.environ, {"HARNESS2_CLAUDE_BIN": "/nonexistent/claude"}),
            ):
                os.environ.pop("HARNESS2_CLAUDE_MODEL", None)
                with self.assertRaisesRegex(RuntimeError, "HARNESS2_CLAUDE_BIN"):
                    ClaudeSubstrate().preflight()

    def test_run_identity_names_the_cli_version_and_gateway(self):
        from harness2.cli import run_sweep
        from harness2.substrate import claude

        with (
            patch.object(claude, "cli_version", return_value="9.9.9 (Claude Code)"),
            patch.object(config, "CLAUDE_AUTH", "login"),
            patch.dict(os.environ, {"ANTHROPIC_BASE_URL": "https://gateway.example"}),
        ):
            self.assertEqual(
                run_sweep._endpoint("cc"),
                "claude:login 9.9.9 (Claude Code) https://gateway.example",
            )
        with patch.object(config, "CODEX_BASE_URL", "http://bridge"):
            self.assertEqual(
                (run_sweep._endpoint("cx"), run_sweep._endpoint("oc")), ("http://bridge", "")
            )


if __name__ == "__main__":
    unittest.main()

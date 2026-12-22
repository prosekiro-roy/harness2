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

"""Running the improver through Claude Code, so a run need not involve OpenCode at all."""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from harness2 import config, preflight
from harness2.cli import run_sweep, setup
from harness2.core import proposer as proposer_module
from harness2.core.proposer import Proposer
from harness2.core.spec import ChannelSpec, resolve_channel_model


def _settings(**values):
    """Patch config as if .env had chosen these values."""
    stack = contextlib.ExitStack()
    for name, value in values.items():
        stack.enter_context(patch.object(config, name, value))
    return stack


CLAUDE_ONLY = dict(
    IMPROVER_CHANNEL="claude_cli",
    DEFAULT_PROPOSER_CHANNEL="claude_cli",
    PROPOSER_MODEL_BY_CHANNEL={"opencode": "", "claude_cli": "claude-x"},
    SOLVER_MODEL_OC="",
    IMPROVER_MODEL="",
    SOLVER_MODEL_CC="claude-x",
    CLAUDE_AUTH="login",
)


class ImproverChannelTests(unittest.TestCase):
    def test_claude_only_configuration_needs_no_opencode_model(self):
        with _settings(**CLAUDE_ONLY), patch.dict(os.environ, {"HARNESS2_SOLVER_MODEL": ""}):
            config.validate_models(substrate="cc")
            self.assertFalse(config.needs_opencode("cc"))
            self.assertTrue(config.needs_opencode("oc"))
            channel = resolve_channel_model(None, None)
        self.assertEqual((channel.kind, channel.model), ("claude_cli", "claude-x"))

    def test_default_channel_still_requires_opencode_models(self):
        opencode = dict(CLAUDE_ONLY, IMPROVER_CHANNEL="opencode")
        with _settings(**opencode), patch.dict(os.environ, {"HARNESS2_SOLVER_MODEL": ""}):
            self.assertTrue(config.needs_opencode("cc"))
            with self.assertRaisesRegex(config.ConfigError, "provider/model"):
                config.validate_models(substrate="cc")
            with self.assertRaisesRegex(config.ConfigError, "HARNESS2_SOLVER_MODEL"):
                config.validate_models(substrate="oc")

    def test_claude_improver_rejects_an_opencode_style_model(self):
        bad = dict(CLAUDE_ONLY, PROPOSER_MODEL_BY_CHANNEL={"claude_cli": "anthropic/claude-x"})
        with _settings(**bad), self.assertRaisesRegex(config.ConfigError, "bare Anthropic"):
            config.validate_models(substrate="cc")

    def test_unknown_channel_is_refused(self):
        with _settings(**dict(CLAUDE_ONLY, IMPROVER_CHANNEL="gpt")):
            with self.assertRaisesRegex(config.ConfigError, "HARNESS2_IMPROVER_CHANNEL"):
                config.validate_models(substrate="cc")

    def test_run_identity_names_the_improver_cli(self):
        from harness2.substrate import claude

        with _settings(**CLAUDE_ONLY), patch.object(claude, "cli_version", return_value="9.9"):
            with patch.dict(os.environ, {"ANTHROPIC_BASE_URL": ""}):
                self.assertEqual(run_sweep._improver(), "claude-x via claude:login 9.9")
        with _settings(IMPROVER_CHANNEL="opencode", IMPROVER_MODEL="google-vertex/g"):
            self.assertEqual(run_sweep._improver(), "google-vertex/g")


class ClaudeImproverSessionTests(unittest.TestCase):
    def test_session_is_isolated_and_pinned_to_the_configured_model(self):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen.update(cmd=cmd, env=kwargs["env"], cwd=kwargs["cwd"], stdin=kwargs["input"])
            reply = {"result": "<notes>kept</notes>", "subtype": "success", "total_cost_usd": 0.25}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(reply), "")

        host = {
            "CLAUDE_CODE_MESSAGING_TOKEN": "host-session-token",
            "CLAUDE_EFFORT": "max",
            "ANTHROPIC_MODEL": "pinned-elsewhere",
            "ANTHROPIC_API_KEY": "sk-ant",
            "OPENAI_API_KEY": "sk-other",
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            _settings(CLAUDE_AUTH="login"),
            patch.dict(os.environ, host),
            patch.object(proposer_module.subprocess, "run", fake_run),
        ):
            improver = Proposer(ChannelSpec("claude_cli", "claude-x"), audit_dir=Path(tmp))
            reply = improver.call("edit the harness", None, "probe", system="be careful")
        self.assertEqual((reply.text, reply.cost_usd), ("<notes>kept</notes>", 0.25))
        cmd = seen["cmd"]
        self.assertEqual(cmd[cmd.index("--model") + 1], "claude-x")
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "project")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(seen["env"]["ANTHROPIC_API_KEY"], "sk-ant")
        for name in (
            "CLAUDE_CODE_MESSAGING_TOKEN",
            "CLAUDE_EFFORT",
            "ANTHROPIC_MODEL",
            "OPENAI_API_KEY",
        ):
            self.assertNotIn(name, seen["env"])

    def test_vertex_sign_in_uses_the_improver_project(self):
        with _settings(CLAUDE_AUTH="vertex", VERTEX_PROJECT="default-project"):
            improver = Proposer(ChannelSpec("claude_cli", "claude-x"), project="p", region="r")
            env = improver.env()
        self.assertEqual(
            (
                env["CLAUDE_CODE_USE_VERTEX"],
                env["ANTHROPIC_VERTEX_PROJECT_ID"],
                env["CLOUD_ML_REGION"],
            ),
            ("1", "p", "r"),
        )


class ReadinessTests(unittest.TestCase):
    @staticmethod
    def _run(cmd, **_kwargs):
        """Every probe succeeds, except starting a CLI that is not there."""
        if str(cmd[0]).startswith("/nonexistent"):
            raise FileNotFoundError(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, "1", "")

    def _errors(self, substrate="cc", solver="", **values) -> str:
        adapter = SimpleNamespace(
            substrate=SimpleNamespace(name=substrate),
            spec=SimpleNamespace(name="jb"),
            tasks=lambda: [],
            preflight=lambda: None,
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            _settings(**values, DEPENDENCIES=Path(tmp), OPENCODE_DIR=Path(tmp) / "opencode"),
            patch.object(preflight, "missing_runners", return_value=""),
            patch.object(subprocess, "run", self._run),
            patch.dict(os.environ, {"HARNESS2_SOLVER_MODEL": solver}),
        ):
            return " | ".join(preflight.check(adapter))

    def test_claude_only_run_is_ready_without_an_opencode_checkout(self):
        self.assertEqual(self._errors(**CLAUDE_ONLY), "")

    def test_opencode_improver_still_demands_its_checkout(self):
        errors = self._errors(
            **dict(CLAUDE_ONLY, IMPROVER_CHANNEL="opencode", IMPROVER_MODEL="google-vertex/g")
        )
        self.assertIn("OpenCode checkout missing", errors)
        self.assertIn("OpenCode dependencies missing", errors)

    def test_claude_improver_is_checked_beside_an_opencode_executor(self):
        mixed = dict(CLAUDE_ONLY, SOLVER_MODEL_OC="google-vertex/g", VERTEX_PROJECT="p")
        with patch.dict(os.environ, {"HARNESS2_CLAUDE_BIN": "/nonexistent/claude"}):
            errors = self._errors(substrate="oc", solver="google-vertex/g", **mixed)
        self.assertIn("OpenCode checkout missing", errors)
        self.assertIn("HARNESS2_CLAUDE_BIN", errors)

    def test_setup_skips_opencode_only_when_nothing_uses_it(self):
        def plan(**values) -> str:
            out = io.StringIO()
            with _settings(**values), contextlib.redirect_stdout(out):
                with patch.object(setup.install, "missing_runners", return_value=""):
                    setup.main(["jb", "--substrate", "cc", "--dry-run"])
            return out.getvalue()

        self.assertIn("OpenCode is not used", plan(**CLAUDE_ONLY))
        self.assertNotIn(
            "opencode", plan(**CLAUDE_ONLY).replace("OpenCode is not used", "").lower()
        )
        self.assertIn("opencode", plan(IMPROVER_CHANNEL="opencode").lower())


if __name__ == "__main__":
    unittest.main()

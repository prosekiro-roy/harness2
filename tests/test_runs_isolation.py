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

"""Rollout workspaces must not inherit the agent configuration of an enclosing checkout."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness2.preflight import isolate_runs


def _git_root(path: Path) -> Path:
    out = subprocess.check_output(["git", "-C", str(path), "rev-parse", "--show-toplevel"])
    return Path(out.decode().strip()).resolve()


class RunsIsolationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.checkout = Path(tmp.name).resolve() / "checkout"
        self.checkout.mkdir()
        subprocess.run(["git", "init", "-q", str(self.checkout)], check=True)
        self.runs = self.checkout / "runs"
        home = patch("harness2.preflight.Path.home", return_value=Path(tmp.name) / "home")
        home.start()
        self.addCleanup(home.stop)

    def test_checkout_with_agent_config_gets_a_boundary_at_runs(self):
        (self.checkout / "AGENTS.md").write_text("developer harness\n")
        workspace = self.runs / "lab" / "results" / "oc" / "run" / "workspace"

        self.assertTrue(isolate_runs(self.runs))
        workspace.mkdir(parents=True)

        self.assertEqual(_git_root(workspace), self.runs)
        self.assertFalse(isolate_runs(self.runs), "an existing boundary is left alone")

    def test_skill_directories_count_as_agent_config(self):
        (self.checkout / ".agents" / "skills").mkdir(parents=True)
        self.assertTrue(isolate_runs(self.runs))

    def test_checkout_without_agent_config_is_left_unchanged(self):
        self.assertFalse(isolate_runs(self.runs))
        self.assertFalse(self.runs.exists())

    def test_config_above_the_enclosing_git_root_is_out_of_reach(self):
        (self.checkout.parent / "AGENTS.md").write_text("unrelated\n")
        self.assertFalse(isolate_runs(self.runs))

    def test_user_level_config_is_not_inherited(self):
        loose = self.checkout.parent / "home" / "work" / "runs"
        (self.checkout.parent / "home" / ".claude").mkdir(parents=True)
        self.assertFalse(isolate_runs(loose))

    def test_git_failure_names_the_remedy(self):
        (self.checkout / "AGENTS.md").write_text("developer harness\n")
        with patch("harness2.preflight.subprocess.run", side_effect=FileNotFoundError("git")):
            with self.assertRaisesRegex(RuntimeError, "HARNESS2_RUNS_DIR"):
                isolate_runs(self.runs)


if __name__ == "__main__":
    unittest.main()

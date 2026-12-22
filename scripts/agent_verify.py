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

"""One verification command for coding agents: lint, asset checksums, harness, tests.

`--quick` skips the test suite; `--harness` checks only the agent harness of this checkout.
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SUBAGENT_FILES = (".claude/agents/{}.md", ".opencode/agent/{}.md", ".codex/agents/{}.toml")


def harness_errors(root: Path = ROOT) -> list[str]:
    """Problems in the agent harness of the checkout at `root`.

    The always-on file, skills, scripts and hooks are held to the rules Harness² applies to
    the Codex harnesses it generates; the rest checks that each tool is wired to the same
    source.
    """
    from harness2.core import tree
    from harness2.substrate.codex import CODEX_SURFACE

    errs: list[str] = []
    if not tree.is_tree(CODEX_SURFACE, root):
        return ["AGENTS.md is missing"]
    try:
        tree.validate(CODEX_SURFACE, tree.read_tree(CODEX_SURFACE, root), reserved_scripts=set())
    except ValueError as exc:
        errs += str(exc).split(" | ")

    claude_md = root / "CLAUDE.md"
    if not claude_md.is_file() or "@AGENTS.md" not in claude_md.read_text(encoding="utf-8"):
        errs.append("CLAUDE.md must import @AGENTS.md so Claude Code reads the same instructions")
    skills = root / ".agents" / "skills"
    if (root / ".claude" / "skills").resolve() != skills.resolve():
        errs.append(".claude/skills must be a link to .agents/skills")

    hooks = {}
    for rel in (".codex/hooks.json", ".claude/settings.json"):
        try:
            hooks[rel] = json.loads((root / rel).read_text(encoding="utf-8")).get("hooks")
        except (OSError, ValueError) as exc:
            errs.append(f"{rel}: {exc}")
    if len(hooks) == 2 and len({json.dumps(h, sort_keys=True) for h in hooks.values()}) != 1:
        errs.append(".claude/settings.json and .codex/hooks.json must declare the same hooks")
    if not (root / ".opencode" / "plugin" / "agent_guard.js").is_file():
        errs.append(".opencode/plugin/agent_guard.js is missing, so OpenCode edits are unguarded")

    names = {p.stem for pat in SUBAGENT_FILES for p in root.glob(pat.format("*"))}
    for name in sorted(names):
        for pat in SUBAGENT_FILES:
            if not (root / pat.format(name)).is_file():
                errs.append(f"subagent {name} has no {pat.format(name)}")
    return errs


def _harness() -> int:
    errs = harness_errors()
    for err in errs:
        print(f"agent harness: {err}")
    if not errs:
        print("PASS: agent harness")
    return 1 if errs else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="skip the test suite")
    parser.add_argument("--harness", action="store_true", help="check only the agent harness")
    args = parser.parse_args()
    if args.harness:
        return _harness()

    py = sys.executable
    ruff = [shutil.which("ruff")] if shutil.which("ruff") else [py, "-m", "ruff"]
    steps = [
        ("lint", [*ruff, "check", "."]),
        ("release assets", [py, "scripts/check_provenance.py"]),
        ("agent harness", [py, "scripts/agent_verify.py", "--harness"]),
    ]
    if not args.quick:
        steps.append(("tests", [py, "-m", "pytest", "-q"]))
    failed = []
    for label, cmd in steps:
        print(f"== {label}", flush=True)
        if subprocess.run(cmd, cwd=ROOT).returncode:
            failed.append(label)
    print("FAILED: " + ", ".join(failed) if failed else "ALL PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

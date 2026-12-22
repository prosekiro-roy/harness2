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

"""JobBench Claude Code launcher: stage a task workspace, run `claude -p` in it, keep the
artifacts. Shares the workspace, retry and read-back logic of the OpenCode launcher."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness2.benchmarks import jb_opencode_runner as shared  # noqa: E402
from harness2.substrate.claude import ClaudeSubstrate, require_clean_workspace  # noqa: E402

HARNESS_ENTRIES = ("CLAUDE.md", ".claude", "scripts")


@dataclass(frozen=True)
class Settings:
    task_ids: tuple[str, ...]
    label: str
    render_dir: Path
    tasks_base: Path
    model_id: str
    effort: str
    timeout_per_task: str
    max_retries: int
    log_dir: Path


def _settings() -> Settings:
    """Resolve the environment contract the adapter writes; a bad one exits non-zero."""
    env = os.environ
    missing = [n for n in ("MODEL_ID", "LABEL", "HARNESS_RENDER_DIR", "TASK_IDS") if not env.get(n)]
    if missing:
        raise SystemExit(f"[ERROR] unset: {', '.join(missing)}")
    render_dir = Path(env["HARNESS_RENDER_DIR"])
    if not (render_dir / "CLAUDE.md").is_file():
        raise SystemExit(f"[ERROR] HARNESS_RENDER_DIR has no CLAUDE.md: {render_dir}")
    tasks_base = Path(env.get("TASKS_BASE_DIR") or shared.JOBBENCH / "dataset" / "main")
    return Settings(
        task_ids=tuple(env["TASK_IDS"].split()),
        label=env["LABEL"],
        render_dir=render_dir,
        tasks_base=tasks_base,
        model_id=env["MODEL_ID"],
        effort=env.get("EFFORT", ""),
        timeout_per_task=env.get("TIMEOUT_PER_TASK") or "3600",
        max_retries=int(env.get("MAX_RETRIES") or 2),
        log_dir=tasks_base / ".harness2-logs",
    )


def _stage(task_dir: Path, render_dir: Path, workspace: Path) -> None:
    require_clean_workspace(workspace)
    shutil.rmtree(workspace, ignore_errors=True)
    (workspace / "output").mkdir(parents=True)
    shutil.copytree(task_dir, workspace / "task_folder")
    for entry in HARNESS_ENTRIES:
        src = render_dir / entry
        if src.is_dir():
            shutil.copytree(src, workspace / entry)
        elif src.is_file():
            shutil.copy(src, workspace / entry)


def _env(workspace: Path) -> dict[str, str]:
    env = {**os.environ, **shared._isolation_env(workspace, os.environ.get("PATH", os.defpath))}
    if env.get("CLAUDE_CODE_USE_VERTEX"):
        # No sign-in state is needed, so each rollout gets an empty Claude Code home.
        home = shared._sandbox(workspace) / "claude-config"
        home.mkdir(parents=True, exist_ok=True)
        env["CLAUDE_CONFIG_DIR"] = str(home)
    return env


def _attempt(
    cfg: Settings, workspace: Path, traj_file: Path, log_file: Path, task_name: str, attempt: int
) -> int:
    """Run Claude Code once; its event stream lands in `traj_file`, everything else in the log."""
    prompt = shared.PROMPT.format(
        task_folder=workspace / "task_folder",
        output_dir=workspace / "output",
        workspace=workspace,
    )
    command = [
        "timeout",
        "--kill-after=30s",
        cfg.timeout_per_task,
        *ClaudeSubstrate().exec_argv(prompt, cfg.model_id, effort=cfg.effort),
    ]
    handle, raw = tempfile.mkstemp(prefix=f".{task_name}_a{attempt}.stdout.", dir=traj_file.parent)
    os.close(handle)
    with open(raw, "w", encoding="utf-8") as out, log_file.open("a", encoding="utf-8") as err:
        code = subprocess.run(
            command,
            cwd=workspace,
            env=_env(workspace),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
        ).returncode
    with open(raw, encoding="utf-8", errors="replace") as src:
        traj_file.write_text("".join(ln for ln in src if _is_event(ln)), encoding="utf-8")
    os.unlink(raw)
    if code == 0 and not _succeeded(traj_file):
        code = 1  # an API or sign-in failure can still exit 0; the result event says so
    return code


def _is_event(line: str) -> bool:
    """A stream-json event worth keeping: token deltas only repeat the messages they build."""
    if not line.startswith("{"):
        return False
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return False
    return isinstance(event, dict) and event.get("type") not in (None, "stream_event")


def _succeeded(traj_file: Path) -> bool:
    for line in reversed(traj_file.read_text(encoding="utf-8", errors="replace").splitlines()):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            return event.get("subtype") == "success" and not event.get("is_error")
    return False


def main() -> int:
    cfg = _settings()
    print(f"=== harness eval: LABEL={cfg.label} MODEL={cfg.model_id} (claude) ===", flush=True)
    print(f"render: {cfg.render_dir}", flush=True)
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    shared.TEMP_BASE.mkdir(parents=True, exist_ok=True)
    failed = [
        task_id
        for task_id in cfg.task_ids
        if not shared.run_one(cfg, task_id, stage=_stage, attempt_once=_attempt)
    ]
    print(f"=== harness eval done: {cfg.label} ===", flush=True)
    if failed:
        print(f"no output for: {', '.join(failed)}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

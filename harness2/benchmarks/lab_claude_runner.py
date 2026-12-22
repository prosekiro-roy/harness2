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

"""LAB Claude Code launcher: one task in a scratch workspace, results in a run directory.

Writes the same run directory as the other LAB launchers: `output/`, the raw session
stream, `config.json` and, only when the session produced events, `metrics.json`. The
workspace lives under the system temp directory, never under the runs directory: Claude
Code reads CLAUDE.md from every directory above its workspace.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness2.substrate.claude import (  # noqa: E402
    ClaudeSubstrate,
    cli_version,
    require_clean_workspace,
    summarise,
)

HARNESS_ENTRIES = ("CLAUDE.md", ".claude", "scripts")
SESSION_NAME = "claude_session.jsonl"


def scratch_base() -> Path:
    return Path(os.environ.get("HARNESS2_LAB_CC_SCRATCH") or tempfile.gettempdir()) / (
        "harness2_lab_cc"
    )


def run_dir_for(results_root: Path, run_id: str) -> Path:
    """<results_root>/<run_id>, with path escapes refused."""
    rid = str(run_id).strip()
    if not rid or rid.startswith("/") or ".." in rid.split("/"):
        raise SystemExit(f"bad --run-id {run_id!r}: must be a relative, escape-free id")
    return Path(results_root).resolve() / rid


def build_prompt(instructions: str, workspace: Path) -> str:
    """The assignment message: the instructions verbatim plus the concrete absolute paths."""
    return (
        f"=== WORKSPACE ===\n{workspace}\n\n"
        f"=== DOCUMENTS (read-only) ===\n{workspace / 'documents'}\n\n"
        f"=== OUTPUT DIRECTORY (deliverables go here) ===\n{workspace / 'output'}\n\n"
        f"=== ASSIGNMENT ===\n{instructions.strip()}"
    )


def install_harness(workspace: Path, harness_dir: Path | None, read_doc: Path) -> list[str]:
    """Copy the staged harness to the workspace root; return the installed paths.

    The runtime's read_doc.py is installed last so no harness file can shadow it.
    """
    installed: list[str] = []
    for entry in HARNESS_ENTRIES if harness_dir is not None else ():
        src = Path(harness_dir) / entry
        if src.is_file():
            shutil.copy2(src, workspace / entry)
            installed.append(entry)
        for f in sorted(src.rglob("*")) if src.is_dir() else ():
            if f.is_file() and "__pycache__" not in f.parts:
                dest = workspace / f.relative_to(harness_dir)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dest)
                installed.append(str(f.relative_to(harness_dir)))
    if not read_doc.is_file():
        raise SystemExit(
            f"runtime document reader missing: {read_doc} -- without it every binary "
            f"document 'read' silently returns noise"
        )
    (workspace / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy2(read_doc, workspace / "scripts" / "read_doc.py")
    return installed


def main(args) -> int:
    lab = Path(args.lab_repo).resolve()
    task_dir = lab / "tasks" / args.task
    task = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    run_dir = run_dir_for(Path(args.results_root), args.run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    root = scratch_base() / f"{args.run_id.replace('/', '__')}__{os.getpid()}"
    ws = root / "ws"
    require_clean_workspace(ws)

    def _die(signum, _frame):
        raise SystemExit(128 + signum)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, _die)

    started = datetime.now(timezone.utc).isoformat()
    t0 = time.time()
    try:
        shutil.rmtree(root, ignore_errors=True)
        (ws / "output").mkdir(parents=True)
        if (task_dir / "documents").is_dir():
            shutil.copytree(task_dir / "documents", ws / "documents")
            for p in (ws / "documents").rglob("*"):
                if p.is_file():
                    p.chmod(0o444)
        else:
            (ws / "documents").mkdir()
        harness_dir = Path(args.harness_dir).resolve() if args.harness_dir else None
        installed = install_harness(
            ws, harness_dir, lab / "opencode" / "scripts" / "read_doc.py"
        )
        argv = ClaudeSubstrate().exec_argv(
            build_prompt(str(task.get("instructions", "")), ws),
            args.model,
            effort=args.reasoning_effort,
        )
        (run_dir / "config.json").write_text(
            json.dumps(
                {
                    "runner": "claude",
                    "claude_bin": argv[0],
                    "claude_version": cli_version(),
                    "model": args.model,
                    "reasoning_effort": args.reasoning_effort,
                    "task": args.task,
                    "run_id": args.run_id,
                    "timeout": args.timeout,
                    "harness_dir": str(harness_dir) if harness_dir else None,
                    "harness_files": installed,
                    "doc_parser": args.doc_parser,
                    "workspace": str(ws),
                    "started_at": started,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        env = os.environ.copy()
        env.pop("XDG_DATA_HOME", None)  # read_doc.py sandbox mode needs podman's store
        env.update({"LAB_DOC_PARSER": args.doc_parser, "LAB_BENCH_ROOT": str(lab)})
        if env.get("CLAUDE_CODE_USE_VERTEX"):
            (root / "claude-config").mkdir()
            env["CLAUDE_CONFIG_DIR"] = str(root / "claude-config")
        session = run_dir / SESSION_NAME
        with (
            open(session, "w", encoding="utf-8") as out,
            open(run_dir / "claude_stderr.log", "w", encoding="utf-8") as err,
        ):
            rc = subprocess.run(
                ["timeout", "--kill-after=30s", str(int(max(60, args.timeout))), *argv],
                cwd=str(ws),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
            ).returncode
        wall = time.time() - t0

        graded = run_dir / "output"
        graded.mkdir(parents=True, exist_ok=True)
        for src in (ws / "output").rglob("*"):
            if src.is_file():
                dest = graded / src.relative_to(ws / "output")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
        delivered = sorted(str(p.relative_to(graded)) for p in graded.rglob("*") if p.is_file())

        summary = summarise(session)
        if summary["n_events"] == 0:
            print(
                f"[lab_claude_runner] NO parseable events in {session}; NOT writing "
                f"metrics.json (rc={rc})",
                file=sys.stderr,
            )
            return 2
        if rc == 0 and not (delivered and summary["finished"]):
            rc = 1  # a clean exit without deliverables, or after an API error, is a failure
        text = session.read_text(encoding="utf-8", errors="replace")
        docs = [
            str(p.relative_to(ws / "documents"))
            for p in sorted((ws / "documents").rglob("*"))
            if p.is_file()
        ]
        scratch_left = sorted(
            str(p.relative_to(ws))
            for p in ws.rglob("*")
            if p.is_file()
            and not str(p.relative_to(ws)).startswith(("documents/", "output/", ".claude/"))
        )[:200]
        metrics = {
            "runner": "claude",
            "model": args.model,
            "task": args.task,
            "run_id": args.run_id,
            "turn_count": summary["turns"],
            "tool_calls": summary["tool_calls"],
            "stream_errors": summary["errors"],
            "input_tokens": summary["input_tokens"],
            "cached_input_tokens": summary["cached_input_tokens"],
            "output_tokens": summary["output_tokens"],
            "total_tokens": summary["input_tokens"] + summary["output_tokens"],
            "cost_usd": summary["cost_usd"],
            "wall_clock_seconds": round(wall, 1),
            "finished_cleanly": rc == 0,
            "exit_code": rc,
            "deliverables": delivered,
            "documents_read": sum(1 for rel in docs if rel in text),
            "total_documents": len(docs),
            "harness_dir": str(harness_dir) if harness_dir else None,
            "harness_files": installed,
            "workspace_scratch_files": scratch_left,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        print(
            f"[lab_claude_runner] {args.run_id}: rc={rc} turns={summary['turns']} "
            f"tools={summary['tool_calls']} wall={wall:.0f}s "
            f"deliverables={', '.join(delivered) or 'NONE'}"
        )
        return rc
    finally:
        shutil.rmtree(root, ignore_errors=True)


parser = argparse.ArgumentParser(description="Run one LAB task through Claude Code")
parser.add_argument("--lab-repo", required=True, help="The harvey-labs checkout")
parser.add_argument("--results-root", required=True, help="Where run directories are written")
parser.add_argument("--task", required=True, help="Task ID (e.g. corporate-ma/<slug>)")
parser.add_argument("--run-id", required=True, help="Run identifier (namespaced)")
parser.add_argument("--model", required=True, help="Anthropic model id")
parser.add_argument("--reasoning-effort", default="high", help="Claude Code --effort level")
parser.add_argument("--timeout", type=int, default=3600, help="Wall-clock budget in seconds")
parser.add_argument("--harness-dir", default=None, help="Staged claude_root harness tree")
parser.add_argument(
    "--doc-parser",
    choices=["sandbox", "host"],
    default=os.environ.get("LAB_DOC_PARSER", "sandbox"),
    help="Where scripts/read_doc.py parses binary documents",
)

if __name__ == "__main__":
    sys.exit(main(parser.parse_args()))

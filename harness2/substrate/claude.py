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

"""ClaudeSubstrate: Claude Code (`claude -p`) behind the Substrate interface.

Carries the c1..c8 surface (CLAUDE_SURFACE), the one install mode (claude_root: CLAUDE.md,
.claude/ and scripts/ copied to the workspace root, which Claude Code loads itself) and the
stream-json trajectory renderer. Benchmark adapters supply the launcher body.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Mapping

from .. import config
from ..core import runmark as RM
from ..core import tree as HT
from ..core.tree import SurfaceSpec
from .base import Install, Launcher, RunRequest

CLAUDE_SURFACE = SurfaceSpec(
    name="claude",
    always_on=("CLAUDE.md",),
    always_on_max=8_000,
    always_on_cap_reason="CLAUDE.md is injected whole into EVERY turn",
    skill_dir=".claude/skills",
    skill_name_rule="overrides_dir",
    trigger_hint=(
        'Fix it by adding a trigger line naming `{name}` to CLAUDE.md, e.g. "When '
        '<the situation this skill handles>, use the `{name}` skill."'
    ),
    autotrigger_file="CLAUDE.md",
    trigger_line="- When {desc}, use the `{name}` skill.\n",
    subagent_requires_mode=False,
    plugin_dir=None,
    hooks_file=".claude/settings.json",
    hook_events=frozenset(
        {
            "PreToolUse",
            "PostToolUse",
            "UserPromptSubmit",
            "SessionStart",
            "SubagentStop",
            "PreCompact",
            "Stop",
        }
    ),
    compile_skill_scripts=True,
    reject_empty_always_on=True,
    stubs=(
        (
            "scripts/README.md",
            "<!-- c7: deterministic helpers, run as `python3 scripts/<name>.py`. "
            "Add one by emitting scripts/<name>.py. -->\n",
        ),
        (
            "sub_agents/README.md",
            "<!-- c5: delegated Claude Code subagents, each run in its OWN context. Add one as "
            "sub_agents/<name>/AGENT.md with frontmatter `description:`; the runner installs it "
            "as .claude/agents/<name>.md. -->\n",
        ),
        (
            ".claude/README.md",
            "<!-- c8: Claude Code lifecycle hooks -- the only lever that acts INSIDE the tool "
            "loop, so the model cannot skip it. Add ONE file, .claude/settings.json, holding "
            'only a "hooks" object: {"hooks": {"PostToolUse": [{"matcher": "Bash", "hooks": '
            '[{"type": "command", "command": "..."}]}]}}. Every other settings key is dropped '
            "at install. -->\n",
        ),
        (
            ".claude/skills/README.md",
            "<!-- c6: reusable workflows. Add one as .claude/skills/<name>/SKILL.md with YAML "
            "frontmatter: `description:` is REQUIRED; `name:` is optional and must match the "
            "directory. Only name+description are advertised to the agent; the body is read "
            "on demand. -->\n",
        ),
    ),
)

# Credentials Claude Code reads for itself; everything else in SCRUB_ENV stays scrubbed.
AUTH_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")
AUTH_MODES = ("login", "vertex")

# Sign-in state Claude Code reads from the environment; every other CLAUDE*/ANTHROPIC_*
# variable is dropped, since a host session exports its own tokens and settings that way.
LOGIN_KEYS = (*AUTH_KEYS, "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR")
_FRONTMATTER = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n?", re.S)


def _described(source: str, *, name: str | None = None) -> str:
    """`source` with its frontmatter reduced to `name` and `description`.

    Claude Code frontmatter can also choose a model, tools, permissions and hooks; none of
    that is on the editable surface, so it must not ride in on a skill or subagent file.
    """
    source = source.replace("\r\n", "\n").lstrip("\ufeff")
    match = _FRONTMATTER.match(source.lstrip("\n"))
    kept: list[str] = []
    keeping = False
    for line in match.group(1).splitlines() if match else ():
        if line[:1] not in (" ", "\t", ""):
            key = line.split(":", 1)[0].strip()
            keeping = key == "description" or (key == "name" and name is None)
        if keeping:
            kept.append(line)
    if name is not None:
        kept.insert(0, f"name: {name}")
        if not any(line.startswith("description:") for line in kept):
            kept.append("description: delegated subagent")
    body = source.lstrip("\n")[match.end() :] if match else source
    return "---\n" + "\n".join(kept) + "\n---\n" + body if kept else body


def _hooks_only(source: str) -> str | None:
    """The settings file reduced to its hooks: no other key may reach the executor, since
    settings can also choose the model, credentials and permissions."""
    try:
        hooks = json.loads(source).get("hooks")
    except (ValueError, AttributeError):
        return None
    return json.dumps({"hooks": hooks}, indent=2) + "\n" if isinstance(hooks, dict) else None


_PROJECT_CONFIG = ("skills", "agents", "commands", "rules", "settings.json", "settings.local.json")


def inherited_config(workspace: Path) -> list[Path]:
    """Claude Code files above `workspace` that a session started there would load.

    CLAUDE.md is read from every ancestor directory, across Git boundaries; skills, agents
    and settings are read from ancestors inside the same repository. A rollout must see
    only the harness under test, so its workspace belongs where this list is empty.
    """
    home = Path.home().resolve()
    found = []
    for parent in Path(workspace).resolve().parents:
        names = ["CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"]
        if parent != home:  # the user's own ~/.claude is excluded by --setting-sources
            names += [f".claude/{n}" for n in _PROJECT_CONFIG]
        found += [parent / name for name in names if (parent / name).exists()]
    return found


def require_clean_workspace(workspace: Path) -> None:
    """Refuse a workspace that would inherit somebody else's Claude Code configuration."""
    found = inherited_config(workspace)
    if found:
        raise RuntimeError(
            f"Claude Code would load {', '.join(str(p) for p in found)} into a rollout in "
            f"{workspace}; remove them or place the workspace outside that directory tree"
        )


class ClaudeSubstrate:
    """Claude Code behind the one Substrate interface."""

    name = "cc"

    def __init__(self, launcher: Launcher | None = None):
        self._launcher = launcher

    def surface(self) -> SurfaceSpec:
        return CLAUDE_SURFACE

    def materialise(self, tree_dir: Path, spec, ctx: Mapping[str, str]) -> Install:
        """Stage the tree as the files Claude Code loads from a workspace root."""
        if spec.install_mode != "claude_root":
            raise ValueError(
                f"install_mode {spec.install_mode!r} is not the Claude Code mode; this "
                f"substrate has exactly one: 'claude_root'"
            )
        tree_dir = Path(tree_dir)
        if not HT.is_tree(CLAUDE_SURFACE, tree_dir):
            raise ValueError(f"{tree_dir} is not a Claude Code harness tree (no CLAUDE.md)")
        staged = Path(tempfile.mkdtemp(prefix="adapt-cc-root-"))
        shutil.copy2(tree_dir / "CLAUDE.md", staged / "CLAUDE.md")
        skills = tree_dir / CLAUDE_SURFACE.skill_dir
        for skill_md in sorted(skills.glob("*/SKILL.md")):
            dest = staged / CLAUDE_SURFACE.skill_dir / skill_md.parent.name
            shutil.copytree(skill_md.parent, dest, ignore=shutil.ignore_patterns("__pycache__"))
            (dest / "SKILL.md").write_text(
                _described(skill_md.read_text(encoding="utf-8", errors="replace")),
                encoding="utf-8",
            )
        if getattr(spec, "allow_subagents", False):
            for agent_md in sorted((tree_dir / "sub_agents").glob("*/AGENT.md")):
                dest = staged / ".claude" / "agents" / f"{agent_md.parent.name}.md"
                dest.parent.mkdir(parents=True, exist_ok=True)
                source = agent_md.read_text(encoding="utf-8", errors="replace")
                dest.write_text(_described(source, name=agent_md.parent.name), encoding="utf-8")
        for script in sorted((tree_dir / "scripts").glob("*.py")):
            (staged / "scripts").mkdir(exist_ok=True)
            shutil.copy2(script, staged / "scripts" / script.name)
        settings = tree_dir / CLAUDE_SURFACE.hooks_file
        if settings.is_file():
            hooks = _hooks_only(settings.read_text(encoding="utf-8", errors="replace"))
            if hooks is not None:
                (staged / ".claude").mkdir(exist_ok=True)
                (staged / CLAUDE_SURFACE.hooks_file).write_text(hooks, encoding="utf-8")
        return Install(
            staging_dir=staged,
            fingerprint=RM.fingerprint(tree_dir),
            extras={
                "install_mode": "claude_root",
                **{k: v for k, v in ctx.items() if not k.startswith("file:")},
            },
        )

    def exec_argv(self, prompt: str, model: str, *, effort: str = "") -> list[str]:
        """The `claude -p` argv, run with the workspace as the working directory.

        Only project settings are read and no MCP server is started, so the user's own
        skills, agents, hooks, plugins and connectors stay out of the rollout.
        """
        argv = [
            config.claude_bin(),
            "-p",
            prompt,
            "--model",
            model,
            "--output-format",
            "stream-json",
            "--verbose",
            "--dangerously-skip-permissions",
            "--setting-sources",
            "project",
            "--strict-mcp-config",
            "--no-session-persistence",
        ]
        return argv + ["--effort", effort] if effort else argv

    def exec_env(
        self, base_env: Mapping[str, str] | None = None, *, config_dir: Path | None = None
    ) -> dict[str, str]:
        """The `claude -p` environment for the configured sign-in.

        `login` keeps the machine's Claude Code sign-in (and an API key or gateway, when
        that is what the machine uses); `vertex` uses Application Default Credentials and a
        throwaway `config_dir`, so no state from the user's own Claude Code is read.
        """
        mode = config.CLAUDE_AUTH
        if mode not in AUTH_MODES:
            raise config.ConfigError(f"HARNESS2_CLAUDE_AUTH must be one of {AUTH_MODES}")
        keep = LOGIN_KEYS if mode == "login" else ()
        env = {
            name: value
            for name, value in config.scrub_env(base_env, keep=AUTH_KEYS).items()
            if name in keep or not name.startswith(("CLAUDE", "ANTHROPIC_"))
        }
        if mode == "vertex":
            env.update(
                {
                    "CLAUDE_CODE_USE_VERTEX": "1",
                    "ANTHROPIC_VERTEX_PROJECT_ID": config.VERTEX_PROJECT,
                    "CLOUD_ML_REGION": config.VERTEX_REGION,
                }
            )
            if config_dir is not None:
                env["CLAUDE_CONFIG_DIR"] = str(config_dir)
        # Rollouts must not learn from each other or change version under an experiment.
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
        env["DISABLE_AUTOUPDATER"] = "1"
        return env

    def execute(
        self, task_ref: str, install: Install, run_ids: list[str], timeout: int
    ) -> list[Path]:
        if self._launcher is None:
            raise RuntimeError(
                "ClaudeSubstrate was constructed without a launcher body; the benchmark "
                "adapter must supply one (it owns the workspace and read-back locations)"
            )
        return self._launcher(
            RunRequest(task_ref=task_ref, run_ids=tuple(run_ids), timeout=int(timeout)), install
        )

    def read_trajectory(
        self, stream_path: Path, *, obs_trunc: int, max_chars: int, args_trunc: int = 2000
    ) -> str:
        return render_events(
            Path(stream_path), obs_trunc=obs_trunc, max_chars=max_chars, args_trunc=args_trunc
        )

    def preflight(self) -> None:
        """Check the model setting, the sign-in mode and the CLI; never calls a model."""
        if not config.SOLVER_MODEL_CC:
            raise config.ConfigError(
                "HARNESS2_CLAUDE_MODEL is required for Claude Code rollouts; set it in .env or "
                "the shell (see .env.example)"
            )
        if config.CLAUDE_AUTH not in AUTH_MODES:
            raise config.ConfigError(f"HARNESS2_CLAUDE_AUTH must be one of {AUTH_MODES}")
        if config.CLAUDE_AUTH == "vertex" and not config.VERTEX_PROJECT:
            raise config.ConfigError("Set GOOGLE_CLOUD_PROJECT for HARNESS2_CLAUDE_AUTH=vertex")
        cli_version()


def cli_version() -> str:
    """`claude --version`, or RuntimeError naming the remedy; never calls a model."""
    binary = config.claude_bin()
    try:
        run = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=60,
            env=config.scrub_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(
            f"Claude Code is not runnable as {binary!r} ({exc}); install it or set "
            f"HARNESS2_CLAUDE_BIN"
        ) from exc
    if run.returncode != 0:
        raise RuntimeError(f"`{binary} --version` failed: {run.stderr.strip()[-300:]}")
    return run.stdout.strip()


def endpoint_identity() -> str:
    """What a Claude Code cell's results depend on besides the model: sign-in mode, CLI
    version and, where one is set, the gateway."""
    gateway = os.environ.get("ANTHROPIC_BASE_URL", "") if config.CLAUDE_AUTH == "login" else ""
    return " ".join(p for p in (f"claude:{config.CLAUDE_AUTH}", cli_version(), gateway) if p)


_TRUNC_FMT = "…(+{n} chars — render truncation)"


def _clip(s, n: int) -> str:
    s = "" if s is None else str(s).replace("\x00", "")
    if n <= 0 or len(s) <= n:
        return s
    return s[:n] + _TRUNC_FMT.format(n=len(s) - n)


def _text_of(content) -> str:
    """Text of a message or tool-result payload: a string, or a list of content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif isinstance(block, dict) and block.get("type") == "image":
                parts.append("(image)")
        return "\n".join(p for p in parts if p.strip())
    return ""


def parse_events(path: Path) -> list[dict]:
    """The stream-json events of one session, in order; junk lines and token deltas dropped."""
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [{"type": "_read_error", "message": str(exc)}]
    events = []
    for line in raw.replace("\x00", "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") not in (None, "stream_event"):
            events.append(event)
    return events


def _blocks(event: dict) -> list[dict]:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _action(block: dict, args_trunc: int) -> str:
    args = block.get("input")
    if isinstance(args, dict) and isinstance(args.get("command"), str):
        args = args["command"]
    elif not isinstance(args, str):
        args = json.dumps(args, ensure_ascii=False)
    return f"{block.get('name') or 'tool'}: {_clip(args, args_trunc)}"


def render_events(path: Path, *, obs_trunc: int, max_chars: int, args_trunc: int = 2000) -> str:
    """Render a `claude -p --output-format stream-json` stream into the shared grammar.

    Events of a delegated subagent carry the same tags with a `(subagent)` marker.
    """
    lines: list[str] = []
    for event in parse_events(Path(path)):
        kind = event.get("type")
        if kind == "_read_error":
            return f"(failed to read trajectory: {event.get('message')})"
        sub = " (subagent)" if event.get("parent_tool_use_id") else ""
        if kind == "assistant":
            for block in _blocks(event):
                btype = block.get("type")
                if btype == "text" and str(block.get("text") or "").strip():
                    lines.append(f"[ASSISTANT]{sub} {_clip(block['text'], obs_trunc)}")
                elif btype == "thinking" and str(block.get("thinking") or "").strip():
                    lines.append(f"[REASONING]{sub} {_clip(block['thinking'], obs_trunc)}")
                elif btype == "tool_use":
                    lines.append(f"[ACTION]{sub} {_action(block, args_trunc)}")
        elif kind == "user":
            for block in _blocks(event):
                if block.get("type") == "tool_result":
                    failed = " ERROR" if block.get("is_error") else ""
                    text = _clip(_text_of(block.get("content")), obs_trunc)
                    lines.append(f"[OBSERVATION{failed}]{sub} {text}")
                elif block.get("type") == "text" and str(block.get("text") or "").strip():
                    lines.append(f"[USER]{sub} {_clip(block['text'], obs_trunc)}")
        elif kind == "result":
            usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
            lines.append(
                "[HARNESS] session ended: {s} | turns={t} | tokens in={i} cached={c} "
                "out={o}".format(
                    s=event.get("subtype"),
                    t=event.get("num_turns"),
                    i=usage.get("input_tokens"),
                    c=usage.get("cache_read_input_tokens"),
                    o=usage.get("output_tokens"),
                )
            )
            if event.get("is_error") or event.get("subtype") not in (None, "success"):
                errors = event.get("errors")
                detail = event.get("result") or (
                    "; ".join(map(str, errors)) if isinstance(errors, list) else ""
                )
                lines.append(f"[ERROR] {_clip(detail or event.get('subtype'), 1000)}")
        elif kind == "system" and event.get("subtype") == "api_retry":
            lines.append(
                f"[HARNESS] model request retried (attempt {event.get('attempt')}): "
                f"{_clip(event.get('error') or event.get('error_status'), 300)}"
            )
        elif kind == "error":
            error = event.get("error")
            data = error.get("data") if isinstance(error, dict) else None
            message = data.get("message") if isinstance(data, dict) else None
            lines.append(f"[ERROR] {_clip(message or json.dumps(error)[:300], 1000)}")
    rendered = "\n".join(lines).strip()
    if not rendered:
        return "(no parseable events in trajectory)"
    if len(rendered) > max_chars:
        rendered = rendered[:max_chars] + "\n" + _TRUNC_FMT.format(n=len(rendered) - max_chars)
    return rendered


def summarise(path: Path) -> dict:
    """Counts and the closing message of one session, for a runner's metrics file."""
    out = {
        "n_events": 0,
        "turns": 0,
        "tool_calls": 0,
        "commands": [],
        "errors": 0,
        "final_text": "",
        "finished": False,
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
    }
    for event in parse_events(Path(path)):
        kind = event.get("type")
        if kind == "_read_error":
            break
        if kind == "assistant" and not event.get("parent_tool_use_id"):
            out["n_events"] += 1
            for block in _blocks(event):
                if block.get("type") == "tool_use":
                    out["tool_calls"] += 1
                    args = block.get("input")
                    if isinstance(args, dict) and isinstance(args.get("command"), str):
                        out["commands"].append(args["command"])
                elif block.get("type") == "text" and str(block.get("text") or "").strip():
                    out["final_text"] = block["text"]
        elif kind == "user":
            out["n_events"] += 1
            out["errors"] += sum(
                1 for b in _blocks(event) if b.get("type") == "tool_result" and b.get("is_error")
            )
        elif kind == "result":
            out["n_events"] += 1
            usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
            out["turns"] = int(event.get("num_turns") or 0)
            out["finished"] = event.get("subtype") == "success" and not event.get("is_error")
            out["input_tokens"] = int(usage.get("input_tokens") or 0) + int(
                usage.get("cache_creation_input_tokens") or 0
            )
            out["cached_input_tokens"] = int(usage.get("cache_read_input_tokens") or 0)
            out["output_tokens"] = int(usage.get("output_tokens") or 0)
            out["cost_usd"] = float(event.get("total_cost_usd") or 0.0)
            if isinstance(event.get("result"), str) and event["result"].strip():
                out["final_text"] = event["result"]
    return out


__all__ = [
    "AUTH_KEYS",
    "AUTH_MODES",
    "CLAUDE_SURFACE",
    "ClaudeSubstrate",
    "cli_version",
    "endpoint_identity",
    "inherited_config",
    "parse_events",
    "render_events",
    "require_clean_workspace",
    "summarise",
]

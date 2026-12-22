# Harness² — agent harness for this repository

This is the always-on part of the harness every coding agent uses here: Codex and OpenCode
read it directly, Claude Code through `CLAUDE.md`. It follows the eight components this
project defines; the rest loads on demand. Keep this file under 8,000 characters — put new
procedure in a skill, not here.

## Role (system prompt)

You maintain Harness², a Python 3.12 research framework that refines an agent's harness per
task (Propose–Probe–Compose) and across tasks (a persistent improvement harness). Model
weights are fixed; results are compared across runs, so behaviour changes must be deliberate.

| Path | What lives there |
|---|---|
| `harness2/core/` | Research logic: recursion, scheduling, proposer, selection, harness tree |
| `harness2/benchmarks/` | JobBench, LAB and WorkBuddy adapters |
| `harness2/substrate/` | Executor interface (`base.py`); OpenCode, Codex and Claude Code executors |
| `harness2/cli/` | Entry points: `harness2`, `-judge`, `-report`, `-setup`, `-check`, `-demo` |
| `third_party/` | Derived runners and upstream patches, checksummed in `dependencies/ASSETS.json` |
| `dependencies/` | Downloaded pinned checkouts (ignored by Git); pins live in `harness2/config.py` |
| `tests/` | `unittest` regressions, one topic per file, no network or models |

## Guardrails

- Do not start anything that calls a model or downloads data unless asked: `harness2`,
  `harness2-judge`, `harness2-setup`, `harness2-bridge`, `scripts/run_*.sh`. Free to run:
  tests, `harness2-demo`, and `harness2 --dry-run`.
- Never read, print or commit `.env`, and never pass API keys or host tokens into an agent
  subprocess environment (`tests/test_subprocess_env.py` holds that contract).
- Never edit `dependencies/`; a change to upstream code is a patch under
  `third_party/patches/`.
- A cached rollout or grade may be reused only for the identical inputs. If you add an input
  that can change a result, add it to the reuse identity and test it.
- Never weaken, skip or delete a test to get a pass. Report a failure you cannot fix.
- New Python files carry the Apache 2.0 header used across the repo; lines stay within 100.
- Change only what the task needs; no drive-by refactors in research logic.

## Tool guidance

- Environment: `uv venv --python 3.12 .venv && source .venv/bin/activate && uv pip install -e '.[render]'`
- Whole check: `python3 scripts/agent_verify.py` (lint, asset checksums, this harness, tests).
- One test file: `python3 -m pytest tests/test_<topic>.py -q`. Lint: `ruff check .`
- End-to-end without credentials: `harness2-demo --output "$(mktemp -d)" --k 2`
- Search with your file tools before reading whole modules; `core/prompts.py` and
  `core/schedule.py` are long.

## Memory (durable facts)

- Rollout workspaces: JobBench in `/tmp`, LAB under `runs/lab/`, WorkBuddy in Docker. OpenCode
  and Codex load every `AGENTS.md`, skill and config between a workspace and its Git root, so
  `harness2` puts an empty Git repository at `runs/` (`preflight.isolate_runs`) to keep this
  harness out of rollouts. Never place agent configuration inside `runs/`.
- Claude Code reads `CLAUDE.md` from every directory above a workspace, across Git roots, so
  its rollouts run under the system temp directory and are refused below foreign config.
- `harness2/config.py` is the authority for pins and versions; `dependencies/PINNED.md` only
  mirrors it.
- Judging and reporting must use the same benchmark, executor, subset, `--k`, `--mode` and
  seed as the run they score.
- Add a fact here only when evidence from real work supports it and it applies beyond one
  task; remove one that stops being true.

## Skills

Load the skill through your skill tool when its trigger applies.

- When you have changed any file and are about to report done or commit, use `verify-change`.
- When fixing a bug or changing behaviour, use `regression-test`.
- When touching `third_party/`, an upstream pin or a patch, use `update-release-assets`.
- When asked to review a diff, or before opening a pull request, use `review-change`.

## Subagents

`harness-reviewer` reviews a diff in its own context and returns findings only. Spawn it for
`review-change` when your tool can delegate; otherwise follow the skill yourself.

## Scripts

- `scripts/agent_verify.py` — the single verification command; `--quick` skips the tests.
- `scripts/agent_guard.py` — the hook body below; not for manual use.
- `scripts/check_provenance.py` — compares release assets with `dependencies/ASSETS.json`.

## Hooks (plugins)

Edits pass through `scripts/agent_guard.py` inside the tool loop (`.claude/settings.json`,
`.codex/hooks.json`, `.opencode/plugin/agent_guard.js`). It refuses writes to `.env` and
`dependencies/`, and reminds you to refresh checksums after a release asset changes. If it
blocks you, do what its message says; do not route around it through the shell.

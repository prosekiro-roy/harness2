# How to contribute

We'd love to accept your patches and contributions to this project.

## Before you begin

### Sign our Contributor License Agreement

Contributions to this project must be accompanied by a
[Contributor License Agreement](https://cla.developers.google.com/about) (CLA).
You (or your employer) retain the copyright to your contribution; this simply
gives us permission to use and redistribute your contributions as part of the
project.

If you or your current employer have already signed the Google CLA (even if it
was for a different project), you probably don't need to do it again.

Visit <https://cla.developers.google.com/> to see your current agreements or to
sign a new one.

### Review our community guidelines

This project follows
[Google's Open Source Community Guidelines](https://opensource.google/conduct/).

## Contribution process

### Code reviews

All submissions, including submissions by project members, require review. We
use GitHub pull requests for this purpose. Consult
[GitHub Help](https://help.github.com/articles/about-pull-requests/) for more
information on using pull requests.

## Working with coding agents

Claude Code, Codex and OpenCode share one harness in this repository, laid out as the
eight components Harness² itself defines:

| Component | Where |
|---|---|
| System prompt, guardrails, memory, tool guidance | [`AGENTS.md`](AGENTS.md), imported by `CLAUDE.md` |
| Skills | `.agents/skills/` (`.claude/skills` links to it) |
| Subagents | `harness-reviewer` in `.claude/agents/`, `.opencode/agent/`, `.codex/agents/` |
| Scripts | `scripts/agent_verify.py`, `scripts/agent_guard.py` |
| Hooks and plugins | `.claude/settings.json`, `.codex/hooks.json`, `.opencode/plugin/` |

Edit the shared source rather than one tool's copy, and run
`python3 scripts/agent_verify.py`; it fails when the tools drift apart. Codex asks you to
trust the project and its hooks the first time.

Benchmark rollouts must not see this harness. `harness2` therefore creates an empty Git
repository at the runs directory when it lies inside a checkout that carries agent
configuration, which stops OpenCode and Codex from loading it into a rollout workspace.

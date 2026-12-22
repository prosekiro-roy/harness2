---
name: verify-change
description: Verify a change to this repository before reporting it done or committing — lint, release-asset checksums, agent-harness consistency and the test suite.
---

# Verify a change

Run this after your last edit and before you say the work is finished.

1. Run `python3 scripts/agent_verify.py` from the repository root. It runs, in order:
   `ruff check .`, `scripts/check_provenance.py`, the agent-harness consistency check, and
   the test suite. While iterating, `--quick` skips the tests.
2. If you touched `harness2/core/`, `harness2/demo.py` or `harness2/cli/demo.py`, also run
   the end-to-end demo, which needs no credentials:
   `harness2-demo --output "$(mktemp -d)" --k 2`
3. Read the output. A step that fails is a finding, not noise:
   - lint: fix the code (`ruff check --fix .` handles import order);
   - checksums: you changed a release asset — use the `update-release-assets` skill;
   - agent harness: the message names the file and the rule;
   - tests: fix the code, not the test, unless the task was to change that behaviour.
4. Report what you ran and what it printed. If something still fails, say so with the
   failing line; do not describe unverified work as done.

Do not run `harness2`, `harness2-judge` or `harness2-setup` as verification: they call
models or download data, and are run only when the user asks.

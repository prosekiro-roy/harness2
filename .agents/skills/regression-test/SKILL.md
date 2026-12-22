---
name: regression-test
description: Add a focused regression test when fixing a bug or changing behaviour in harness2, following the conventions of tests/.
---

# Add a regression test

Every fix in this repository lands with a test that fails without it.

1. Reproduce first. Write the test before the fix and watch it fail for the reason in the
   bug report; a test that passes before the fix proves nothing.
2. Put it in `tests/test_<topic>.py`: extend the file that already covers the topic, or add
   one file per new topic. Tests are `unittest.TestCase` classes (pytest only runs them).
3. Start a new file with the Apache 2.0 header copied from a neighbouring test, then a
   one-line module docstring stating the contract being protected.
4. Keep it hermetic: no network, no model calls, no real agent CLI. Use
   `tempfile.TemporaryDirectory` for files and `unittest.mock.patch` for subprocesses and
   settings in `harness2.config`. `harness2/demo.py` has a deterministic adapter and
   proposer for exercising the scheduler end to end.
5. Assert the contract, not the implementation: the observable result a user or a later
   stage depends on (a file kept, a grade left unscored, an identity that differs).
6. For a derived runner under `third_party/`, test the shipped file itself, as
   `tests/test_jobbench_worker_failure.py` does.
7. Run the file alone (`python3 -m pytest tests/test_<topic>.py -q`), apply the fix, run it
   again, then finish with the `verify-change` skill.

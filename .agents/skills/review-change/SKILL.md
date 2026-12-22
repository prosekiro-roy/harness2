---
name: review-change
description: Review a diff in this repository for correctness and for the experiment contracts harness2 depends on, and return findings ranked by severity.
---

# Review a change

Review the diff you were pointed at; by default `git diff main...HEAD` plus uncommitted
changes. Read the changed code and enough of its callers to judge it. Do not edit files.

Check, in this order:

1. **Correctness.** Does the change do what it claims on the failing input, and on the
   empty, missing, partial and repeated cases around it?
2. **Result integrity.** Could a stale rollout, grade or summary now be reused for different
   inputs, a failed or incomplete run be counted as scored, or a retry lose evidence? These
   are the bugs this project fixes most often.
3. **Isolation.** Does anything new reach an agent subprocess — environment variables,
   credentials, files outside its workspace, configuration from this checkout?
4. **Cost.** Does a default path now call a model, download data, or repeat paid work that
   was previously cached?
5. **Release assets.** If `third_party/`, a pin or a patch changed, were
   `dependencies/ASSETS.json`, `PROVENANCE.md` and `dependencies/PINNED.md` kept in step?
6. **Tests.** Is there a regression test that fails without the change? Was any test
   weakened or removed?
7. **Scope.** Unrelated edits, behaviour changes not mentioned in the description.

Report findings most severe first. For each: file and line, what is wrong, the concrete
input or state that triggers it, and the consequence. Separate what you confirmed by reading
or running from what you only suspect. If you found nothing, say what you checked.

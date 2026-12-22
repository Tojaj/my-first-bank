---
name: tdd-slice
description: Implement one small slice of an issue test-first (red, green, refactor) and keep the red evidence for the PR.
---

# TDD slice

Use this for every implementation change. Rules and commit types are in `CONTRIBUTING.md`; this is the order of work.

1. Read the issue. Note its acceptance criteria and spec rule IDs. For a rule, run `make rule ID=OPR-011` (use the real ID); never read the whole spec.
2. Write the smallest failing test for one acceptance criterion in `app/tests/`, mirroring the source path. Name it with the rule ID, for example `test_tim_010_...`.
3. Run only that test: `make test ARGS="tests/unit/test_clock.py::test_name -x -q"`. Confirm it fails for the expected reason, not a typo or import error.
4. Save the failing output for the PR as red-test evidence. Commit it alone as `test(scope): ...`.
5. Write the least code that makes the test pass. Do not change the test to fit the code.
6. Run `make check` and the focused test until green. Commit as `feat(scope): ...` or `fix(scope): ...`.
7. Refactor with the tests still green. Run `make check` after every edit. Commit separately if the refactor is large.
8. Repeat from step 2 for the next criterion. Stop when every acceptance criterion is covered.
9. Never weaken, skip or delete a test to get green. If a rule is unclear, comment `SPEC-QUESTION: ...` on the issue, label it `spec-question`, and stop.
10. Finish with the `open-pr` skill.

---
name: open-pr
description: Check a finished slice with make ci and open a pull request that closes its issue, with red evidence and the Assisted-by trailer.
---

# Open a pull request

Rules for commits and PRs are in `CONTRIBUTING.md`; this is the order of work.

1. Make sure the branch holds only the work for one issue, then combine it into one commit as shown in `CONTRIBUTING.md`. Its subject is the PR title and its body says why.
2. Run `make ci` and fix every failure. Do not skip a check or add `# noqa` or `# type: ignore` without a reason.
3. Copy `.github/pull_request_template.md` into the PR body. Fill in the motivation, the red-test evidence (the output of the tests failing before the change), the spec rules covered, and the risk section.
4. Start the PR body with `Closes #n`, where `n` is the issue number. One issue per PR.
5. End the PR body with the trailer `Assisted-by: AGENT_NAME: MODEL_NAME MODEL_VERSION`, using the real tool and model version. Put the same trailer at the end of the commit body.
6. Use a PR title in Conventional Commits form, for example `feat(domain): add interest accrual`. It equals the commit subject.
7. Push the branch first with `git push -u origin <branch>`, retrying network errors with backoff. Then open the PR as a draft; the branch must exist on the remote before the PR can be created.
8. Once CI is green, mark the PR ready for review. Never merge the PR and never push to `main`; the owner merges.
9. Push review fixes as new commits so the reviewer can see them. Once the review passes, combine them into the one commit again (`git push --force-with-lease`), updating its message if the change differs, before the owner merges.
10. If CI fails for a reason you cannot fix, leave the PR as a draft and comment on it with what failed.

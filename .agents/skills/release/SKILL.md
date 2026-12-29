---
name: release
description: Prepare the small pull request that releases a new version, when the owner asks for a release.
---

# Release a new version

How releases work and what the numbers mean: "Releases" in `CONTRIBUTING.md`. Only the owner
asks for a release, and only the owner merges it.

1. Find the last release with `gh api repos/Tojaj/my-first-bank/releases/latest` (none yet is
   fine) and read what `main` got since: `git fetch origin main --tags`, then
   `git log --oneline vX.Y.Z..origin/main`.
2. Choose the number from those changes. Say which one you chose and why.
3. On a branch from `origin/main`, change `version` in `app/pyproject.toml`.
4. Run `uv lock` in `app/`; the lock file holds the version too.
5. If operators have to know something special, add it for this version to `NOTES` in
   `tools/release.py`: the text of a release cannot be edited from a session afterwards. Check that
   nothing else changed, then run `make check`.
6. See whether the database changes:
   `git diff --name-only --diff-filter=A vX.Y.Z origin/main -- app/persistence/migrations/`.
7. Open a PR titled `chore(repo): release X.Y.Z` with nothing else in it. Its text lists what
   changed since the last release, says whether the database changes, and ends with the
   `Assisted-by:` trailer. It closes no issue.
8. After the merge, check that the job `release` of the workflow "Image" made the release. If it
   failed, read its message; "Re-run failed jobs" finishes a run that broke off.

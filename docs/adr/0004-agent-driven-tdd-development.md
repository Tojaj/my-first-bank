---
status: accepted
date: 2026-12-21
---

# Development is agent-driven, test-first and issue-based

Implementation is done by cheaper agents working on small GitHub issues written
by a coordinator agent (Opus 5.5), with the human owner as sole merger. Every
change is test-first (red commit, then green), and specification rules are
cited by ID in issues and tests. We accepted the overhead of writing detailed
issues because the specification is too large (~500 KB) for a small model to
hold, and because explicit work orders make agent output reviewable.

## Considered Options

- Single long agent session per feature — rejected: context loss, unreviewable PRs.
- Separate code repository — rejected: spec/code drift, cross-repo context.

## Consequences

See `docs/development-strategy.md` for roles, layout, TDD gates and roadmap.

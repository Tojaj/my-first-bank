---
status: accepted
date: 2026-12-21
---

# The repository is agent-agnostic; quality gates are tool-enforced

Agent guidance lives in `AGENTS.md` and `.agents/skills/` (vendor files only
bridge to them), repeated activities have templates, scripts or skills, and all
quality gates run through one `make` interface that git hooks and CI share. We
rely on git hooks and CI for enforcement, never on a specific agent's hooks or
features, so any TUI agent and model, including weaker ones, gets the same
feedback and guardrails. We accepted the cost of maintaining scripts and
playbooks because it saves tokens and review time on every agent session.

## Considered Options

- Vendor-specific files as the source of truth (`CLAUDE.md`, `.claude/`) —
  rejected: excludes contributors using other tools.
- `just` instead of `make` — rejected: needs an install, `make` is already
  everywhere and agents know it.
- Prose-only guidance — rejected: costs tokens every session and is not enforced.

## Consequences

Details in `docs/engineering-environment.md`. CI is the authority; hooks are
early feedback. Skills must stay readable as plain Markdown.

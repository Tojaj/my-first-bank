# Contributing

The normative web specification is in `web-spec/`; the original Android version is archived in
[`Tojaj/my-first-bank-specs`](https://github.com/Tojaj/my-first-bank-specs). This file is
the human version of the working rules; for agents the more concise `AGENTS.md` in the root
and in `web-spec/` applies.

## Setup after cloning

Requires [uv](https://docs.astral.sh/uv/) and Python 3.13.

```bash
make setup    # locked dependencies, git hooks, then a doctor check
make check    # inner loop: format, lint, types, import contracts, unit tests
make ci       # everything CI runs; before opening a PR
```

`make help` lists all targets. `make mutation` mutation-tests `domain/`; CI runs it nightly.

## Bring your own agent

Any agent or model can contribute; the same git hooks and CI apply to all of them.

1. Point your tool at `AGENTS.md` (`CLAUDE.md` only redirects to it).
2. Run `make setup`.
3. Pick an issue labelled `ready`.
4. Work test-first and run `make check` after every edit.
5. Finish with `make ci`, then open a PR that closes the issue and carries the `Assisted-by:` trailer.

## Commits

We use Conventional Commits:

- `type(scope): description in the imperative mood`, message text in English.
- Types: `feat fix docs test refactor perf build ci chore revert`.
- Scopes: `domain persistence web auth time io deploy ci spec repo`.
- The squash-merge commit is the PR title, so the PR title follows the same format.
- Show TDD in history: a `test(scope): ...` red commit first, then `feat` or `fix`.
- Body concise: motivation and reasons, not a description of what the diff contains; title line
  separated from the body by a blank line, body wrapped at 75 columns.

Example:

```
docs(spec): clarify the rule for archiving envelopes

The adjustment is required by a conflict between OPR-024 and the example scenario
in the product specification.

Assisted-by: OpenCode: Muse Ember 1.1
```

### Attribution

A commit or PR description created with AI assistance contains at the end of the body the trailer
`Assisted-by: AGENT_NAME: MODEL_NAME MODEL_VERSION` with the actual tool
and model version. A purely human commit or PR does not receive the trailer.

## Pre-commit hooks

Hooks run on commit and enforce:

- whitespace, line endings and file endings (large specification files
  have an exception, so that no blanket churn arises),
- checking of JSON/YAML/TOML (fixtures in `schema/fixtures/` have an exception —
  some of them are intentionally invalid and only validated by the validator),
- `ruff` checking and formatting of Python,
- `gitleaks` against hardcoded secrets,
- file size limit of 2048 KB,
- validation of the specification by its validator,
- Conventional Commits format in the commit-msg phase.

Leave bypassing via `--no-verify` for emergencies.

## Validating the specifications

```bash
make spec
```

## Pull requests

The PR description states the motivation for the change and the implications for reviewers. If the PR was created with AI
assistance, it includes the same `Assisted-by:` trailer as a commit message.

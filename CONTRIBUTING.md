# Contributing

The normative web specification is in `web-spec/`; the original Android version is archived in
[`Tojaj/my-first-bank-specs`](https://github.com/Tojaj/my-first-bank-specs). This file is
the human version of the working rules; for agents the more concise `AGENTS.md` in the root
and in `web-spec/` applies.

## Setup after cloning

```bash
pip install pre-commit
pre-commit install && pre-commit install --hook-type commit-msg
pip install -r web-spec/tools/requirements.txt
```

## Commits

We use Conventional Commits:

- `type(scope): description in the imperative mood` — types e.g. `feat`, `fix`, `docs`, `chore`;
  scope is optional (e.g. `repo`, `agents`, `spec`). Message text in English.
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
python3 web-spec/tools/validate.py --schema web-spec/schema/mfb-backup.schema.json --dir web-spec/schema/fixtures
```

## Pull requests

The PR description states the motivation for the change and the implications for reviewers. If the PR was created with AI
assistance, it includes the same `Assisted-by:` trailer as a commit message.

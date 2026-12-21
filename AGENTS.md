# AGENTS.md

`web-spec/` is the **normative** specification (web, Python/Django on Raspberry Pi 5). The original Android
specification is archived in `Tojaj/my-first-bank-specs`; load it only when comparing versions.

In case of conflict, the web specification decides for the domain and this file for the workflow. The current status is kept in
`web-spec/revision-status.md` (not normative); domain rules must never be copied into this file or into the revision status.

Required reading before working in `web-spec/`: first `web-spec/AGENTS.md`, then `web-spec/revision-status.md` §1.

## Commands

```bash
pre-commit install && pre-commit install --hook-type commit-msg   # once after cloning
python3 web-spec/tools/validate.py --schema web-spec/schema/mfb-backup.schema.json --dir web-spec/schema/fixtures
```

Validator dependencies: `pip install -r web-spec/tools/requirements.txt`.

## Commits

Conventional Commits:

- `type(scope): description in the imperative mood` — types e.g. `feat`, `fix`, `docs`, `chore`; commit message text in English.
- Body concise: motivation and reasons, not a description of the diff; wrap at 75 columns, title line separated by a blank line.

Secrets, env files and build artifacts are handled by `.gitignore` and pre-commit hooks — they do not belong in the repository
and must not be added as manual exceptions until agreed.

## Attribution

An agent that creates a commit or PR description with AI assistance appends at the end of the message body (separated by a blank
line) the trailer `Assisted-by: AGENT_NAME: MODEL_NAME MODEL_VERSION` with the actual tool name and version of the
model. A human who commits alone without AI does not add the trailer.

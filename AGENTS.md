# AGENTS.md

## What this is

My First Bank teaches kids saving and compound interest. Django + SQLite in one container on a
Raspberry Pi 5. Architecture: a plain-Python domain core (`app/domain/`) under a thin web layer.
`web-spec/` is the **normative** domain specification; this file decides the workflow.
If `AGENTS.local.md` exists (git-ignored), load it too.

## Commands

Run from the repository root. Use the narrowest command first and widen at the end.

```bash
make setup                                    # once: locked deps, git hooks, doctor
make check                                    # inner loop, run after every edit
make fix                                      # apply ruff format and safe lint fixes
make test ARGS="tests/unit/test_clock.py -x -q"   # one file; paths are relative to app/
make test ARGS="-k tim_010"                   # tests of one rule ID (names carry it as tim_010)
make test ARGS="--lf"                         # re-run last failures
make messages                                 # after changing a text: update the Czech catalog
make rule ID=OPR-011                          # print one spec rule
make spec                                     # validate schema, list rules without tests
make ci                                       # everything CI runs; before opening a PR
```

Targets are listed by `make help`; `tools/spec_rule.py --list` lists all rule IDs.

## Non-negotiables

- Do not edit `web-spec/` or `docs/adr/` unless the issue says so (CODEOWNERS enforces review).
- Never weaken, skip or delete a test to get green. Write the failing test first (TDD).
- No new dependency without owner approval in the issue; no secrets anywhere.
- No bare `# noqa` or `# type: ignore`; give a reason.
- Do not guess a domain rule. Comment `SPEC-QUESTION: ...` on the issue, label it
  `spec-question`, and stop.
- For other choices, decide and list assumptions and trade-offs in the PR; ask first only
  about security, stored data or public interfaces.
- If the issue contradicts the spec or the code, or its design looks wrong, say so on the issue
  before you build it.
- Never read the whole spec (~310 KB). Use `make rule ID=...`.
- One issue per PR, `Closes #n`, fill `.github/pull_request_template.md`.
- One commit per PR when it goes to the owner; see `CONTRIBUTING.md`.
- A red CI run on `main` is fixed before other work.
- Never merge or push to `main`; the owner merges.

## Non-obvious things

- Domain code reads time only via `domain.clock.Clock`; a test scans `app/domain/` for `time`/`datetime` calls.
- `import-linter` fails the build if `domain` imports Django, `persistence` or `web`.
- Money and time are integers (halers, UTC milliseconds), never floats.
- Every text a user sees is an English gettext string, which people read as it is, with a Czech
  translation (`add-ui-string` skill); `make check` fails on a missing one. Needs GNU `gettext`.
- Test names carry the rule ID: `test_tim_010_...`; `make spec` reports rules with no test.
- `make test` enforces 85% coverage, and 95% of `domain/` when run without `ARGS`; `make container-smoke` needs Podman (preferred) or Docker.
- Secrets come from `MFB_*` environment variables, never from the repo or image.

## Attribution

When AI assisted, end every commit message body and PR description (after a blank line) with
`Assisted-by: AGENT_NAME: MODEL_NAME MODEL_VERSION`, using the actual tool and model version.
A human committing alone adds nothing. Trailers a tool adds by default may stay but must not
replace or conflict with `Assisted-by`.

## Pointers

- Workflow, commit types and scopes, PR rules: `CONTRIBUTING.md`.
- Mental model and invariants: `ARCHITECTURE.md`; threats: `THREAT_MODEL.md`.
- Rules for `app/`: `app/AGENTS.md`; for the spec: `web-spec/AGENTS.md`.
- Playbooks: `.agents/skills/` (`tdd-slice` for each change, `add-ui-string` for user-visible text,
  `open-pr` before a PR, `release` when the owner asks for a release).
- Running a server (install, update, restore): `docs/runbook.md`.
- Strategy and quality gates: `docs/development-strategy.md`, `docs/engineering-environment.md`.
- Questions: `SPEC-QUESTION` on the issue, or `@claude` on a PR.

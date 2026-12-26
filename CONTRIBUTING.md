# Contributing

The normative web specification is in `web-spec/`; the original Android version is archived in
[`Tojaj/my-first-bank-specs`](https://github.com/Tojaj/my-first-bank-specs). This file is
the human version of the working rules; for agents the more concise `AGENTS.md` in the root
and in `web-spec/` applies.

## Setup after cloning

Requires [uv](https://docs.astral.sh/uv/), Python 3.13 and GNU `gettext`
(`sudo apt install gettext`).

```bash
make setup    # locked dependencies, git hooks, then a doctor check
make check    # inner loop: format, lint, types, import contracts, unit tests
make ci       # everything CI runs; before opening a PR
```

`make help` lists all targets. `make mutation` mutation-tests `domain/`; CI runs it nightly.

## Checks in a browser

`make browser-test` opens every page in Chromium on a narrow phone, in Czech, and checks what
only a browser can tell: that nothing is wider than the screen, also with large text, that
buttons are large enough, named and readable, and that the content security policy blocks
nothing. `make test` leaves these tests out. Install the browser once:

```bash
cd app && uv run --group browser playwright install --with-deps --only-shell chromium
```

To use a Chromium that is already installed, set `MFB_CHROMIUM` to its path. A new page is
covered by its address; add to `tests/browser/tour.py` what an address alone does not show,
such as a summary or a banner.

## Changing the tables

Every migration is tested on databases that older versions left behind, in
`app/tests/fixtures/databases/`. They are never edited. After a release that changed the tables,
and before the next migration is written, store databases of that version too:

```bash
cd app && uv run python -m tests.store_databases
```

## Czech texts

The code holds English source strings; `app/locale/cs/LC_MESSAGES/django.po` holds the Czech
ones. After changing a text, run `make messages`, translate the new entries (terms from
`GLOSSARY.md`) and remove any `fuzzy` mark. `make check` and CI fail while the catalog is
out of date or has an empty or fuzzy entry. Compiled `.mo` files are not committed. If two
branches collide in the catalog, keep both sides and run `make messages`.

## Bring your own agent

Any agent or model can contribute; the same git hooks and CI apply to all of them.

1. Point your tool at `AGENTS.md` (`CLAUDE.md` only redirects to it).
2. Run `make setup`.
3. Pick an issue labelled `ready`.
4. Work test-first and run `make check` after every edit.
5. Finish with `make ci`, then open a PR that closes the issue and carries the `Assisted-by:` trailer, as a single commit.

## Commits

We use Conventional Commits:

- `type(scope): description in the imperative mood`, message text in English.
- Types: `feat fix docs test refactor perf build ci chore revert`.
- Scopes: `domain persistence web auth time io deploy ci spec repo`.
- A PR holds one commit when it is handed to the owner, and its title line equals the PR title.
  The squash merge takes that title and body, so they are what `main` keeps.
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

Commit in as many steps as you like while working. Before handing the PR to the owner, combine
them into one commit with one clean message and one set of trailers, then update your own PR
branch with `git push --force-with-lease`. Review fixes may be separate commits while the review
is open; combine them the same way once it passes. Never force-push a branch you do not own.

```bash
git fetch origin main
git reset --soft "$(git merge-base HEAD origin/main)"
git commit                      # one message for the whole change
git push --force-with-lease
```

A branch does not have to be up to date with `main`. Rebase it (do not merge `main` into it) only
to resolve a conflict or when it needs something from `main`. CI also runs on `main`, which
catches two PRs that break each other; fixing a red `main` comes before other work.

Work test-first and show the failing test output in the PR description; it needs no commit of
its own.

The PR description states the motivation for the change and the implications for reviewers. If the PR was created with AI
assistance, it includes the same `Assisted-by:` trailer as a commit message.

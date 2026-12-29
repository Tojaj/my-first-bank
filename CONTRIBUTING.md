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

## Changes of documentation only

When every file changed by a PR is `*.md` and none is under `web-spec/`, CI skips the slow jobs
(types, browser, containers, specification) and runs only the tests that read documentation,
`make docs-test`. Mark a new test of this kind with `@pytest.mark.docs`; the suite fails if the
mark is missing. A push to `main` always runs everything.

## Checks in a browser

`make browser-test` opens every page in Chromium on a narrow phone, in Czech and in English, and
checks what only a browser can tell: that nothing is wider than the screen, also with large text,
that buttons are large enough, named and readable, that no Czech is left on an English page, and
that the content security policy blocks nothing. `make test` leaves these tests out. Install the
browser once:

```bash
cd app && uv run --group browser playwright install --with-deps --only-shell chromium
```

To use a Chromium that is already installed, set `MFB_CHROMIUM` to its path. A new page is
covered by its address; add to `tests/browser/tour.py` what an address alone does not show,
such as a summary or a banner.

## Pictures of the guides

`make guide-pictures` makes the pictures `docs/images/*.webp` for the parents' guides again, in both
languages. It needs the same Chromium and `MFB_CHROMIUM`. Run it after a change of the design or
of a page that is in a picture, look at the results and commit them. The sample family and the list
of pictures are in `app/tests/browser/guide_pictures.py`. `make browser-test` only checks that every
picture can still be made; it does not compare them with the committed ones.

## The video

`make demo-video` records the video `docs/video/demo-*.mp4` for the website again, in both languages,
and the animation `demo-en.webp` for `README.md`, because GitHub does not play a video file from the
repository there. It takes about five minutes and also needs `ffmpeg` with `libx264` and `libwebp`,
FluidSynth and the sounds FluidR3 GM (the packages `fluidsynth` and `fluid-soundfont-gm`). Run it after a larger change of the design, watch the result and commit it. The
texts and scenes are in `app/tests/browser/demo_video.py`, and the music in `demo_music.py` beside it
follows the scenes: after a change of their lengths, change its bars too. No file may be over 2 MB.

## The website

<https://tojaj.github.io/my-first-bank/> is built by [Zensical](https://zensical.org/) from the
guides and the runbook in `docs/`, two sections of `README.md`, and the home pages in `site/`. The
section "How it is built" of the English site shows `ARCHITECTURE.md`, `THREAT_MODEL.md`, the
decision records and the two documents about development; a new decision record appears by itself.
`make site` builds it into `build/site/` and fails on a broken link. It downloads the Mermaid that
draws the diagrams from the npm registry, checked against the hash in `tools/build_site.py`;
Dependabot does not update it. To look at the site:

```bash
python3 -m http.server --directory build/site 8080    # then open http://localhost:8080/en/
```

A link to a file that is not on the site leads to GitHub by itself. A new page needs an entry in
`PAGES` in `tools/build_site.py` and in `nav` in `site/en/zensical.toml` or `site/cs/zensical.toml`.
`.github/workflows/docs.yaml` builds the site for a PR that touches its sources and keeps the result
for 7 days as the artifact `github-pages`; after the merge it publishes the site.

## Changing the tables

Every migration is tested on databases that older versions left behind, in
`app/tests/fixtures/databases/`. They are never edited. After a release that changed the tables,
and before the next migration is written, store databases of that version too:

```bash
cd app && uv run python -m tests.store_databases
```

## Texts of the app

The app speaks English and Czech. The code holds the English strings, which people read as they
are, so write them in good, plain English. `app/locale/cs/LC_MESSAGES/django.po` holds the Czech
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

## Releases

The version is in `app/pyproject.toml`. To release, the owner merges a small PR that only changes
it (and `app/uv.lock`), prepared with the `release` skill. If operators have to know something
special, the PR also adds a note for the top of the release text to `NOTES` in `tools/release.py`.
Merging any other PR releases nothing.

The job `release` of `.github/workflows/image.yaml` then waits for `CI` of that commit, verifies
the provenance of the image already published for it, adds the tags `X.Y.Z` and `latest` to that
image and creates the git tag `vX.Y.Z` with a GitHub Release. Nothing is built again. `latest` is
only for the trial command in `README.md`; servers name the exact version. The text of the
release holds the line for `.env` on the server, says whether the database changes and lists
the pull requests since the last release. The file `install.sh` of the release is
`deploy/install.sh` with that image filled in. These releases are the list of changes; there is no
`CHANGELOG.md`.

A release must be higher than the last one:

- `X.0.0`, the first number: the operator must do something by hand.
- `0.X.0`, the second number: new features.
- `0.0.X`, the third number: only fixes.

If the job fails, read its message and use "Re-run failed jobs"; it finishes what is missing. If it
names an unfinished draft of the release, delete that draft first.
Do not use "Re-run all jobs" for an unfinished release: it builds a new image, and the job stops
if the version already names the old one. The job waits for `CI` for 30 minutes. If `CI` failed
or was cancelled, re-run that first.

One failure needs a step by hand. If a file in `.github/workflows/` changed on `main` before the
job created the release, GitHub refuses it (403 or 404), because the token of a run cannot have
the right to workflows. Make the git tag yourself, then use "Re-run failed jobs":

```bash
git fetch origin
git tag vX.Y.Z <commit of the release>
git push origin vX.Y.Z
```

## When the image scan is red

Grype scans every image published from `main` (job `scan` of `image.yaml`) and, every night, the
newest release (job `scan` of `nightly.yaml`). It is red when the image holds a High or Critical
vulnerability that already has a fix; the log lists the package and the fixed version. It never
holds back an image or a release.

1. Merge the Dependabot PR that brings the fix: the base image for Debian packages and Python
   itself, `app/uv.lock` for Python packages. If there is none yet, start it under Insights,
   Dependency graph, Dependabot. That may bring nothing yet: Dependabot waits 7 days after a new
   version appears, and a fix in Debian reaches us only with a new base image.
2. When the scan of the new image is green, release it (see "Releases"). The nightly scan stays
   red until then, because the released image still has the hole.

The fix may exist only in a newer Python than the 3.13 we use. Then open an issue: the owner decides
between moving to that Python and an exception for this one vulnerability.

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

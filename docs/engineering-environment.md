# Engineering environment: quality gates, commits and agent-agnostic setup

Status: accepted by the owner 2026-12-21. Extends `docs/development-strategy.md`; decision record in
`docs/adr/0005-agent-agnostic-repo-and-quality-gates.md`. Applies to the
`my-first-bank` implementation repository (see the handover plan in the strategy).

Principle: **the repository teaches, the tools enforce.** Everything an agent
needs is a file in the repo, every rule that matters is checked by a command any
tool can run, and nothing depends on one vendor's agent features.

## 1. One entrypoint, same checks everywhere

All quality gates are reached through one `Makefile`. `make` is preinstalled on
Linux and macOS and in CI images and agents know it well; `just` has nicer
syntax but needs an install, which is friction for every contributor and agent.
Targets are thin wrappers, so switching later would be cheap. Python
environments and the lockfile are managed with `uv`. CI runs exactly the same targets, so "green locally" means "green in CI".

| Target | Purpose | Budget |
|---|---|---|
| `make setup` | Install dependencies from the lockfile, install git hooks, run `doctor` | once |
| `make doctor` | Verify tool versions, hooks installed, env file present; says how to fix | seconds |
| `make check` | **Inner loop.** Format check, lint, types, unit tests of changed code | under 30 s |
| `make test` | Full test suite with coverage | minutes |
| `make docs-test` | Only the tests that read documentation; all CI runs of the suite when only `*.md` changed | seconds |
| `make fix` | Apply auto-fixes (ruff format and safe lint fixes) | seconds |
| `make spec` | Both spec validators plus rule-ID/test traceability report | seconds |
| `make ci` | Everything CI runs: `check`, `test`, `spec`, architecture, container smoke (Podman or Docker) | minutes |
| `make rule ID=OPR-011` | Print one rule from the spec (wraps `tools/spec_rule.py`) | seconds |
| `make new-adr TITLE=...` | Scaffold an ADR with the next number | seconds |

Agents are told one thing: run `make check` after every edit and `make ci`
before opening a PR. Failure messages must say how to fix them (custom messages
in tests and scripts), so a weak model does not have to diagnose.

## 2. Gate layers and when they run

| Layer | Runs | Contents |
|---|---|---|
| Agent loop | on demand | `make check` |
| pre-commit (git hook) | every commit | whitespace and line endings, JSON/YAML/TOML, ruff check and format, gitleaks, large files, private keys, spec validator |
| commit-msg hook | every commit | Conventional Commits |
| pre-push (git hook) | every push, on by default | `make check` |
| CI (required on `main`) | every PR | `make ci`, PR title check, protected-path check |

**Yes to pre-commit.** It is already in this repo, works with every agent and
editor because it is a plain git hook, and costs nothing to a human. Hooks stay
fast (seconds); slow work lives in `make ci`. Hook revisions are pinned by SHA.
Because hooks can be skipped (`--no-verify`, cloud sandboxes that never ran
`make setup`), **CI is the real enforcement** and re-runs every hook with
`pre-commit run --all-files`. Cloud agent environments run `make setup` as their
setup script so hooks exist from the first commit.

## 3. Linting and static checks

- **ruff** for lint and format, one `pyproject.toml` config. Start with rule sets
  `E, F, I, B, UP, SIM, C4, PT, DJ, RUF, S` (security) and add more only for a
  concrete recurring mistake; each ignore has a comment.
- **pyright strict** on `app/domain/`, basic elsewhere (decision made).
- **import-linter** contracts as the architecture gate: `domain` must not import
  Django, `persistence` or `web`; `web` must not touch models except through
  services. This turns the layering from the strategy into a failing test.
- **django-upgrade** (hook) and **djlint** for templates; **codespell** for
  typos with en_US spelling (matches the existing repo convention).
- **gitleaks** and `detect-private-key` stay.
- Coverage and mutation thresholds are as in the strategy.

Lint rules are adopted by changing config in a PR, never by an agent adding
`# noqa` or `# type: ignore` without a reason comment; a hook rejects bare ones.

## 4. Commit and PR rules

- **Conventional Commits** (already enforced by hook): `type(scope): imperative
  summary`, English, body explains why, wrapped at 75 columns.
- Types: `feat fix docs test refactor perf build ci chore revert`.
  Scopes are the `area:*` names: `domain persistence web auth time io deploy ci
  spec repo`. The hook and CONTRIBUTING list them so nobody guesses.
- **One commit per PR** at hand-off. Squash merge takes the PR title as the
  subject and that commit's body, so CI checks the PR title against the same
  Conventional Commits pattern.
- TDD shows in the PR description, as the output of the tests failing first.
- `Assisted-by: AGENT: MODEL VERSION` trailer stays as in `AGENTS.md`; a hook
  validates its format when present, it is never invented by a script.
- One issue per PR, linked with `Closes #n`; PR template stays.
- A release is a small PR that changes the version in `app/pyproject.toml`; the image workflow
  does the rest (`CONTRIBUTING.md`, "Releases"). The releases on GitHub are the list of changes;
  no release-please and no `CHANGELOG.md`.

## 5. Agent-agnostic setup

Layout of agent-facing files (all committed):

```
AGENTS.md                 the one entry point, target under ~80 lines
app/AGENTS.md, ...        nested files for local rules, loaded when working there
CLAUDE.md                 single line: "See AGENTS.md" (or an @import) for tools that only read it
.agents/skills/<name>/    canonical playbooks, SKILL.md with name + description
.claude/skills            symlink to ../.agents/skills (and similar bridges if a tool needs a path)
.github/ISSUE_TEMPLATE/   task, spec-question, bug forms
tools/                    deterministic helper scripts (no model needed)
docs/map.md               generated repo map: where things live, one line each
```

Rules:

1. **AGENTS.md first, others bridge to it.** No instruction is written only in a
   vendor-specific file. `.agents/skills` is the canonical location; symlinks
   keep tools that expect another path working. Support for `.agents/skills` and
   for skill files in general differs per tool, so the same content must also
   work when read as plain Markdown: every skill is a short numbered procedure
   that a human or any model can follow without special loading.
2. **Enforcement never lives in agent-specific features.** Claude hooks, custom
   subagents or editor rules may speed things up but are optional; the actual
   guarantees are git hooks, `make` targets and CI.
3. **Progressive disclosure.** AGENTS.md holds commands, a few
   non-negotiables (never edit protected paths, never weaken tests, escalate with
   `SPEC-QUESTION`, no new dependencies, no secrets), non-obvious facts and
   pointers; workflow and TDD live in `CONTRIBUTING.md` and skills. Details live in skills and
   nested files so small models do not pay tokens for context they do not need.
4. **Tools beat prose.** If a step is mechanical, ship a script instead of
   instructions: `make rule ID=...` (`tools/spec_rule.py`) prints one rule from the ~310 KB spec,
   `tools/rule_coverage.py` lists rules without tests, `tools/spec_index.json`
   maps rule IDs to line ranges, `make new-adr`, and a scaffold command for a
   domain service plus its test file. The spec is never read whole; AGENTS.md says so.
5. **Templates for every repeated activity**, same idea as the issue form. The
   first skills are `tdd-slice`, `open-pr` and `spec-change`; the rest are added
   when first needed:

| Activity | Template or skill |
|---|---|
| Write an issue for an agent | issue form `task` (exists) |
| Raise an ambiguity | issue form `spec-question` |
| Implement a slice test-first | skill `tdd-slice`: red, green, refactor, evidence in PR |
| Change a domain rule | skill `spec-change`: spec text, schema, fixtures, validator, tests together |
| Add a persistence migration | skill `add-migration` |
| Add a UI string | skill `add-ui-string` (English source string, Czech translation, test) |
| Add a dependency | skill `add-dependency` (issue first, owner approval, lockfile) |
| Open a PR | PR template, skill `open-pr` (checklist, `make ci`, red evidence) |
| Review a PR (coordinator) | skill `review-pr` (criteria, rule coverage, escape hatches) |
| Write an ADR | `make new-adr` |
| Repository handover | skill `handover` (checklist from the strategy) |

6. **Foolproof by construction.** Lockfile and pinned tool versions; `.env.example`
   with no secrets; a dev container or setup script so a fresh machine reaches
   green with `make setup && make check`; protected paths enforced by CI and
   CODEOWNERS, not by trust; generated files carry a header saying how to
   regenerate; test factories and fixtures so tests start from examples, not
   from scratch.
7. **Cheap to start.** Predictable names (tests mirror source paths, rule IDs in
   test names), a docs map, small files, and a first-run path of exactly three
   commands in the README. Anything an agent re-derives twice becomes a script,
   skill or AGENTS.md line; the coordinator reviews friction at each milestone
   ("what did agents waste tokens on?") and fixes the repo, not the prompt.

## 6. What AGENTS.md contains

`AGENTS.md` is read at the start of every agent session, so each line costs
tokens every time. Target under ~80 lines, never above 200. It holds only what an
agent needs to act correctly right away and cannot cheaply discover; anything else
is a link, a script or a skill. A line earns its place if removing it would make
agents fail or waste time repeatedly.

Outline, in this order:

1. **What this is** (3 lines): the product, the stack, the one-line architecture
   (domain core without Django, thin web layer).
2. **Commands** (the most valuable section): copy-pasteable, one line each.
   - setup, `make check` (inner loop), `make test`, `make ci`, `make fix`
   - **run one test:** `make test ARGS="tests/unit/test_ledger.py::test_name -x -q"`
   - run one file, or a keyword with `-k` (test names carry rule IDs as `opr_011`, so
     `ARGS="-k opr_011"` selects a rule's tests) the same way, and re-run last failures with `ARGS="--lf"`
   - show one spec rule: `make rule ID=OPR-011`
   `make test` passes `ARGS` to pytest inside `app/` (where `pyproject.toml`
   lives, per the strategy layout) through `uv`, so the working directory and
   the tool invocation are never the agent's problem; paths in `ARGS` are
   relative to `app/`. The examples are illustrative; M0 fixes the exact form.
   Agents are told to iterate with the narrowest command and widen only at the end.
3. **Non-negotiables** (about 8 lines): never edit protected paths (`web-spec/`,
   `docs/adr/`) without an issue that says so; never weaken, skip
   or delete tests to get green; no new dependency without approval; no secrets
   anywhere; stop and raise `SPEC-QUESTION` instead of guessing a rule; never
   read the whole spec, use the rule script.
4. **Non-obvious things only**: hidden or surprising facts that a directory
   listing does not reveal (for example generated files, the rule-ID test markers,
   the spec being too large to read). Self-explanatory names are not repeated.
5. **Attribution**, one line: when AI assisted, end the body of each commit
   message and pull request description (after a blank line) with `Assisted-by:
   AGENT_NAME: MODEL_NAME MODEL_VERSION`, using the actual tool and model
   version; a human committing alone without AI adds nothing. Attribution lines a
   tool adds by default may stay, but must not replace or conflict with
   `Assisted-by`. This is the only commit rule repeated here, because it is the
   one agents most often get wrong; the rest of the commit and PR rules live in
   `CONTRIBUTING.md`.
6. **Pointers**, a few lines: workflow and the other commit and PR rules in
   `CONTRIBUTING.md` (not duplicated); playbooks live in `.agents/skills/` (use
   them; some tools do not discover that folder by themselves); ask questions
   with a `SPEC-QUESTION` issue or `@claude` on a PR.

Rules for keeping it short and useful:

- **Commands over prose.** Show the command, not a paragraph about it.
- **Rules, not explanations.** Reasons live in ADRs and the strategy; AGENTS.md
  links to them once.
- **Nested files for local rules.** `app/AGENTS.md`, `app/domain/AGENTS.md` and
  `web-spec/AGENTS.md` hold only what applies there (for example "no Django
  imports in domain"), so the root file stays general. Each nested file stays
  under about 40 lines.
- **No duplication.** Anything that can be generated (commands from the
  Makefile `help` target, the repo map) is generated or linked.
- **Tested.** CI checks that the `make` targets and script paths named in
  AGENTS.md exist, that the file is under the limit, and that AGENTS.md itself
  contains the `Assisted-by` rule (this checks the file, not commits; commit
  trailers are only format-checked when present). Illustrative arguments such as
  test names or flags are not checked.
- **Reviewed for friction.** At each milestone the coordinator asks what agents
  wasted tokens on, then adds a line, script or skill, and removes lines nobody
  needed. The file is edited like code: small PRs, owner-reviewed (CODEOWNERS).
- **Same text for every tool.** `CLAUDE.md` and any other vendor file only
  point to it; no tool-specific instructions are duplicated.

The file itself is created in the new repository during M0; until then this
section is the specification for it.

## 7. Contributing with any agent or model

CONTRIBUTING.md gets a short "Bring your own agent" section: point your tool at
`AGENTS.md`, run `make setup`, pick an issue labelled `ready`, follow the skill
named in it, finish with `make ci`. Because rules are enforced by git hooks and
CI, a weaker model (for example OpenCode with a small model) gets the same
feedback and the same guardrails as the coordinator; issues carry explicit test
cases so a model that plans poorly still has a path. Maintainer-side review does
not depend on which agent wrote the PR; the `Assisted-by` trailer records it.

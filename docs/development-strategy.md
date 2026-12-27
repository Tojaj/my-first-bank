# Development strategy: agent-driven, test-first

Status: accepted by the owner 2026-12-21. It decides the repository layout and the TDD procedure.
Quality gates, commit rules and the agent-agnostic setup are in
`docs/engineering-environment.md`.
Domain rules stay in the specification; this file only covers *how we build*.

## 1. Operating model

One human (the owner) works asynchronously through GitHub issues and PRs. Work
is done by three tiers of agents:

| Role | Label | Model and effort | Does |
| --- | --- | --- | --- |
| Coordinator and reviewer | none | Opus 5.6 | Slices the spec into issues, writes acceptance tests-as-contracts, reviews PRs in a separate thread from the implementer, keeps the backlog and `docs/` current, triages `spec-question`s |
| Core implementer | `tier:opus` | Opus 5.6, low | Domain, ledger, persistence, interest, time, auth, import/export |
| Mechanical implementer | `tier:sonnet` | Sonnet 5.6, medium | Templates, forms, CSS, English texts and their Czech catalog, CI, deploy boilerplate, fixtures |
| Trivial changes | `tier:haiku` | Haiku 5.5 | Text or config edits that the issue spells out word for word |

Implementers never edit the spec or schema. Only the core tier touches money,
time or ledger code. The coordinator implements only tiny unblockers.

The owner is the only merger. Agents open PRs, never merge, never push to `main`.

### Flow

1. Coordinator writes an issue from the template (§4) and labels it with a tier
   (`tier:opus`, `tier:sonnet`, `tier:haiku`) and an `area:*`.
2. The owner starts the implementer by adding label `ready`; an issue without it
   is never picked up. `@claude` mentions are for feedback and questions.
3. Implementer writes the failing tests (red), makes them pass (green) and opens a
   draft PR on `claude/<issue>-<slug>` with the red output in its description.
4. CI must be green. The coordinator reviews against the issue's acceptance
   criteria and the cited rules, then leaves a verdict comment.
5. Owner merges (squash). Coordinator closes the loop: checks that CI on `main`
   is green (a red `main` is fixed first), updates the epic checklist and, at
   milestones only, `web-spec/revision-status.md`.

### Escalation instead of guessing

If the cited rules are ambiguous, contradictory or silent, the implementer stops,
comments `SPEC-QUESTION:` with the rule IDs and the two readings, labels the
issue `spec-question`, and does not merge a guess. The coordinator resolves it by
a spec PR (rule + schema + fixtures + validator together, per web-spec/AGENTS.md)
or asks the owner. Decisions in revision-status §2 and the §7 guardrail are never
reopened by an implementer.

## 2. Repository management

**Two-phase repository plan (decided).** This repository (`my-first-bank-specs`)
is for refining the specification and this strategy only. When both are
sufficiently ready, this repository is archived (frozen) and the needed content
is copied into a new repository, `my-first-bank`, which becomes the single
monorepo for specs and code from then on. All implementation, issues and agent
work happen only there. Reason: in the final repository "rule change = spec +
schema + code + tests" is one PR and agents see one source of truth.

Handover (done 2026-12-21, owner approved): specs, schema, fixtures, validator, glossary,
ADRs, strategy, `AGENTS.md`, `CONTRIBUTING.md`, hooks and templates were copied here; the
Android specification, the stale `schema/fragment-*.json` drafts and `web-spec/archive/`
stay in the archived `my-first-bank-specs`, which also keeps the history. Remaining
manual steps: labels and milestones, branch ruleset, archive `my-first-bank-specs`.

Layout of `my-first-bank` (new items besides the copied specs):

```
app/                    Django project (manage.py, pyproject.toml)
  mfb/                  settings, urls, wsgi
  domain/               plain-Python services: no Django imports, no I/O, injected clock
  persistence/          models, DomainWriteGateway (DAT-017), migrations
  web/                  views, forms, templates, HTMX partials, static
  locale/cs/            Czech catalog; English is the source text (LOC rules)
  tests/
    unit/               domain, runs in milliseconds, no DB
    integration/        gateway, SQLite, import/export, tick
    e2e/                request-level tests through Django test client
    contract/           validate generated exports against web-spec/schema
    scenarios/          executable versions of spec §6 sample scenarios
deploy/                 Dockerfile, compose.yaml, env.example (no secrets)
.github/                workflows, issue/PR templates, CODEOWNERS
docs/                   adr/, development-strategy.md, backlog.md
```

Rules that keep agents productive:

- **Domain core has no Django imports.** Money is integer minor units or
  `Decimal` as the spec dictates; time comes only from an injected `Clock`.
  This makes tests fast, deterministic and cheap for small models.
- **Spec is the contract, kept out of context by default.** `web-spec/…web.md`
  is ~310 KB; no agent loads it whole. Each issue embeds a *context pack*: the
  verbatim text of the cited rules (IDs like OPR-011, TIM-021) plus the files to
  touch. A small script `tools/spec_rule.py <ID>` prints one rule so agents can
  fetch more on demand.
- **Traceability.** Test names carry rule IDs in
  lowercase with underscores (`test_opr_011_matching_cap`), so `-k opr_011`
  selects a rule's tests; a marker may be added for reports. `tools/rule_coverage.py` lists spec rules with
  no test; it is informational at first and gated per milestone later.
- **One PR = one issue = one vertical slice**, target under ~400 changed lines
  excluding tests and fixtures. Larger means the coordinator slices again.
- **Specs are protected.** CODEOWNERS makes `web-spec/` and `docs/adr/` owner-reviewed;
- Branches `claude/<issue>-<slug>`; Conventional Commits and the `Assisted-by:`
  trailer per `AGENTS.md`; one commit per PR at hand-off; squash merge; linear
  history; delete branch on merge.
- `main` protection: PR required, CI required, no force-push. Branches need not be
  up to date with `main`; CI on pushes to `main` catches PRs that break each other.

## 3. TDD procedure

Per issue the implementer follows red, green, refactor:

1. **Red**: tests encoding the acceptance criteria, run and shown failing for the
   right reason (quote the failure in the PR).
2. **Green**: the minimum code to pass.
3. **Refactor** (optional, tests untouched).
4. Tests are never weakened, skipped or deleted to get green; changing a test the
   coordinator wrote requires a `SPEC-QUESTION`.

Test strategy by layer:

- **Domain unit tests** from the spec's formulas (§5) and worked scenarios (§6),
  as table-driven cases with exact expected amounts.
- **Property tests (Hypothesis)** for invariants that prevent the guaranteed
  failures: ledger always sums to balances, no double posting under repeated
  requests (request IDs), rounding never creates or loses money, interest is
  deterministic for the same inputs and clock.
- **Time tests** with a fake clock: tick catch-up, clock set back (TIM-010 guard),
  DST in `Europe/Prague` (TIM rules).
- **Contract tests**: export of any generated state validates against
  `web-spec/schema` using the existing fixtures and validator; import of every
  `valid-*` fixture succeeds and every `invalid-*` is rejected with a safe error.
- **Request-level e2e** through Django's test client for auth, write mode,
  throttling and CSRF. A few Playwright smoke tests only for HTMX flows.
- **Failure-mode tests** are mandatory per the §7 guardrail: interruption in the
  middle of an atomic range (DAT-016), repeated submit, restore of a damaged ZIP.

CI gates (GitHub Actions, required on `main`): ruff check+format, type check
(pyright, strict, on `domain/`), pytest with coverage (domain core ≥ 95%
lines and branches, rest ≥ 85%), the spec validator, pre-commit, gitleaks,
container smoke test (Podman and Docker). Mutation testing (mutmut) on `domain/` runs nightly and is
reviewed by the coordinator; it is how we detect tests that agents wrote to pass
rather than to protect.

## 4. Issue and PR conventions

An issue is a self-contained work order a cheaper model can finish without
guessing. Required sections (enforced by `.github/ISSUE_TEMPLATE/task.yaml`):

1. **Goal** in one sentence and the user scenario it closes.
2. **Spec rules** cited by ID, with verbatim text pasted (context pack).
3. **Acceptance criteria** as a checklist of observable behaviors; for every tier
   the coordinator also provides the list of test cases (inputs and expected
   outputs) so the failing tests are nearly dictated.
4. **Files and boundaries**: files to create or edit, and files that must not change.
5. **Out of scope** and **depends on** (issue links).
6. **Definition of done**: CI green, red evidence in the PR, no new dependency without
   approval, no TODOs left, docs updated if behavior or commands changed.

Tier assignment heuristic: anything touching money, time, atomicity, auth or
import/export needs `tier:opus` (Opus 5.6, low) and gets an Opus review; UI wiring,
templates, catalog strings, CI and deploy boilerplate may be `tier:sonnet` (Sonnet
5.6, medium); `tier:haiku` only for trivial text or config edits. If a PR fails
review twice, the coordinator moves the issue up a tier or to a higher effort
instead of iterating a third time.

Labels: `tier:*`, `area:*` (domain, persistence, web, auth, time, io, deploy, ci),
`ready`, `blocked`, `spec-question`, `needs-owner`.
Issues are grouped under epics (one tracking issue with a checklist) and
milestones M0–M7 below.

The PR template asks for: linked issue, red-test evidence, rules covered, risk
notes, and the `Assisted-by:` trailer.

## 5. Roadmap

Vertical slices, thin first, the riskiest rules earliest.

- **M0 Foundations**: app skeleton, CI, `Clock`, tooling scripts, Dockerfile,
  walking skeleton (login page deployed to the Pi). Mostly Haiku, Opus-reviewed.
- **M1 Ledger core**: data model, `DomainWriteGateway`, operations (OPR) on a
  single envelope, request-ID idempotency, invariants property tests.
- **M2 Time and interest**: schedule and next cycle, cycles, tick, catch-up, rates,
  rounding, matching.
- **M3 Auth and modes**: parent accounts, Argon2id, sessions, throttling, write
  mode vs child view, CLI password reset.
- **M4 Import/export**: ZIP, schema validation, pre-import snapshot, restore,
  error states.
- **M5 UI and localization**: Czech catalog, HTMX screens, banners, accessibility.
- **M6 Deployment**: GHCR workflow, pinned digest, Pi runbook.
- **M7 English**: English beside Czech, chosen per device (ADR 0007); formats, parents' guide.

The coordinator keeps only the next ~2 milestones broken into issues; later ones
stay as epics so the backlog does not rot while the spec is fixed.

## 6. Managing agents and cost

- Prompts live in the repo: `AGENTS.md` (root and `app/`) holds commands, a few
  non-negotiables and pointers to `CONTRIBUTING.md` and the skills, so every agent
  session starts equally informed.
  The `app/AGENTS.md` is created in M0 and kept short (see `docs/engineering-environment.md` §6).
- Prefer many small issues over long agent sessions; context resets between issues.
- Coordinator cadence: one planning pass per milestone, one review pass per PR,
  a weekly "state of the backlog" comment on the tracking issue. Cheap tiers do
  the volume.
- Measure per milestone: PRs merged without rework, review rounds, escaped bugs,
  spec-questions raised. Move work up or down a tier based on those, not on feel.
- Dependencies are pinned (lockfile) and added only through an issue that names
  them; the owner approves any new runtime dependency.
- Secrets: never in repo, issues or agent prompts; agents run without deploy
  credentials. Deployment to the Pi is an owner action.

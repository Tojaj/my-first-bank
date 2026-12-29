# Repository blueprint for `my-first-bank`

Status: proposal. High-level plan of what the implementation repository should
contain and when. Companion to `development-strategy.md` and
`engineering-environment.md`. Items are created during M0 unless a milestone is given.

Inspired by the owner's [ExOShell](https://github.com/Tojaj/ExOShell) repository; choices
here are made on their merits, not copied.

## 1. Root files

| File | Purpose | Notes |
|---|---|---|
| `README.md` | What it is, one-command trial, development setup, links | Owner and contributor entry point |
| `LICENSE` | GPL-3.0 for code; spec text and docs under the same license unless decided otherwise | |
| `CONTRIBUTING.md` | Workflow for humans and agents | Exists; copied over |
| `AGENTS.md` | Agent entry point | Per `engineering-environment.md` §6 |
| `SECURITY.md` | How to report a vulnerability, supported versions, scope | Private advisory link; only latest `main` or release supported; scope points to the threat model; states the LAN/VPN-only exposure |
| `ARCHITECTURE.md`, `THREAT_MODEL.md` | Mental model and security model | At the root, so GitHub and readers find them (see §2) |
| `AGENTS.local.md` | Per-machine agent notes | Git-ignored; AGENTS.md says to load it if present |
| `CODE_OF_CONDUCT.md` | [Contributor Covenant](https://www.contributor-covenant.org/) 3.0, standard text with the enforcement contact filled in | Enforcement contact is the private security reporting channel; M0, since the repo is public |
| `Makefile`, `pyproject.toml`, `uv.lock` | Tooling | Layout in the strategy |
| `.github/` | Workflows, templates, CODEOWNERS, Dependabot | §3 |

## 2. Documentation

Stored in `docs/` as plain Markdown next to the code, so agents read it without a build.

| Document | Content | Size target |
|---|---|---|
| `ARCHITECTURE.md` (root) | Overview, invariants, components and trust, key flows (a write through the gateway, the tick, import/export), repository map; Mermaid diagram; ADR links | 1-2 pages |
| `THREAT_MODEL.md` (root) | Assets (ledger, parent credentials, backups), trust assumptions, adversaries (child, other household member, LAN attacker, supply chain; out of scope listed), boundaries and controls table, threats and residual risks table with spec rule IDs, "keeping this current" | 1-2 pages, table-driven |
| `docs/adr/` | Decisions with front matter (`status`, `date`) and an `AGENTS.md` for ADR authoring, | one per decision |
| `docs/spec/` | The normative spec, schema, fixtures (moved from `web-spec/` or kept in place) | as is |
| `docs/runbook.md` | Run a server: install, update, go back to a pinned digest, back up, restore, forgotten password, troubleshooting | M6 |
| `docs/GLOSSARY.md` | Terminology | exists |
| `docs/parents-guide.md`, `docs/pruvodce.md` | Guide for parents in English and Czech; on the website | M8 |

Threat model and architecture are written as short living documents and updated in
the same PR as the change they describe; reviewers check that box in the PR template.

**Website (M8).** Zensical, pinned in the dependency group `site` of `app/pyproject.toml`.
`make site` (`tools/build_site.py`) builds `site/` and the pages of `docs/` once per language, in
strict mode; `docs.yaml` publishes the result to GitHub Pages through `actions/deploy-pages`, and
pull requests upload it as a 7-day preview artifact. Zensical is pre-1.0 (built by the Material for
MkDocs team), so content stays plain Markdown. The site holds the guides for parents and the
runbook; the ~310 KB spec stays in the repo, not the site. The repository and the Pages
site are public, so the threat model and runbook are published; write them
accordingly (no private infrastructure details, reserved example domains).

## 3. GitHub configuration

Workflows (actions pinned by commit SHA with version comment, `permissions: {}` at top and least privilege per job, concurrency groups, job timeouts):

| Workflow | Trigger | Does |
|---|---|---|
| `ci.yaml` | PR, push to `main` | Separate parallel jobs so a failure names its cause: `lint` (pre-commit hooks: ruff, actionlint, zizmor, shellcheck, gitleaks), `type-check`, `tests` (coverage floor), `spec` (both validators and rule coverage), `commit-messages` (every commit follows Conventional Commits, skipped on push), `pr-title` (title format, protected-path check), `container-smoke` (Podman and Docker, and Podman on ARM64), `dependency-review` (pull requests only, blocks new dependencies with moderate or higher severity); plus one aggregate job `CI` that fails unless all succeed. A PR that changes only `*.md` outside `web-spec/` (job `changes`) skips `type-check`, `browser`, `spec` and `container-smoke`, and `tests` runs only the tests that read documentation. Only `CI` is the required status check |
| CodeQL | repository setting | CodeQL for Python through GitHub default setup; no workflow file |
| `nightly.yaml` | cron | Mutation tests on `domain/`, rule coverage report, Grype scan of the image `latest` |
| `image.yaml` | push to `main` | Build ARM64 and AMD64 on native runners, push each to GHCR by digest, pull it and run `make container-smoke` on it; only when both passed, join them as `sha-<12>`, with SBOM and signed provenance. Grype scans the image for High and Critical vulnerabilities that have a fix; a finding makes the run red but blocks nothing. No tag `main`, no build cache. When the commit changes the version in `app/pyproject.toml`, the job `release` waits for `CI`, verifies the provenance, tags the same image `X.Y.Z` and `latest` (only for the trial command in `README.md`) and creates the git tag and GitHub Release, which are the list of changes; there is no `CHANGELOG.md` |
| `docs.yaml` | PR and push to `main` that touch the sources of the website | Strict build with a 7-day preview artifact; deploy to Pages from `main` |

The default branch is `main`. The specification was imported at the handover (see the strategy).

Repository settings, applied once (the repository is public, so CodeQL, dependency review, secret scanning and private advisories are available at no cost):

- Branch ruleset on `main`: PR required, required checks, linear history, no force-push, code owner review for protected paths.
- Squash merge only, PR title as commit, auto-delete merged branches. One commit per PR.
- Branches need not be up to date before merging; CI on `main` catches PRs that break each other.
- Private vulnerability reporting (private advisories) on; secret scanning and push protection on; Dependabot alerts and security updates on.
- `dependabot.yaml` for `uv`/pip, GitHub Actions and Docker, with a cooldown (for example 7 days) and a low open-PR limit; all dependency ecosystems the repo uses stay enabled.
- Hooks and CI lint to adopt: `actionlint`, `zizmor` (workflow security), `shellcheck`, `gitleaks`.
- Labels and milestones from the strategy; issue forms (`task`, `spec-question`, `bug`); PR template; CODEOWNERS.
- Discussions off (the issue tracker is the single channel); Actions allowed from this repo and pinned third-party actions only.
- GHCR package visibility and retention decided with the first image (M6).

## 4. Supply-chain and secrets hygiene

When each security step happens, and why: `development-strategy.md` §7.

Lockfile committed; dependencies pinned and added by issue; base image pinned by
digest; non-root container, read-only and without capabilities; no secrets in
repo or image (env file on the Pi); gitleaks in hooks and CI; deploy uses a pinned image digest per the spec.

## 5. Sequencing

| When | Items |
|---|---|
| M0 | README, LICENSE, CONTRIBUTING, AGENTS.md, SECURITY.md, CODE_OF_CONDUCT.md, ARCHITECTURE (first cut), THREAT_MODEL (first cut), `ci.yaml` with the aggregate gate, hooks, repo settings; security steps of the strategy (§7.1) |
| M1-M5 | Keep ARCHITECTURE and THREAT_MODEL current per PR; nightly mutation |
| M6 | runbook, image workflow with attestations, release automation |
| M8 | Guides for parents, website |
| M9 | Image scan, locked container, security review; a new project does them earlier (strategy, §7) |

# Revision status (web): My First Bank

Non-normative handover state. The specification decides in any conflict; domain rules are never added here. Git holds the history of how decisions were reached.

## 1. How to continue

1. This file: decisions not to reopen (§2) and the guardrail (§7).
2. `product-specification-my-first-bank-web.md`: the sole normative source (Part I product, Part II DAT/TIM/OPR/SPR/SCH, sections 5–8).
3. `schema/mfb-backup.schema.json`, `schema/fixtures/` and `tools/validate.py`: the portable format and a validation aid (not an application test).

How we build (repo layout, TDD, agents) is in `docs/development-strategy.md`; terminology in `GLOSSARY.md`.

## 2. Decisions (do not reopen without an explicit owner decision)

- **Form and exposure:** responsive web app, server-authoritative, no PWA/offline sync; home LAN + VPN overlay only, plain HTTP there in MVP.
- **Scope:** one household, one bank. Children are profiles, not accounts. No multi-tenancy, registration or roles.
- **Stack and deployment:** Python, Django monolith + templates/HTMX, domain in plain-Python services, no JS build. One ARM64 container, one worker process, SQLite on the Pi's NVMe volume. Local build first, then GitHub Actions multi-arch build → GHCR with pinned tag/digest; secrets only in an env file on the Pi.
- **Auth:** parent accounts (equal), password ≥ 10 chars + Argon2id, DB sessions (30 days sliding, 90 days absolute), CSRF, persistent throttling (5 failures → 15 min, then 60 min). Write mode 15 min after the last saved change or password verification, at most 60 min after the verification, then child view; export, import and bank deletion need verification within 5 min. First parent: setup page while no account exists, optional `MFB_SETUP_CODE`. Forgotten password: operator via Django CLI.
- **Time:** the server clock (NTP is the operator's job) is the only source; no anomaly detection or time acceptance. A cycle settles only when due and strictly after the latest completed cycle (TIM-010). Tick ~every minute, at startup and before every write; no task queue, no push.
- **Schedule and cycles:** no schedule revisions; `cycleId` = decimal `scheduledFor`, `operationId = interest:<cycleId>`; a schedule change recomputes `next_cycle`. Completed cycles keep `cycleId`, `scheduledFor`, `actualProcessedAtUtcMs` and breakdown rows.
- **Interest:** rate period week/month/year chosen once in the wizard; interest credited weekly in whole halers with the sub-haler remainder carried per envelope (`carryAfter`). At the money limit interest is clamped and marked `capped`, never blocking (TIM-023).
- **Ledger:** no stored balances or projections, everything is `SUM` over items; money limit only on amounts and envelope balance; metrics may go negative. Corrections: no reclassification action, no request hash.
- **Checks:** a cheap startup check (DAT-013 pt. 4) and a separate full domain validation for import candidates and exports (DAT-013 pt. 7).
- **Idempotence:** one mechanism. Signed one-time request tokens; the UUID is the `operationId` or a key in the local `request_results` table; `tokenKey` is replaced on import and bank deletion (TIM-018). No control-request history.
- **Matching:** the outcome is stored on the deposit item (`matchingId` + `matchingReason`); no separate evaluation records.
- **Backup:** ZIP (`data.json` + `manifest.json`, SHA-256). Import = full validation → confirmation → snapshot to `snapshots/` (latest 3) → replace all domain tables in one transaction. No unverified/diagnostic export, no data generation id, no portable "not activated" state. Pi host backup is operator infrastructure (SPR-011 pt. 6). Deleting the bank needs an export of its current state or an explicit refusal.
- **Language:** UI in Czech and English, chosen per device; a new device follows its browser, else English. Not bank data, not in a backup. Currency stays Kč (LOC-003, LOC-006, ADR 0007).
- **Outside MVP:** extras in `future-extensions.md`; photos, push, passkeys/biometrics, child accounts, roles, Postgres, public exposure/HTTPS, multiple workers.

## 3. Schema and fixtures

The bundle `schema/mfb-backup.schema.json` is authoritative; `schema/fragment-*.json` are stale drafts and are not carried over. Run from `web-spec/`: `python3 tools/validate.py --schema schema/mfb-backup.schema.json --dir schema/fixtures` (all `valid-*` pass, all `invalid-*` fail).

## 4. Terminology to watch

Meanings are fixed in `GLOSSARY.md`; these words still carry several senses in the spec text: transaction, account, deposit, bonuses (metric vs. matching drawdown), archive, backup, cycle/settlement/tick, schedule vs. plan, "2×" vs "1:1", "Savings" (initial name vs. default role).

## 5. Next step
The first two are independent of each other.

1. Install the current release on the Pi by `docs/runbook.md`, then release `1.0.0`.
2. Build the English UI (milestone M7) and release it once complete; until then the app itself is only in Czech.
3. Further spec changes happen in `my-first-bank` (rule change = spec + schema/fixtures + validator + code + tests in one PR).

## 6. Not decided (left to implementation)

- Visual design, HTMX components and exact UI copy (structure is normative).
- Anything listed as outside MVP in §2 needs a separate decision and a spec change.

## 7. Working guardrail and handover criterion

> We propose a straightforward household aid for parents and children, not a banking platform. Specify the simplest solution that clearly covers the approved MVP and prevents real data loss, wrong amounts and double posting. Justify every additional persistent datum, state, exception, confirmation and audit layer by a concrete user scenario or an existing requirement. If a simpler design achieves the same result, recommend it and describe the limitation. Measure progress by closed scenarios and removed contradictions, not by the number of provisions, fields and pages. First fix and unify the existing rules; only then add missing ones. Do not confuse approval of the direction with prior approval of all technical details.

1. **Scenario and boundary first, then mechanism.** A safe refusal with an explanation can be better for MVP than another repair protocol.
2. **Separate the product from the technology.** Ask the user about impact on behavior, scope, access or recovery. Propose ordinary technical choices together as a whole topic, with justification; do not require a separate product decision for every field name.
3. **One rule has one authoritative place.** Fix contradictions in the affected provisions and examples, not by an additional amendment that leaves both versions valid.
4. **Verify origin and lifetime for data.** It must be clear whether something is current domain state, immutable history, a rebuildable projection or a local operational datum.
5. **Approved is not infallible.** Distinguish a technical fix inside the approved intent from a change of guarantees, which requires an explicit decision.
6. **Verify connected scenarios.** Besides the happy path, check relevant failures, interruptions and repetitions.
7. **Keep working overhead small.** One plan, a concise handoff state, an existing register and examples. A test aid must verify a concrete contract, not pretend to be a finished application.

The specification is sufficient to hand over to implementation when the MVP's common flows and their important failures have an unambiguous outcome, a backup can be assembled and restored without missing data, schema and examples agree, and no open product choices blocking those flows remain. It need not prescribe every internal class, transaction implementation or hypothetical future feature.

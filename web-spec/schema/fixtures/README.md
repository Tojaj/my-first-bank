# Fixtures for the working transcription of the `mfb-backup.schema.json` schema

Acceptance examples illustrate the normative SCH, add nothing to it and do not extend it.

Check (development aid, not a reference import gate):
`pip install -r tools/requirements.txt`
`python3 tools/validate.py --schema schema/mfb-backup.schema.json --dir schema/fixtures  (from the root of `web-spec/`)`.
Files `valid-*` must pass, files `invalid-*` must fail. Each `invalid-*` tests exactly one rule. One-off check, not an application test.

Activation in the examples: Sunday 2026-07-12 18:00 `Europe/Prague` (UTC+2),
`activatedAt = 1783871880000`, first cycle `scheduledFor = 1783872000000`.
Rate 20 units = 0.2 % per week, `ratePeriod = week` (approved default SPR-030).

| File | Meaning |
| --- | --- |
| `valid-active-min.json` | Activated empty bank: activation, schedule, next cycle, profile with default envelope. |
| `valid-active-buenos-aires.json` | Same content as `valid-active-min`, but zone `America/Argentina/Buenos_Aires` — positive proof of a multi-level IANA zone (SCH-001). |
| `valid-active-full.json` | Initial deposit 200 Kč before the cycle, interest cycle with breakdown (base 200 Kč → interest 40 halers) and a matching deposit (reason `applied`), subsequent deposit 100 Kč + matching 100 Kč, ordinary correction. |
| `valid-active-end-before-creation.json` | Same as `valid-active-full`, but the matching rule ends 2026-07-11 (end instant 2026-07-12 00:00 in Prague), before its `createdAtUtcMs`: an edit after the server clock was set back (SCH-005.18). |
| `valid-active-year-rate.json` | Same as `valid-active-min`, but `ratePeriod = year` and rate 1040 units = 10.40 % per year (TIM-022). |
| `valid-active-unsorted-ops.json` | Same content as `valid-active-full`, but operations out of canonical order — import accepts, export sorts (SCH-005.19). |
| `valid-active-carry-two-cycles.json` | `ratePeriod = year`, rate 100 units (1 % per year), deposit 400 Kč, two cycles paying 7 and 8 halers with `carryAfter` 360 000 and 200 700; the second base includes the first interest (TIM-022 point 4). |
| `invalid-rate-over-period.json` | `ratePeriod = month` with rate 40001 units, above the monthly maximum 40000 (TIM-022). |
| `invalid-unknown-field.json` | Unknown field `color` in envelope (SPR-024). |
| `invalid-bad-uuid.json` | Uppercase letters in UUID (SCH-003). |
| `invalid-zero-target.json` | Zero envelope target (OPR-023). |
| `invalid-capped-zero.json` | Finite budget 0 (OPR-014). |
| `invalid-interest-prefix.json` | `interest:` with index 0 (SCH-003). |
| `invalid-null-root.json` | Root `null` instead of object (SCH-002/SCH-005). |
| `invalid-date-range.json` | Expiry 2101 out of range (OPR-014, section 5). |
| `invalid-text-time.json` | Time as string (SCH-001). |
| `invalid-dup-key.json` | Duplicate key `profiles` in raw JSON (SPR-024, strict reading). |
| `invalid-nan.json` | Constant `NaN` in raw JSON (SPR-024, strict reading). |
| `invalid-first-cycle-not-after.json` | `nextCycle.scheduledFor` equals `activatedAt`, so it is not strictly later (SCH-005.7). |
| `invalid-zero-interest-item.json` | Zero `interestHalers` in a cycle row nevertheless carries `interestItemId` (SCH-005.15). |
| `invalid-carry-mismatch.json` | `carryAfter` does not equal the remainder of the interest calculation (TIM-022.4). |
| `invalid-zero-delta.json` | An item with `balanceDeltaHalers = 0` (OPR-007). |
| `invalid-bonus-no-item.json` | Deposit reason `applied` without its `MATCHING` item (OPR-017.3). |
| `invalid-carry-no-compounding.json` | Same as `valid-active-carry-two-cycles`, but the second `carryAfter` (200 000) ignores the 7 halers of interest already in the base (TIM-022 point 4). |

---
status: accepted
date: 2026-12-21
---

# The project is named My First Bank; `drb` identifiers became `mfb`

The project's primary name is now the English **My First Bank**;
*Dětská Rodičovská Banka* remains its official Czech name for the Czech UI
and Czech texts. At the same moment, before any implementation or data
exists, every `drb` identifier was renamed to `mfb`: the repository slug
(`rodicovska-banka` → `my-first-bank`), the backup schema file and `$id`
segment, and the backup/diagnostic format values (`drb-backup` →
`mfb-backup`, `drb-diagnostic` → `mfb-diagnostic`). Structure and
`formatVersion = 1` did not change. This is the one deliberate exception to
"the translation changes no semantics": only identifiers changed, and the
rename is only cheap now, before the format has any compatibility surface.

## Considered Options

- *Parental Pocket Bank* / *Children's Allowance Bank* — rejected: purely
  descriptive, corporate, nothing to remember.
- *Bank of Mum and Dad* — rejected: an idiom English speakers get
  instantly, but tied to the Mum/Mom spelling choice and to lending
  money to adult children rather than teaching a child a parents-run bank.
- *Pocket Bank* / *PiggyBank* — rejected: loses the parents-run-a-bank
  idea (and in PiggyBank's case the interest/envelope mechanics).
- Keeping `drb` identifiers — rejected: opaque Czech initials in an
  otherwise English project, and renaming later would break backup
  compatibility for no benefit.

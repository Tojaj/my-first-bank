# Post-MVP ideas (web)

Not part of the MVP and not a contract. Each needs a separate decision and a specification change before implementation. Moved out of the normative specification on 2026-12-21 to keep the MVP small.

## Child motivation

- **Goal celebration:** a one-time banner on the envelope detail when the goal is first reached (needs a per-envelope "celebrated" display marker). OPR-023 stays informational.
- **"What if I had not withdrawn":** on the withdrawal summary, an estimate of interest lost over 10 weeks using the TIM-022 function without matching.
- **Streak and patience badge:** whole weeks without a withdrawal or balance-reducing correction (transfers out interrupt, transfers in do not), badges at 4 / 8 / 12 weeks, derived from history on display.
- **Simulator with matching:** an optional switch "Including matching until exhaustion (estimate)" using the active rule up to its remaining budget; always labelled a non-binding estimate.

## Parent convenience

- **Pocket money for several children:** a wizard with one preview that saves N separate `PARENT_BONUS` operations, each with its own id and confirmation (a UI grouping only, never an atomic batch).
- **Delayed withdrawal:** an envelope switch (default off) that records the intention and pays out after 24/48/72 h on a second confirmation.
- **Backup reminder:** a non-blocking banner after N operations without an export. Cheapest design: store `last_export_sequence` and compare it with the ledger head; no counter table.

## Trust and sharing

- **Password-encrypted export** (password never in the backup, Argon2id + AES).
- **"Only this child" mode** for a device shared by siblings (filters the child view).
- **PDF savings report card** for printing (metrics + chart, offline).

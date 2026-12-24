# My First Bank

My First Bank is a parent-operated simulated family bank in which a parent manually records a child's physical cash movements and the app applies weekly interest and optional parent matching. It separates each child's money into named savings-goal **envelopes** under an immutable **ledger**.

## Language

### Profiles and envelopes

**Family bank**:
The one shared banking context for all **child profiles**, **envelopes**, settlement rules and controls in an installation; profiles share the **bank zone** and settlement calendar while keeping separate **balances**
_CS_: rodinná banka
_Avoid_: tenant, workspace, single-child account

**Parent account**:
A parent's login account for operating the **family bank**, with equal rights for all such accounts in the MVP; **child profiles** are not login accounts and parent credentials are never carried in a **backup bundle**
_CS_: rodičovský účet
_Avoid_: administrator role with elevated rights, child login, účet dítěte

**Child profile**:
A child's enduring identity within the **family bank**, owning one or more **envelopes** (always exactly one **default envelope**) and lifetime **metrics** across all of them, including archived ones
_CS_: profil dítěte
_Avoid_: child account, child user, dětský účet, přihlášení dítěte

**Account**:
Two canonical senses: a **parent account** is a login account (never a child); the legacy phrase "child account" in Part I (FR2.3/FR2.4) means the consolidated totals of a **child profile** across its **envelopes** — it is not a separate entity, and loose uses ("account status", "manipulate the account") mean the child's envelopes and balances collectively; "account metrics" in the FR2.4/FR2.6/FR7.4 headings is the proper name of those consolidated **metrics**
_CS_: účet, konto
_Avoid_: child account as an entity, dětský účet

**Envelope**:
A child's named savings goal or container for money, with its own **balance**, its lifetime **metrics**, an optional **target amount** and description; a **child deposit** is allocated to envelopes and a **transfer** moves money between envelopes of the same child
_CS_: obálka
_Avoid_: purse, wallet, category, account

**Default envelope**:
The single protected **envelope** automatically created with each **child profile** (initially named "Savings", cs: "Spoření") that receives the unallocated remainder of a split **child deposit**; it can be renamed but cannot be archived or deleted on its own, and its role is fixed by identity rather than by name
_CS_: výchozí obálka
_Avoid_: savings category, default account, an envelope found by the name "Spoření"

**Target amount**:
An envelope's optional positive savings goal against which progress is shown; reaching or exceeding it changes only goal-fulfilled information and does not cap the **balance**, block money movements, or end a **matching rule**
_CS_: cílová částka
_Avoid_: limit, maximum balance, zero as the absence of a goal, nulový cíl obálky

**Archived envelope**:
A non-default **envelope** reversibly taken out of use only at zero **balance**; it keeps its identity, history, **metrics** and settings, is read-only and excluded from new operations and interest cycles, and archiving finally ends its active **matching rule**
_CS_: archivovaná obálka
_Avoid_: deleted envelope, smazaná obálka

**Archived profile**:
A **child profile** reversibly made read-only, together with all its **envelopes**, only when the child's total **balance** over all envelopes including archived ones is zero; restoring the profile preserves each envelope's own archived state and does not revive ended **matching rules**
_CS_: archivovaný profil
_Avoid_: deleted child, deleted profile, smazaný profil

**Archive**:
Three senses, kept apart by context: (1) the life-cycle state of an **archived envelope** or **archived profile** (the verb *archive* is the OPR-024–027 action, reversible and only at zero balance); (2) the UI Archive section listing archived envelopes and profiles read-only (§7); (3) in SPR-025/SCH reading contexts, the ZIP file itself — the canonical noun remains **backup bundle**
_CS_: archiv
_Avoid_: deleted, backup bundle as a life-cycle state, archivace as deletion

### Operations and money

**Ledger**:
The immutable, authoritative record of posted financial **items** from which each **envelope balance** and **metrics** are computed as sums; balances and metrics are not stored (DAT-001 pt. 4)
_CS_: ledger
_Avoid_: database, account statement, mutable transaction history

**Operation**:
One indivisible posted financial act with a stable identity and canonical ledger order, containing one or more **items** that succeed or fail together — for example a split **child deposit** with any resulting **matching rule** bonus items, or a two-sided **transfer**
_CS_: operace
_Avoid_: transaction, batch, transakce

**Item**:
One posted **ledger** entry belonging to exactly one **operation** and tied to one child and one **envelope** under the name that envelope had when posted, carrying a type and a signed **balance** change
_CS_: položka
_Avoid_: transaction, operace as a single entry, transakce

**Transaction**:
In normative text, a database transaction: the atomic scope in which a whole **operation**, cycle completion, control action or ordinary change is stored in one step (DAT-016, `transaction.atomic()`); the word appears in the domain-act sense only in the legacy Part I bridge note ("transaction = operation (or its item)") and the §3.3 heading — canonical terms are **operation** for the domain act and **item** for the ledger entry
_CS_: transakce
_Avoid_: operation, item (as synonyms for the database scope), transakce as a domain act

**Balance**:
The sum of all recorded **balance** changes for an **envelope** — and, for a child, the sum over that child's envelopes — starting at zero for a new envelope and never allowed to go negative
_CS_: zůstatek
_Avoid_: metric, balance computed from metrics, metrika zůstatku

**Metric**:
One of the four lifetime informational totals tracked for each **envelope** and consolidated for each child — own deposits, bonuses, interest earned and withdrawals — derived from the **ledger** to explain the **balance** through the control identity, never negative and never used as the source for posting operations
_CS_: hlavní metrika
_Avoid_: source of truth, balance, counter of movements, zdroj pravdy, počítadlo pohybů

**Correction**:
A newly posted CORRECTION **item** that, at the current moment, changes an **envelope balance** by a signed amount and optionally affects one **metric** category — in the same direction for own deposits, bonuses or interest earned, in the opposite direction for withdrawals, or not at all as an unclassified correction; the original item is never edited or deleted, and no automatic **matching rule** or interest recalculation follows; in the data it is distinguished from a **reclassification** by carrying `correctionCategory` (including `none`) instead of `reclassificationDetail` — exactly one of the two fields, and the balance change is zero only for a reclassification
_CS_: korekce
_Avoid_: editing the original item, reversal of the whole operation, storno operace, úprava původní položky

**Child deposit**:
The child's own cash handed to the parent and recorded by the parent as one positive total, split into per-**envelope** allocations (repeated allocations to one envelope merged, any remainder to the **default envelope**); each positive final allocation posts as a CHILD_DEPOSIT **item** and is separately assessed for a **matching rule** bonus; a per-envelope allocation is one positive final amount posting one CHILD_DEPOSIT **item** — it is not the whole deposit **operation**
_CS_: vlastní vklad dítěte
_Avoid_: parent bonus, income, negative withdrawal, rodičovský bonus

**Parent bonus**:
A one-off amount the parent adds to exactly one chosen **envelope**, posted as a PARENT_BONUS **item** that raises that envelope's **balance** and bonuses **metric**; it never triggers a **matching rule** or draws on a **matching budget**
_CS_: jednorázový rodičovský bonus
_Avoid_: matching bonus, split bonus across envelopes, matchingový bonus

**Withdrawal**:
A positive amount paid out from exactly one **envelope**, recorded by the parent as a WITHDRAWAL **item** reducing the **balance** and increasing the withdrawals **metric**; it is rejected whole if it exceeds the available **balance** and carries no automatic sanction
_CS_: výběr
_Avoid_: transfer out, negative child deposit, loan repayment, záporný vklad

**Transfer**:
Movement of money between two **envelopes** of the same child, posted as one **operation** with two TRANSFER items of equal size and opposite signs; it affects only the net internal-transfers **metric** of the two envelopes, is neither a deposit nor a withdrawal, and never triggers a **matching rule**
_CS_: převod mezi obálkami
_Avoid_: simultaneous deposit and withdrawal, external payment, vklad a výběr zároveň

**Simulator**:
A non-binding calculation for one modeled **envelope** — from a starting **balance**, an assumed weekly deposit and an **interest rate** — that estimates weeks to a goal or the amount after a stated number of weeks using the same weekly-interest calculation as real **settlement**; its core form excludes **matching rule** effects and it writes no **ledger** data
_CS_: simulátor budoucnosti
_Avoid_: guarantee of a future balance, savings plan, záruka budoucího zůstatku, plán spoření

### Interest, cycles and time

**Interest rate**:
The percentage applied to an envelope's whole current **balance** at each weekly **settlement**, quoted in one bank-wide period (week, month or year, chosen once at setup; month and year rates are converted to a weekly share), taken from the global rate unless the envelope has its own individual rate; both are stored exactly in units of 0.01 percentage point (maximum equal to 100% per week), and an individual 0% is a real rate, not inheritance of the global rate
_CS_: úroková sazba
_Avoid_: annual rate, inherited zero rate, roční sazba, zděděná nulová sazba

**Interest**:
The amount credited to an **envelope** for one **completed cycle** by applying its **interest rate** to its **balance** at that cycle, paid in whole halers with the unpaid sub-haler remainder carried per envelope to the next cycle (TIM-022 pt. 4); a positive result posts as an INTEREST **item** and compounds into later cycles, while a zero result posts no item
_CS_: úrok
_Avoid_: the interest-earned metric itself, any balance growth, metrika „získané úroky"

**Cycle**:
One weekly settlement occurrence identified by `cycleId` and its planned instant `scheduledFor` — due, future, or already completed; bare "cycle" means the occurrence, while its permanent record after processing is the **completed cycle** (TIM-002–004, TIM-017)
_CS_: cyklus
_Avoid_: completed cycle as the bare word, calendar week, kalendářní týden

**Completed cycle**:
One weekly settlement period preserved as its own permanent record (identity, planned time, actual processing time and completion) together atomically with any INTEREST **items** and per-envelope breakdown rows — or with no financial **operation** at all when every result is zero
_CS_: dokončený cyklus
_Avoid_: interest operation, calendar week, operace úroku, kalendářní týden

**Settlement**:
The processing of every due, not-yet-**completed cycle** in scheduled order under the rules that were due, performed before any new **operation** or ordinary change and with each cycle completed separately so interest compounds week to week; catching up missed weeks is this same settlement applied to several due cycles
_CS_: zúčtování
_Avoid_: server tick as the source of cycles, payment run, serverový tick, doúčtování as a separate kind of act

**Tick**:
The platform trigger that invokes **settlement** through the shared domain path — the web server tick (TIM-021) or, in the Android archive, the worker/on-open/start trigger; a tick run has no identity, records or ledger effects of its own and is never the source of cycles
_CS_: tick
_Avoid_: settlement, interest run, serverový tick as a separate act

**Schedule**:
The settlement settings triple — settlement day, local time and **bank zone** — stored as current configuration without revisions; a "schedule change" is a real change of that triple and recomputes the **plan** (TIM-009, TIM-017); re-saving unchanged settings or changing only the **interest rate** is not a schedule change
_CS_: rozvrh
_Avoid_: plan, interest rate, rozvrh as the stored next cycle

**Plan**:
The permanently stored nearest still-incomplete cycle (`nextCycle`) — its identity, requested local date and time and concrete `scheduledFor` with zone and offset (TIM-017); it advances atomically with cycle completion and is recomputed atomically on a schedule change, and a calendar preview is not the plan
_CS_: plán
_Avoid_: schedule, preview, upcoming cycles in general, plán spoření

**Bank zone**:
The family's single stored IANA time-zone identifier, shared by all **child profiles** and **envelopes**, by which settlement day and local time (including daylight-saving shifts) are evaluated; only an explicit parent change alters it, never a server or device zone change or travel
_CS_: bankovní časová zóna
_Avoid_: server zone, browser or device zone, fixed UTC offset, systémová časová zóna serveru, pevný posun vůči UTC

**Protective boundary**:
The latest scheduled time of any **completed cycle** in the bank's current data set, zero-result cycles included, which every later **settlement** must strictly exceed (TIM-010 pt. 2); a clock set back, a schedule change, changing the **bank zone** or adding an **envelope** never moves it backward
_CS_: ochranná hranice zúčtování
_Avoid_: the last INTEREST item, current server time, poslední úroková položka

### Matching

**Matching rule**:
A per-**envelope** rule (at most one active at a time) under which the parent adds a bonus in proportion to the child's own allocation in a **child deposit**, with optional end date, minimum allocation and **matching budget**; once ended — by expiry, exhaustion, manual switching off or archiving — it cannot be paused, edited or revived, though an active rule's parameters can be edited keeping the same identity and drawdown
_CS_: matchingové pravidlo
_Avoid_: one-off parent bonus, pause and resume, unlabeled multiplier, pauza pravidla, „2×"

**Matching coefficient**:
The parent contribution owed per one unit of the child's own deposit allocation — 1.00 meaning the parent adds the same amount as the child, so the total increase before any budget cap is the deposit plus that contribution; shorthand such as "2×" must never stand alone because it hides which side the multiplier counts; "1:1" is permitted shorthand only for coefficient 1.00 — the parent adds the same amount as the child — and never as a total-multiple label, and a bare "2×" must not appear as a label anywhere (OPR-011 pts. 3–4)
_CS_: koeficient matchingu
_Avoid_: total multiplier, deposit multiplier, celkový násobek vkladu, samotné „2×"

**Matching budget**:
An optional finite cap on the total actual bonuses payable under one specific **matching rule**, reduced only by bonuses actually credited as MATCHING **items** and finally ending the rule when fully drawn; the explicit uncapped state has no numeric remainder and is distinct from the bonuses **metric** — the bonuses metric is a lifetime aggregate of MATCHING and PARENT_BONUS **items** (with corrections) per **envelope** and child, whereas drawdown under one rule is the sum of that rule's actually credited MATCHING items only and is unaffected by corrections to the metric
_CS_: rozpočet matchingu
_Avoid_: bonuses metric as the budget, envelope balance limit, metrika bonusů jako rozpočet, limit zůstatku obálky

**Matching outcome**:
The `matchingReason` (such as applied, capped, belowMinimum, expired) stored with `matchingId` on the CHILD_DEPOSIT **item** of a positive own allocation into an **envelope** that had a **matching rule**, determined from the rule at execution; a positive bonus is exactly one linked MATCHING **item** (OPR-017). There is no separate evaluation record
_CS_: výsledek matchingu
_Avoid_: free-text note, recalculation under today's rules, a separate operation, komentář, přepočet podle dnešních pravidel, dobové vyhodnocení

### Backup and schema

**Backup bundle**:
The single unencrypted ZIP — a data file plus a manifest carrying the format version and the SHA-256 of the data file — holding one consistent snapshot of the bank's complete portable domain history (**operations**, **items**, profiles, envelopes, rules and cycles, without balances, request history or parent credentials) that is validated separately before an import replaces the whole **family bank**, never merged or partly imported; the word backup otherwise has two further senses: the pre-import snapshot is a plain copy of the SQLite database file taken automatically on the server before a replacement, latest three kept (SPR-001 pt. 4); a Pi host-level backup is operator infrastructure outside the project (SPR-011 pt. 6), never handled by the application
_CS_: záloha
_Avoid_: database copy, SQLite snapshot, partial import, kopie databáze, částečný import

**Restore**:
Replacing the whole **family bank** by importing a **backup bundle** after full validation and a server snapshot (SPR-001); the operator's replacement of the database file from a snapshot or host backup is an operator restore outside the application. Balances are never "rebuilt": they are always computed from the **ledger**
_CS_: obnova
_Avoid_: merge, partial import, repair of history, sloučení, částečný import

**Request token**:
The signed one-time token a write form carries (TIM-018): its UUID becomes the `operationId` of a financial **operation** or the key of a stored result in the local `request_results` table; repeating it returns the original result, and import or bank deletion invalidates all earlier tokens. It is not portable and not history
_CS_: token požadavku
_Avoid_: control history, audit log, request queue, řídicí historie, fronta požadavků

**Not activated / activated bank**:
Two situations: before first setup the installation holds no domain bank data at all — no calendar, profiles, envelopes, history, cycles or matchings (a server login account or a merely initialized database do not count) and there is nothing to export, though a backup may be imported instead of first setup; once the first complete configuration is atomically saved (SPR-030) the bank is *activated*, and may legitimately have zero child profiles (SPR-029 pt. 3). There is no portable "not activated" backup (SPR-023 removed)
_CS_: neaktivovaná a aktivovaná banka
_Avoid_: empty installation as a backup source, zero children as not activated

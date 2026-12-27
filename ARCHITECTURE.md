# Architecture

Mental model for contributors and agents. The specification in `web-spec/` decides every domain
rule; this file only explains how the code is organized and which invariants keep it correct.
Update it in the same PR as the change it describes.

## Overview

My First Bank is a Django monolith in one container, one worker process, on a Raspberry Pi 5
(NFR1.1, TIM-021). Data lives in one SQLite file on a volume (NFR2.1). The browser talks to it
over the home LAN or a VPN only (NFR1.2). Pages are server-rendered templates with HTMX; there is
no JS build. One household, one bank; children are profiles, not accounts.

## Invariants

1. **The domain core is plain Python.** `app/domain/` imports no Django and does no I/O.
   `import-linter` fails the build otherwise (`app/pyproject.toml`).
2. **Time is injected.** Domain code reads time only through `domain.clock.Clock` (TIM-010).
   A test scans `domain/` for direct `time`/`datetime` calls.
3. **One write path.** Every domain write, from a web request or the tick, goes through
   `DomainWriteGateway`, serialized in the single process (DAT-017). Each atomic range is one
   `transaction.atomic()` (DAT-016).
4. **No stored balances.** Balances and metrics are `SUM` queries over immutable ledger items
   (DAT-001, DAT-002, DAT-016).
5. **Writes are idempotent.** One signed one-time request token per form (TIM-018); interest
   cycles use the deterministic `cycleId` (TIM-017).
6. **Unverified means read-only.** `app_state.isReady` is false until the startup check passes;
   an inconsistent ledger stays read-only (DAT-012, DAT-014, DAT-017).
7. **Secrets come from the environment**, never from the repo or image (`MFB_SECRET_KEY`).

## Components and trust

```mermaid
flowchart LR
    B[Browser on LAN/VPN] -->|HTTP| W[web: views, forms, templates]
    W --> D[domain services]
    T[tick: about every minute] --> D
    D --> G[DomainWriteGateway]
    G --> P[persistence: models, migrations]
    P --> S[(SQLite on volume)]
    D -.-> C[Clock]
```

- `web/` only parses input and calls domain services; it never touches models directly.
- `domain/` holds rules, formulas and the `Clock`. It is the only place money and time logic lives.
- `persistence/` owns models and the gateway; it must not import `web`.
- SQLite runs in WAL mode with foreign keys on, and transactions start with `BEGIN IMMEDIATE`
  (DAT-016). `app_state`, `request_results` and `parent_accounts` are local to the server: not part
  of the ledger or of an export (DAT-017, SPR-011).
- `ParentAccount` is Django's user model ([ADR 0006](docs/adr/0006-own-parent-account-model-on-abstractbaseuser.md)).
  Its row also counts failed sign-ins and holds the lock. Passwords are stored only as Argon2id
  hashes; the database refuses anything else. Django's permission and group tables exist, unused.
- `ParentAccounts` (`persistence/accounts.py`, built in `mfb/services.py`) is the only code that
  checks or sets a password: sign-in, return to write mode, password change and operator reset. It
  commits every failure before it reports it. Accounts are not bank data, so it bypasses the gateway
  and works while the bank is not ready.
- Every view needs a signed-in parent unless it is marked `login_not_required`. `web/session.py` starts
  a session and stores its instants from the application clock; `web/middleware.py` ends it after 90
  days. The 30 days without a request are Django's session expiry, on the system clock.
- Every request other than GET, HEAD and OPTIONS needs write mode (`WriteModeGuard` in
  `web/middleware.py`) unless its view is marked `allowed_in_child_view`. A refused request does
  nothing: the browser goes to `/unlock` and then to the page at the refused path, so every form
  needs a GET page at its own path. A view ends a successful write with `saved()`, which restarts the
  15 minutes. `fresh_password_required` marks views that need a password at most 5 minutes old.
- A page open in write mode asks for its header (`/header`) when write mode should end, so that it
  does not look unlocked any longer. This is the only request with a session that does not renew it.
- Pages load only the static files of `web/static/web/`; WhiteNoise serves them before anything reads a
  session, and `collectstatic` runs when the image is built. The content policy (`SECURE_CSP`) blocks
  inline styles and scripts. HTMX is a vendored file with its version and SHA-256 beside it. It only
  reads, on pages that also work without JavaScript; every write is an ordinary form. `htmx_redirects`
  in `web/middleware.py` makes the whole page follow a redirect, such as the one to the sign-in page.
- Pages read the bank only through `BankOverview` (`persistence/overview.py`, shared as
  `services.overview`). It never writes and opens no transaction, so a page does not wait for a write.
  `settles_due_interest` in `web/decorators.py` marks every page of the bank: if the next cycle is due,
  the gateway settles it before the page is read (TIM-002). That is the only change of data by a GET;
  `tests/e2e/test_access.py` opens every address and compares all tables.
- `BankOverview.state()` decides the one banner above every page (section 7 point 2), in the order of
  `BankCondition`. `web/context_processors.py` gives it to all templates as `bank_state`, read only when
  a template uses it, and with it `can_change_bank`: a link to a change depends on that, not on
  `write_mode`. The pages for signing in and unlocking have no banner.
- `BankOverview.new_interest()` sums the interest after `app_state.closed_cycle_utc_ms` for a second
  banner on the pages with children and envelopes (section 7 point 3). OK moves this marker through the
  gateway, also in child view: the one write there, and not one of bank data. An import sets it to the
  last cycle in the file, a deletion clears it.
- Every public method of `BankOverview` raises `BankUnreadable` if damaged data cannot be read, and
  `UnreadableBank` in `web/middleware.py` then shows the ways to restore instead of an error 500.
- Every form that changes the bank is built with `web/changes.py`. `direct_form` saves at once (names,
  goals, captions); `confirmed_form` first shows a summary (money and rules). The server stores nothing
  between the steps: the page carries the token, the normalized values and, in hidden fields `seen_...`,
  what the parent saw, which the service compares again (OPR-029). `refusal_text` is the only place that
  turns a `DomainError` into text; an error without a text is raised. `change_form` marks the view: its
  page asks for the password before anything is typed, and if write mode ends before the form is sent,
  the guard keeps the typed values in the session (one form, 10 kB, no token) until the form is opened
  again. Nothing is then sent by itself.
- The common parts of a page are in `web/templates/web/parts/`, used through the tags of
  `web/templatetags/parts.py` and `parts/fields.html` for a form. The pages for 400 and 500 render
  without a request, so `base.html` may not depend on one.
- The look is `app.css`, with the classes of `docs/design/`; there is no build step. The tag `icon`
  shows a drawing of `parts/icons.html`, always hidden from screen readers. The fonts are in
  `static/web/fonts/` with their license. `web/looks.py` gives an envelope its color by its place in
  the list of the child, so nothing is stored and a color can change when the list does.
  `web/charts.py` computes the drawings. The menu "More" and the explanation are `popover` elements, so
  they need no script.
- Warnings and errors go to the standard error output, so to the log of the container. `mfb/logs.py`
  writes tracebacks with the text of only those errors that cannot quote data of the bank (DAT-014).
- `mfb/version.py` names the build: the version from `pyproject.toml` and the commit from `MFB_COMMIT`,
  which the published image carries. `mfb/wsgi.py` logs it at each start; the settings page shows it.
- `persistence/sessions.py` stores only a hash of each session key. `persistence/auth_backend.py` finds
  the parent of a session and checks no password, so Django's `authenticate()` always fails.
- The tick (`mfb/tick.py`) is a daemon thread of the one server process. It shares the gateway,
  built in `mfb/services.py`, and respects `isReady` (TIM-021). A second worker would run a second
  tick, so gunicorn keeps one worker, without `--preload`.
- That one process answers requests in 4 parallel threads, beside the tick and a job. State shared in
  memory therefore needs a lock, and a database read that decides about a write belongs into the same
  transaction. Each request stores its whole session at its end, so a change that a parallel request
  must not undo gives the session a new key, as `lock()` in `web/session.py` does.
- `BackgroundJobs` (`mfb/jobs.py`, built in `mfb/services.py`) runs work that is too long for a page,
  one job at a time for the whole server. Its state is only in memory: a restart forgets it (SPR-022).
- Working files are in `mfb-work/` next to the database, snapshots in `snapshots/`. The server empties
  `mfb-work/` at its start; management commands never do, because they run beside a working server.
- `persistence/bank_data.py` reads and stores the whole bank as one `BankData`; it is the only code that
  deletes ledger rows. `persistence/snapshots.py` copies the database file with SQLite's online backup
  and later deletes only files with its own names, because `MFB_DB_PATH` may share its directory with
  other files. There are two kinds, from before an import and from before an update, and the last three
  of each are kept. They are ordered by modification time, which it keeps growing even if the clock is
  set back.
- Trust boundaries and controls are in [THREAT_MODEL.md](THREAT_MODEL.md).

## Key flows

**A parent write.** Form carries a signed token, the view calls a domain service, the service
passes a plan (items to post, and matching rules that end with them) or a change to the gateway
(`domain/gateway.py`, implemented in `persistence/gateway.py`). Under one process-wide lock the
gateway:

1. reads the clock once; that time decides what is due and becomes the time of posting;
2. verifies readiness (`isReady` and a startup check passed in this process) and the token, and
   returns the stored result of a repeated request (TIM-018);
3. settles due cycles, oldest first, each in its own transaction (TIM-002):
   `persistence/settlement.py` stores the cycle with its rows, posts the interest and moves the
   next cycle; `domain/settlement.py` calculates;
4. in one new transaction repeats step 2, checks permissibility and money limits (DAT-015), and
   stores the change with its result.

**A summary before a write.** `preview` of the gateway does steps 1 to 3 without a token, lets the
caller read in a transaction and rolls that back. So a summary uses the same rules, time and balances
as the write after it, and stores nothing but interest that was due (DAT-011).

**The tick.** Every minute, at start and before each write: load the plan from the database,
settle due cycles oldest first, each in its own transaction with `cycleId` as identity, only when
`scheduledFor` is due and after the latest completed cycle (TIM-010, TIM-021). Errors are logged
and retried next tick. A bank that is not ready or whose ledger is inconsistent is logged once,
until its state changes. `MFB_TICK=0` switches the thread off, for tests.

**Startup.** `deploy/entrypoint.sh` runs the command `prepare_database` before the server starts. It
refuses a database with a migration that this version does not know, which an older image would
otherwise use without a word. If migrations are pending, it first copies the database into
`snapshots/`, named after the last applied migration, so that a container that fails and restarts for
ever replaces its own copy instead of pushing out older ones. Then it applies the Django migrations.
Any failure stops the container with the error in its log and never deletes or recreates the database
(SPR-031). Then `mfb/wsgi.py` empties `mfb-work/` and runs `persistence/startup.py` once per process: it commits
`isReady=false`, checks the ledger without changing it and, only if everything passed, settles due
cycles and then sets `isReady=true` (DAT-012, DAT-013, DAT-017). If that settlement fails, the
error is logged and `isReady` is still set: every write settles first and the tick, started last,
tries again. Damage (`inconsistent`) and a database error (`incomplete`) are logged
with IDs only; the server still starts, but writes stay blocked (DAT-014). The last result stays in
memory (`last_startup_result`), because `isReady` cannot tell the two apart; it is None while a check
runs. The tick repeats an `incomplete` check, never an `inconsistent` one. The check only holds a read
transaction, so that pages can store their sessions and show "Checking data" meanwhile.

**Export and import.** Export is a ZIP with `data.json` and `manifest.json` (SHA-256), no
credentials (SPR-007, SPR-011). Import validates the whole candidate first, asks for confirmation
with fresh password verification, snapshots the current state, then replaces all domain tables in
one transaction and replaces `tokenKey` (SPR-001, SPR-025, SPR-026, TIM-018).

`BankExports` (`mfb/exports.py`) makes the export as a background job: capture, write the ZIP under a
temporary name, read it back with `read_backup` (`persistence/backup_file.py`, every check of an
import) and compare it with the captured bank. Only then is the file offered. There is at most one
file, in `mfb-work/`. It counts as saved only after the server sent its last block and the parent
confirmed that it is on their device; then the file is deleted and only its record stays in memory
(SPR-003). The download reads the file in Python, because `sendfile` would not show where it ended.

`BankImports` (`mfb/imports.py`) does an import in two background jobs. The first checks the uploaded
file with `read_backup` and keeps it with a summary of both banks. The second, after the confirmation,
builds the summary of the current bank again, checks that the file is still the same, reads it again and
calls `replace_bank`. A bank that differs from the summary, also in something that is no operation, is
not replaced. The bank itself is not kept in memory between the jobs. Uploads go through the only
upload handler (`mfb/uploads.py`) into `mfb-work/`, because the CSRF check reads the form at every
address before a view runs; what no view took over is deleted at the end of the request. A deletion
of the bank makes `BankExports` and `BankImports` forget what they know.

The gateway does the parts that touch the bank. `capture_bank` reads it under the write lock and
settles nothing; making the file needs no lock. `replace_bank` holds the lock from the check of the
token and of the last `operationSequence` until the startup check of the new bank has settled what is
due. It works on a bank that is not ready, and a failure before the commit leaves the old bank as it
was, without the snapshot.

**Deletion of the whole bank.** `BankDeletion` (`mfb/deletion.py`) runs it as a background job, so that
it never meets an export or an import; its outcome is that of the last job. It needs the export that
was confirmed as saved, whose SHA-256 must equal the bank as it is now, or the explicit refusal.
`delete_bank` of the gateway holds the write lock and settles nothing. After its checks it first
deletes the copies (`persistence/erasure.py`: working files, snapshots, and the database that "Undo an
import" in `docs/runbook.md` puts into `before-undo/`), so that a crash never leaves copies of a bank that
seems to be gone. Then one transaction repeats the checks, deletes the bank and replaces `tokenKey`.
Last, `VACUUM` and a truncating checkpoint remove the deleted rows from the database file (SPR-032).

## Repository map

| Path | Content |
|---|---|
| `app/domain/`, `app/persistence/`, `app/web/`, `app/mfb/` | Layers above; `mfb` is settings, urls, wsgi |
| `app/tests/{unit,integration,e2e,contract,scenarios}` | Tests by layer; names carry rule IDs |
| `web-spec/` | Normative spec, JSON schema, fixtures, validator (protected path) |
| `tools/` | `spec_rule.py` prints one rule, `rule_coverage.py` lists untested rules |
| `deploy/` | Dockerfile, entrypoint (migrations), compose, env example |
| `docs/` | ADRs, development strategy, engineering environment |
| `Makefile` | The only gate interface: `make check`, `make test`, `make ci` |

Related: `docs/development-strategy.md`, `docs/engineering-environment.md`, `docs/adr/`.

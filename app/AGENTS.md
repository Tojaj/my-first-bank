# AGENTS.md (app)

Local rules for `app/`; general rules are in `../AGENTS.md`. Commands run from the repository root.

## Layering

- `domain/`: plain Python, strict pyright. No Django, no I/O, no imports of `persistence`,
  `web` or `mfb`. `import-linter` enforces this (`make check`).
- `persistence/`: Django models and repositories. Must not import `web`.
- `web/`: thin views and templates; call services, never models directly. A write is always a
  POST behind the write-mode guard, never a GET, and ends with `saved()`. The only exception:
  every page of the bank has `@settles_due_interest`, which posts due interest (TIM-002). Closing
  the banner about interest and choosing the language are POSTs too, but allowed in child view
  and without `saved()`.
  A form that changes the bank uses `web/changes.py`: `@change_form(...)` with `direct_form` or
  `confirmed_form`.
- `mfb/`: project settings and WSGI.

## Time

Read time only through an injected `domain.clock.Clock` (`now_utc_ms()` returns int UTC ms).
Tests use `FakeClock`. Never call `time.time`, `datetime.now` or similar in `domain/`.
The zone database (`zoneinfo`) may be read there: it is constant data, not the clock.

## Tests

- `tests/unit/` fast, no database; `tests/integration/` database; `tests/contract/` schema and
  fixtures; `tests/scenarios/` end-to-end domain scenarios; `tests/e2e/` the running app.
- Tests mirror source paths: `domain/clock.py` is tested in `tests/unit/test_clock.py`.
- Name tests with the rule ID: `test_tim_010_fake_clock_advance`, so `-k tim_010` finds them.
- Run one: `make test ARGS="tests/unit/test_clock.py::test_name -x -q"`. Paths in `ARGS` are
  relative to `app/`; `make` already runs inside `app/` through `uv`.
- Write the failing test first and paste its output in the PR.

## Migrations

- `tests/fixtures/databases/` holds databases as older versions left them; never edit them. A PR
  with a migration must pass on all of them (`tests/integration/test_stored_databases.py`).
- The PR after a release that changed the tables adds a directory: `tests/store_databases.py`.

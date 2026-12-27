---
status: accepted
date: 2026-12-27
---

# The UI language belongs to the device

The app speaks Czech and English. Each device (its browser) has its own
language: a new device follows what its browser asks for, and a choice made by
hand wins and is remembered there. If the browser asks for neither language,
the app is in English. We chose this because one household can share the bank
between people and devices that prefer different languages, and because the
language must already be known on the sign-in and setup pages, before there is
an account or a bank to read it from.

The language is not bank data. Anyone who can open the app may change it,
without signing in and in child view, and it is not in a backup. The exact
rules are LOC-003, LOC-005 and LOC-006 in the specification.

## Considered Options

- One setting for the whole bank — rejected: one person's choice would change
  the app for everybody, and it would add a stored value to the bank and its
  backup.
- One setting per parent account — rejected: children have no account, a shared
  tablet would change with whoever signed in last, and the sign-in page could
  not know the language.
- The language in the URL — rejected: there are no public pages to index, and
  a link sent within the family would force the sender's language.

## Consequences

- A parent chooses again on each device whose browser asks for another language,
  and after clearing the browser's data.
- English is the source text (ADR 0002), so it needs no catalog, but its strings
  are now read by users and must be good English.
- Numbers and dates have two formats. On an English page `1,000` is one thousand
  crowns; on a Czech page it stays invalid, so it is never misread.
- The currency stays Kč in both languages.

## References

- [ADR 0001](0001-english-spec-czech-ui.md) and
  [ADR 0002](0002-english-source-strings-czech-catalog.md): the earlier decision
  for a UI only in Czech, which this one replaces. The rest of both still holds.

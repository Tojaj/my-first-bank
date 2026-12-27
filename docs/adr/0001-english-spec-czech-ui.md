---
status: accepted
date: 2026-12-21
---

# English is the normative specification language; the UI language is Czech

The specification is maintained in English as the single normative source
(no parallel Czech specification is kept), while the product itself is
normatively Czech-facing: the default and — in MVP — only UI language is
Czech (`cs`). We accepted maintaining the spec in a language that is not
the product's language because the specification is the long-lived contract
for the codebase and its identifiers were already English; the Czech text
lives on as the official Czech translations of UI strings (`locale/cs`),
not as a second copy of the rules.

## Considered Options

- Czech normative spec, English code — rejected: two languages for one
  contract, permanent divergence risk across ~140k words.
- English specification and English UI — rejected: the product serves a
  Czech household (CZK, `Europe/Prague`, Czech number formatting).

## Consequences

On conflict the English web specification wins for domain rules. UI wording
quoted in the specification is given as the English source string with the
official Czech translation beside it.

## References

- [ADR 0007](0007-the-ui-language-belongs-to-the-device.md) adds English as a second UI
  language and replaces what is said here about a UI only in Czech.

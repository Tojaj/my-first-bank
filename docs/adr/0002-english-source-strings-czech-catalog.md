---
status: accepted
date: 2026-12-21
---

# English source strings with a complete Czech catalog via Django gettext

All user-visible strings are written in code as English source strings
(msgid) using Django gettext (`gettext`/`gettext_lazy` in Python and
templates), and every string ships with a complete Czech translation in
`locale/cs/LC_MESSAGES/django.po`; `.po` files are committed, `.mo` files
are compiled at build time. A missing Czech translation falls back to the
English source at runtime during development, but releasing with an
untranslated string is a defect blocked by check. MVP is fixed to Czech
(`LANGUAGE_CODE = 'cs'`, no language switcher and no language-prefixed
URLs); a switcher can be added later without touching strings because the
catalog mechanism does not change.

## Considered Options

- Czech msgids with English translations — rejected: the English fallback
  would be unreadable and source code would mix languages.
- Custom JSON/string dictionaries — rejected: reinvents plurals, contexts
  and tooling that Django gettext already provides.
- Hardcoded Czech strings — rejected: bypasses translation entirely.

## References

- [ADR 0007](0007-the-ui-language-belongs-to-the-device.md) adds English as a second UI
  language and replaces what is said here about a UI only in Czech.

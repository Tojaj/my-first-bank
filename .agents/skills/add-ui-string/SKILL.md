---
name: add-ui-string
description: Add or change a text that users see, in English and Czech, with a test.
---

# Add a user-visible string

The rules are in `AGENTS.md` and `CONTRIBUTING.md`.

1. Write the English string in good, plain words, because people read it as it is: `{% translate %}` or `{% blocktranslate %}` in templates, `gettext` or `gettext_lazy` in Python. Never use `%` or `.format()` on a lazy string at import time; use `format_lazy`.
2. Format amounts, rates and times only with the filters in `app/web/templatetags/bank.py`.
3. Run `make messages`, then translate the new entry in `app/locale/cs/LC_MESSAGES/django.po`. Take terms from `GLOSSARY.md`, address the parent formally, avoid forms that depend on gender, and fill all four plural forms.
4. Remove any `#, fuzzy` mark after checking the translation; it may be a wrong guess from another text.
5. Test the English text as usual; use the `czech` fixture where the Czech wording matters.
6. Run `make check`.

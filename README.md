# My First Bank

A self-hosted web app that teaches children saving and compound interest, run by
a parent on a home server (Raspberry Pi 5, Python/Django, SQLite).

Status: early implementation (project skeleton).
The original Android specification is archived in
[Tojaj/my-first-bank-specs](https://github.com/Tojaj/my-first-bank-specs).

## Quick start

```bash
git clone https://github.com/Tojaj/my-first-bank.git && cd my-first-bank
make setup
make check
```

Needs `uv`, `python3.13` and `pre-commit`; `make doctor` says how to install anything missing.

License: GPL-3.0.

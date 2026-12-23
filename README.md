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

## First parent account

Open the address of the server right after the installation. While there is no parent account, the
app shows a setup page that creates the first one and signs you in. The page then closes for good;
add the other parent from the home page.

Without a setup code, the first person to open the page gets the account. If others can reach the
server before you, set `MFB_SETUP_CODE` in `deploy/.env` before the first start
([`deploy/env.example`](deploy/env.example) has a command that makes one), and the page asks for it.

## Forgotten password

The app itself cannot recover a password. Whoever runs the server sets a new one, while the app
is running, from the `deploy/` directory:

```bash
podman compose exec web python manage.py changepassword NAME
```

`NAME` is the sign-in name; for an unknown one the command lists those that exist. It asks for the
new password twice, also unlocks the account, and changes nothing in the bank. With Docker, use
`docker compose` instead.

License: GPL-3.0.

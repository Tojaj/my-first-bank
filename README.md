# My First Bank

A self-hosted web app that teaches children saving and compound interest, run by
a parent on a home server (Raspberry Pi 5, Python/Django, SQLite).

Status: early implementation (project skeleton).

<img src="docs/images/child-page.png" width="390" alt="The page of a child in Czech: the total balance and two envelopes, one with a goal.">

The original Android specification is archived in
[Tojaj/my-first-bank-specs](https://github.com/Tojaj/my-first-bank-specs).

For parents who use the bank: [a short guide in Czech](docs/pruvodce.md).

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

## Set up the bank

After the first account, the app asks for the interest rate and for the day, time and time zone of
the weekly interest. It offers the zone from `TZ` in `deploy/.env`. Nothing is saved before you
confirm the summary, and until then you can restore a backup instead.

## Forgotten password

The app itself cannot recover a password. Whoever runs the server sets a new one, while the app
is running, from the `deploy/` directory:

```bash
podman compose exec web python manage.py changepassword NAME
```

`NAME` is the sign-in name; for an unknown one the command lists those that exist. It asks for the
new password twice, also unlocks the account, and changes nothing in the bank. With Docker, use
`docker compose` instead.

## Moving to another server

A backup holds the whole bank, but no parent accounts or passwords. To move the bank, or to return to
an earlier backup:

1. On the old server, open "Back up the bank" and download the file. Then stop the old server: two
   servers with the same bank would each go their own way, and nothing can merge them again.
2. On the new server, create the first parent account (see above).
3. Open "Restore the bank from a backup" there and choose the file. The app checks it and shows what
   is in it and what it would replace. Nothing changes before you confirm.

Interest for weeks that passed since the backup is added right after the import. A backup from a newer
version of the app needs that version on the new server too.

## Undo an import

An import replaces the whole bank. Just before that, the server copies its database file into
`snapshots/` beside it and keeps the last three copies. If the import was a mistake, whoever runs the
server puts a copy back, from the `deploy/` directory. The time in the name is UTC.

```bash
podman compose exec web ls -l /data/snapshots
podman compose stop
podman compose run --rm --entrypoint sh web -euc '
  mkdir /data/before-undo
  mv /data/db.sqlite3* /data/before-undo/
  cp "/data/snapshots/$1" /data/db.sqlite3' sh NAME
podman compose up -d
```

`NAME` is the chosen file, such as `before-import-20261223T152550Z.sqlite3`. Everything since that
time is lost, not only the import: passwords, parent accounts and sign-ins also return to that time.
A copy is no backup against the loss of the server, because it is on the same disk.

The replaced database, with its `-wal` and `-shm` files, is then in `/data/before-undo`. Delete that
directory once the bank is as you want it: it holds the whole bank, and the commands stop if it exists
already. Deleting the entire bank in the app deletes these files and all copies in `snapshots/` too.
With Docker, use `docker compose` instead.

License: GPL-3.0.

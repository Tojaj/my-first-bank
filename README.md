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

## Run it on a server

The server needs two files, [`deploy/compose.yaml`](deploy/compose.yaml) and `.env`, a filled-in
copy of [`deploy/env.example`](deploy/env.example). `MFB_IMAGE` in `.env` names the image to run.
From their directory:

```bash
podman compose up -d
```

The bank is in the volume `mfb-data`, wherever the two files are. With Docker, use `docker compose`.

No image is published yet, so build it from a clone: set `MFB_IMAGE=mfb:local` in `deploy/.env`
and run this in `deploy/`:

```bash
podman compose -f compose.yaml -f compose.build.yaml up -d --build
```

### Move the bank of an older installation

Older versions of `compose.yaml` kept the bank in a volume named after the directory, usually
`deploy_mfb-data` (`podman volume ls` shows it). The current file starts with an empty volume until
you move the data, once. These commands are for Podman:

1. Before you update the clone, stop the app in `deploy/`: `podman compose down` (never with `-v`,
   which deletes the bank).
2. Update the clone and set `MFB_IMAGE=mfb:local` in `deploy/.env`.
3. Copy the volume. Run this before the first start of the new file, after checking the old name
   with `podman volume ls` (a wrong name leaves an empty `mfb-data` behind):

   ```bash
   podman volume create mfb-data &&
     podman volume export deploy_mfb-data | podman volume import mfb-data -
   ```

   If the first command says that the volume exists, nothing is copied: the new file has run already.

4. Start the app with the build command above and look at the bank.
5. Only when everything is there, remove the old copy: `podman volume rm deploy_mfb-data`.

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

## Copy the database off the server

A backup from the app is made only when a parent thinks of it, and the copies in `snapshots/` are on
the same disk as the bank. Whoever runs the server should also copy the database to another machine
regularly. Do not copy `db.sqlite3` with `cp` while the app runs: the newest changes are in a second
file, and the copy can be broken. This command makes a consistent, checked copy while the app runs,
from the `deploy/` directory:

```bash
umask 077
podman compose exec -T web /srv/backup.sh > mfb.sqlite3.new && mv mfb.sqlite3.new mfb.sqlite3
```

The command writes to a temporary name and renames it only after success, so a failed run keeps the
previous copy. **The file is not encrypted** and contains all names and amounts and the password
hashes of the parents; `umask 077` lets only you read it. With Docker, use `docker compose` instead.
The app does not schedule, send or encrypt these copies, and "Delete the whole bank" does not reach
them.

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

# Runbook for the server

For the person who runs My First Bank on a home server, such as a Raspberry Pi 5. The commands use
rootless Podman; `docker compose` works too in place of `podman compose`.

Run the commands on the server, as the user who owns the container, in the directory `~/mfb`, unless
a step says otherwise. The bank is in the volume `mfb-data`, not in that directory.

- [Install](#install)
- [Update](#update)
- [Go back to the previous version](#go-back-to-the-previous-version)
- [Back up](#back-up)
- [Put a copy of the database in place](#put-a-copy-of-the-database-in-place)
- [Undo an import](#undo-an-import)
- [Move to another server](#move-to-another-server)
- [Forgotten password](#forgotten-password)
- [Remove a parent account](#remove-a-parent-account)
- [If it does not start](#if-it-does-not-start)
- [Look inside and troubleshoot](#look-inside-and-troubleshoot)
- [Move a trial installation from a clone](#move-a-trial-installation-from-a-clone)

**Never run `podman compose down -v`, `podman volume rm mfb-data`, `podman volume prune`,
`podman system prune --volumes` or `podman system reset`.** Each of them can delete the bank.
`podman compose down` without `-v` is safe.

## What you provide

- A correct clock, set from the network (NTP). Interest depends on it. On a Raspberry Pi,
  `timedatectl` should say `System clock synchronized: yes`.
- Access only from your home network or a VPN. The app speaks plain HTTP: never open it to the
  internet.
- A copy of the database on another machine, see [Back up](#back-up).
- Podman with a compose provider (`podman-compose`, or Docker with its compose plugin), and `curl`.

## Install

You need no clone and build nothing. The app runs on 64-bit x86 and ARM.

### With one command

```bash
curl -fsSL https://github.com/Tojaj/my-first-bank/releases/latest/download/install.sh | sh
```

It asks who may open the app, the whole home network or only this computer, and with rootless Podman
also whether to start the app after a reboot. Then it writes `~/mfb/compose.yaml` and `~/mfb/.env`,
starts the app, and prints its address and the setup code. `~/mfb/INSTALLED.txt` says what was set up,
how to turn off the start after a reboot, and how to uninstall the app. The script stops rather than overwrite settings or a bank, and after an error you can run it again.

To read the script first:

```bash
curl -fsSLO https://github.com/Tojaj/my-first-bank/releases/latest/download/install.sh
less install.sh
sh install.sh
```

`--network` or `--local` answers the first question in advance, `--autostart` or
`--no-autostart` the second one, and `--port 8080` uses another port. After
a pipe, options need `sh -s --`, as in `| sh -s -- --local`.

Then continue with step 6 below.

### By hand

1. Open the [releases](https://github.com/Tojaj/my-first-bank/releases) and read the latest one.
2. Download its two files. Put its number, such as `1.0.0`, in place of `X.Y.Z`:

   ```bash
   mkdir -p ~/mfb && cd ~/mfb
   V=X.Y.Z
   curl -fsSLO https://raw.githubusercontent.com/Tojaj/my-first-bank/v$V/deploy/compose.yaml
   curl -fsSLO https://raw.githubusercontent.com/Tojaj/my-first-bank/v$V/deploy/env.example
   [ -e .env ] || (umask 077 && cp env.example .env)
   chmod 600 .env
   ```

3. Fill in `.env` with an editor:
   - `MFB_IMAGE`: copy the whole line from the text of the release.
   - `MFB_SECRET_KEY` and `MFB_SETUP_CODE`: two random values; the file has the commands that
     make them.
   - `MFB_BIND`: `0.0.0.0`, so that phones in your home network reach the app. With `127.0.0.1`
     only the server itself does.
   - `MFB_ALLOWED_HOSTS`: every name or address of the server that you type in the browser on other
     devices, for example `bank.example,192.0.2.10`. `localhost` and `127.0.0.1` always work.
   - `TZ`: your time zone.

4. Keep the container running after you log out, then start it:

   ```bash
   loginctl enable-linger $USER   # with sudo, if it is refused
   podman compose up -d
   ```

5. Check it. The status turns to `healthy` within a minute, the second command prints `ok`, and the
   third the version:

   ```bash
   podman compose ps
   curl -fsS -H 'Host: localhost' http://127.0.0.1:8000/healthz; echo
   podman compose logs web 2>&1 | grep 'My First Bank'
   ```

6. Open `http://bank.example:8000` (your name or address) in a browser. Create the first parent
   account with the setup code, then set up the bank. Add the other parent
   in the settings: **Settings** (Nastavení), then **Add another parent** (Přidat dalšího rodiče).
   The app is in English and Czech. Each device chooses its language on the sign-in page or in the
   settings.
7. Set up the regular copy, see [Back up](#back-up).

Keep your settings in `.env`, not in `compose.yaml`: an update replaces `compose.yaml`.

Podman starts no container after a reboot by itself. Rootless Podman needs `restart: always` on the
container, which `compose.yaml` has, linger from step 4, and this service, which starts all your
containers with `restart: always`:

```bash
systemctl --user enable podman-restart.service
```

A unit of your own works too, see
[the restart policy in the Podman documentation](https://docs.podman.io/en/latest/markdown/podman-run.1.html#restart-policy).

## Update

### With one command

Run the command of the installation again, also if you installed by hand:

```bash
curl -fsSL https://github.com/Tojaj/my-first-bank/releases/latest/download/install.sh | sh
```

It finds the installed version in `.env` and asks before it updates. Then it copies the database to
`~/mfb/before-update.sqlite3`, keeps the old files as `compose.yaml.old` and `.env.old`, and starts
the new version. In `.env` it changes only `MFB_IMAGE` and adds variables that are new. It stops
before any change if you edited `compose.yaml`. After an error you can run it again.
`| sh -s -- --update` updates without asking.

The copy is on the same disk and is replaced by the next update, so
[copy the database to another machine](#back-up) first. Deleting the bank in the app does not
delete this copy.

### By hand

1. Read the text of the new [release](https://github.com/Tojaj/my-first-bank/releases). It says
   whether the database changes. A new first number (`X.0.0`) means that you must do something by
   hand: the text says what.
2. Copy the database to another machine, see [Back up](#back-up).
3. Keep the old files, then download the new `compose.yaml` and `env.example`. Put the new number in
   place of `X.Y.Z`. Copy the old files only once per update: a repeat after step 4 overwrites
   `.env.old` with the new line. (The old line is also in the text of the previous release.)

   ```bash
   cd ~/mfb
   cp compose.yaml compose.yaml.old && cp .env .env.old
   V=X.Y.Z
   curl -fsSLO https://raw.githubusercontent.com/Tojaj/my-first-bank/v$V/deploy/compose.yaml
   curl -fsSLO https://raw.githubusercontent.com/Tojaj/my-first-bank/v$V/deploy/env.example
   ```

4. In `.env`, replace the line `MFB_IMAGE=` with the one from the release. Add variables that are
   new in `env.example`, if the release mentions any.
5. Optional: on a computer with the GitHub CLI (`gh`) signed in, check that the image was built by
   this repository. Use the part of the line that starts with `sha256:`:

   ```bash
   gh attestation verify oci://ghcr.io/tojaj/my-first-bank@sha256:DIGEST \
     --repo Tojaj/my-first-bank \
     --signer-workflow Tojaj/my-first-bank/.github/workflows/image.yaml
   ```

6. Download the image, then start the new version:

   ```bash
   podman compose pull
   podman compose down
   podman compose up -d
   ```

7. Check it as in step 5 of [Install](#install). The version at the bottom of the settings page is
   the new one.

If the new version changes the database, it first copies the old one to
`snapshots/before-update-from-....sqlite3` inside the volume and says so in the log.

## Go back to the previous version

Look in the text of the release that you installed. If you skipped releases, look in each of them.

**The database did not change:**

1. Put back the old files and restart:

   ```bash
   cd ~/mfb
   cp compose.yaml.old compose.yaml && cp .env.old .env
   podman compose down
   podman compose up -d
   ```

**The database changed.** The old version refuses the newer database, and the log says:
`This version of the app does not know these changes of the database`. Put back the copy from
before the update as well. **Everything entered since the update is lost.**

1. Stop the app and put back the old files:

   ```bash
   cd ~/mfb
   podman compose down
   cp compose.yaml.old compose.yaml && cp .env.old .env
   ```

2. List the copies and take the newest `before-update-from-....sqlite3`:

   ```bash
   podman compose run --rm -T --entrypoint ls web -lt /data/snapshots
   ```

3. Put it in place with the steps in
   [Put a copy of the database in place](#put-a-copy-of-the-database-in-place).

## Back up

There are two kinds of backup. Use both.

| | ZIP from the app: **Back up the bank** (Zálohovat banku) | Copy of the database |
|---|---|---|
| Holds | the whole bank: children, envelopes, history, rules | the same, and parent accounts, password hashes and sign-ins |
| Made | by a parent, in the browser | by you, with a command, also by a timer |
| Restored | in the app, on any version that is new enough | with commands on the server |
| Use it | to keep a backup at home, to undo a mistake, to move the bank | to recover the server after a broken disk or update |

Neither file is encrypted. Both hold names and amounts.

The copies in `snapshots/` inside the volume are on the same disk as the bank, so they are no
backup against the loss of the server.

**Copy the database by hand**, on the server. Do not copy `db.sqlite3` with `cp` while the app runs:
the newest changes are in a second file, and the copy can be broken.

```bash
cd ~/mfb
umask 077
podman compose exec -T web /srv/backup.sh > mfb.sqlite3.new && mv mfb.sqlite3.new mfb.sqlite3
```

The command checks the copy. Because of the temporary name, a failed run keeps the previous file.
If the app does not run, use this in place of the third line. (`podman compose run` can print a line
of its own into the copy.)

```bash
podman run --rm --network none -v mfb-data:/data --entrypoint /srv/backup.sh \
  "$(sed -n 's/^MFB_IMAGE=//p' .env)" > mfb.sqlite3.new && mv mfb.sqlite3.new mfb.sqlite3
```

**Copy it to another machine regularly.** Save this script on the other machine, which signs in to
the server with an SSH key, and run it from its timer (for example `cron`). `pi@server.example` is
your user and server:

```bash
#!/bin/sh
set -eu
umask 077
mkdir -p "$HOME/mfb-copies" && cd "$HOME/mfb-copies"
ssh pi@server.example 'cd ~/mfb && podman compose exec -T web /srv/backup.sh' > mfb.sqlite3.new
mv mfb.sqlite3.new "mfb-$(date +%A).sqlite3"
```

It keeps one copy for each day of the week. **Delete the entire bank** (Smazat celou banku) in the
app does not reach these files: delete them yourself.

## Put a copy of the database in place

This replaces the database: a copy from `snapshots/`, or a file that you made as above, on the same
or a new server. **Everything since the time of the copy is lost**, also new passwords and accounts.
On a new server, [install](#install) and start the app once first, with the same version or a newer
one.

1. For a file from another machine, copy it into `~/mfb` on the server, for example with `scp`.
2. Stop the app:

   ```bash
   cd ~/mfb
   podman compose down
   ```

3. Run this command. Its last line says which copy: `/data/snapshots/NAME` for a copy inside the
   volume, or `- < mfb.sqlite3` for your file.

   ```bash
   podman compose run --rm -T --entrypoint sh web -euc '
     [ -e /data/db.sqlite3 ] || { echo "no database yet: start the app once first"; exit 1; }
     [ ! -e /data/before-undo ] || { echo "/data/before-undo exists: delete it first"; exit 1; }
     mkdir -p /data/mfb-work
     cat "$1" > /data/mfb-work/restore.sqlite3
     python -c "import sqlite3
   db = sqlite3.connect(\"/data/mfb-work/restore.sqlite3\")
   assert db.execute(\"PRAGMA integrity_check\").fetchall() == [(\"ok\",)]
   db.execute(\"SELECT app FROM django_migrations\")
   db.close()"
     mkdir /data/before-undo
     mv /data/db.sqlite3* /data/before-undo/
     mv /data/mfb-work/restore.sqlite3 /data/db.sqlite3
     echo restored' sh /data/snapshots/NAME
   ```

4. Only if it printed `restored`, start the app. After an error nothing was replaced: correct the
   command and run it again.

   ```bash
   podman compose up -d
   ```

5. The app checks the database before it allows any change, and adds the interest of the weeks that
   passed. Look at the bank.
6. When all is well, delete the replaced database. It holds the whole bank, and the next restore
   stops while it exists:

   ```bash
   podman compose run --rm -T --entrypoint rm web -r /data/before-undo
   ```

The app writes the new file itself, so its owner is right. Do not copy files into the folder of the
volume by hand.

## Undo an import

An import in the app replaces the whole bank. Just before that, the server copies the database into
`snapshots/` and keeps the last three such copies.

1. List them. The time in the name is UTC.

   ```bash
   podman compose run --rm -T --entrypoint ls web -l /data/snapshots
   ```

2. [Put the copy in place](#put-a-copy-of-the-database-in-place), such as
   `/data/snapshots/before-import-20261223T152550Z.sqlite3`. Everything since that time is lost,
   not only the import.

## Move to another server

A ZIP backup holds the whole bank, but no parent accounts or passwords. To move the accounts too,
[copy the database](#back-up) and [put it in place](#put-a-copy-of-the-database-in-place) instead.

1. On the old server, open **Back up the bank** (Zálohovat banku) and download the file. Then stop the old server
   (`podman compose down`): two servers with the same bank would each go their own way, and nothing
   can merge them again.
2. [Install](#install) on the new server and create the first parent account.
3. Open **Restore the bank from a backup** (Obnovit banku ze zálohy) there and choose the file. The app checks it and shows what
   is in it and what it would replace. Nothing changes before you confirm.

Interest for weeks that passed since the backup is added right after the import. A backup from a
newer version of the app needs that version on the new server too. This also restores an earlier
backup on the same server.

## Forgotten password

The app itself cannot recover a password. Set a new one while the app runs:

```bash
cd ~/mfb
podman compose exec web python manage.py changepassword NAME
```

`NAME` is the sign-in name; for an unknown one the command lists those that exist. It asks for the
new password twice, also unlocks the account, and changes nothing in the bank.

## Remove a parent account

The settings of the app list all parents with their sign-in names. To remove one while the app runs:

```bash
cd ~/mfb
podman compose exec web python manage.py removeparent NAME
```

The account is signed out on all its devices at once, and nothing changes in the bank. The only
account cannot be removed. If you did not create the account yourself, change your own password too.

## If it does not start

1. Look at the state and the end of the log:

   ```bash
   cd ~/mfb
   podman compose ps
   podman compose logs web 2>&1 | tail -n 40
   ```

2. Find the message:

| Message in the log or on the screen | Cause and what to do |
|---|---|
| `MFB_SECRET_KEY is required` | The key is missing in `.env`. |
| `set MFB_IMAGE in deploy/.env` | The line `MFB_IMAGE` is missing in `~/mfb/.env`. |
| `Invalid HTTP_HOST header` | Add the name or address that you typed to `MFB_ALLOWED_HOSTS`. |
| `does not know these changes of the database` | A newer version made the database. Start that version again, or [go back](#go-back-to-the-previous-version) with the copy. |
| `The database could not be copied before the update` | Nothing was changed. Usually the disk is full: free space and start again. |
| `database or disk is full` | Free space on the server, see below. |
| `No space left on device` | The same. |
| `backup failed` and `database or disk is full` | The database is larger than the 256 MB that `/tmp` of the container can hold. Use the command for an app that does not run, see [Back up](#back-up); it works while the app runs too. |
| `Startup check` | The data of the bank are damaged or could not be read: the app allows no changes. Copy the database, then restore an earlier copy. |
| `address already in use` | Another program has the port. Set `MFB_PORT` in `.env`. |
| `Control server error` | Harmless, at every start ([issue 209](https://github.com/Tojaj/my-first-bank/issues/209)). |

After a change of `.env` or `compose.yaml`, restart with both commands. With `podman-compose`,
`up -d` alone can keep the old settings:

```bash
podman compose down
podman compose up -d
```

**Never delete the volume to repair a start.** The bank is in it.

For a report of an error, start with the line of the log that names the version and the commit,
`My First Bank 1.0.0 (3f2a9c1b7d04) starts`. When the app refuses the database there is no such
line; this prints the same:

```bash
podman compose run --rm -T --entrypoint python web -c "from mfb.version import version_text; print(version_text('local build'))"
```

## Look inside and troubleshoot

Everything here only reads. Run it in `~/mfb`.

**Is it running?**

```bash
podman compose ps
curl -fsS -H 'Host: localhost' http://127.0.0.1:8000/healthz; echo
podman compose logs web 2>&1 | grep 'My First Bank'
```

Use your port if you set `MFB_PORT`. If `MFB_BIND` is one address of the server, use that address in
place of `127.0.0.1`.

**The log.** It names no children and no amounts. See the table above for the usual errors.

```bash
podman compose logs web 2>&1 | tail -n 100
```

**What is in the volume**, with the database and the saved copies, and where it is on the disk:

```bash
podman compose run --rm -T --entrypoint ls web -lR /data
podman volume inspect mfb-data --format '{{.Mountpoint}}'
```

**Is the database intact?** This prints `[('ok',)]`:

```bash
podman compose run --rm -T --entrypoint python web -c "import sqlite3; print(sqlite3.connect('file:/data/db.sqlite3?mode=ro', uri=True).execute('PRAGMA integrity_check').fetchall())"
```

**Look at the data**, always on a copy, never on the live file. Make one with the commands in
[Back up](#back-up), then, for example, list the tables:

```bash
python3 -c "import sqlite3; print(sqlite3.connect('file:mfb.sqlite3?mode=ro', uri=True).execute('SELECT name FROM sqlite_master ORDER BY name').fetchall())"
```

Delete the copy when you are done.

**Disk space** of the server and of Podman:

```bash
df -h ~
podman system df
podman image ls
```

Old images use the most. `podman image rm IMAGE` removes one; keep the previous version so that you
can go back.

**Asking for help.** Send the version, the last part of the log, `podman compose ps`,
`podman --version` and what you did. The log can contain the names and addresses of your server.
**Do not send** `.env`, the output of `podman compose config` or `podman inspect` (both hold your
secret key), or a database or backup file. Report a security problem
[privately](../SECURITY.md).

## Move a trial installation from a clone

Older versions of `compose.yaml` kept the bank in a volume named after its directory, usually
`deploy_mfb-data` (`podman volume ls` shows it). Do this once, in place of
steps 2 to 4 of [Install](#install).

1. In `deploy/` of the clone, stop the app: `podman compose down` (never with `-v`).
2. Download the files as in step 2 of [Install](#install). Copy the old `.env` over the new one
   (`cp /path/to/clone/deploy/.env ~/mfb/.env`), then set `MFB_IMAGE` to the line of the release.
3. Copy the volume, before the first start of the new file. Check the old name first: a wrong one
   leaves an empty `mfb-data` behind.

   ```bash
   podman volume create mfb-data &&
     podman volume export deploy_mfb-data | podman volume import mfb-data -
   ```

   If the first command says that the volume exists, nothing is copied: the new file has run
   already.

4. Start the app as in step 4 of [Install](#install) and look at the bank.
5. Only when everything is there, remove the old copy:

   ```bash
   podman volume rm deploy_mfb-data
   ```

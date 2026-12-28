# My First Bank

A self-hosted web app that teaches children saving and compound interest, run by
a parent on a home server (Raspberry Pi 5, Python/Django, SQLite).

Status: working app, before its 1.0.0 release.

<img src="docs/images/child-page.png" width="390" alt="The page of a child: the total balance and two envelopes, one with a goal.">

The original Android specification is archived in
[Tojaj/my-first-bank-specs](https://github.com/Tojaj/my-first-bank-specs).

For parents who use the bank, a short guide: [in English](docs/parents-guide.md) or
[in Czech](docs/pruvodce.md).

## Try it

One command starts the app on your computer.

With Podman:

```bash
podman run --rm -it -p 127.0.0.1:8000:8000 -e MFB_SECRET_KEY=just-trying ghcr.io/tojaj/my-first-bank:latest
```

With Docker:

```bash
docker run --rm -it -p 127.0.0.1:8000:8000 -e MFB_SECRET_KEY=just-trying ghcr.io/tojaj/my-first-bank:latest
```

Then open <http://localhost:8000>. The app is in English and Czech: it follows your browser, and each
device can switch. Only this computer can open it, and Ctrl+C stops it and **deletes everything you
entered**. To keep a bank, [install it](#run-it-on-a-server).

## Development

```bash
git clone https://github.com/Tojaj/my-first-bank.git && cd my-first-bank
make setup
make check
```

Needs `uv`, `python3.13` and `pre-commit`; `make doctor` says how to install anything missing.

## Run it on a server

On Linux with Podman or Docker, and compose:

```bash
curl -fsSL https://github.com/Tojaj/my-first-bank/releases/latest/download/install.sh | sh
```

The same command updates it later. [The runbook](docs/runbook.md) says what this does, and how to
install by hand, update, go back, back up, restore and fix what is wrong.

To run an image that you build from a clone, set `MFB_IMAGE=mfb:local` in `deploy/.env` (a copy of
[`deploy/env.example`](deploy/env.example)) and run this in `deploy/`:

```bash
podman compose -f compose.yaml -f compose.build.yaml up -d --build
```

## License

GPL-3.0.

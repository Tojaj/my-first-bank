# My First Bank

My First Bank is an app for parents who want to teach their children how to handle money. It's a tool
for building financial literacy at home, using the children's own pocket money. It helps you explain:

- **The value of money:** what things cost, and how long it takes to save for them
- **Budgeting:** dividing money between envelopes, each for a different purpose
- **Delayed gratification:** giving up something small today for something bigger later
- **Compound interest:** earning interest on earlier interest
- **Thinking for themselves:** deciding what to do with their money, and living with the result

[![A short tour of the app: a child's envelopes, a deposit, the weekly interest, and how many weeks are left to the goal.](docs/video/demo-en.webp)](https://tojaj.github.io/my-first-bank/en/#see-it-in-action)

You act as the bank: you keep the cash, record deposits and withdrawals, and pay interest at a rate you
set. The app runs on your own server at home, even a Raspberry Pi, and is not connected to any real bank.
It is in English and Czech, with amounts in Czech crowns (Kč).

**[Website](https://tojaj.github.io/my-first-bank/)** ·
**[Guide for parents](docs/parents-guide.md)** ([česky](docs/pruvodce.md)) ·
**[Try it](#try-it)** ·
**[Install it](#run-it-on-a-server)**

Status: working app, before its 1.0.0 release.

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

## Development

```bash
git clone https://github.com/Tojaj/my-first-bank.git && cd my-first-bank
make setup
make check
```

Needs `uv`, `python3.13` and `pre-commit`; `make doctor` says how to install anything missing.

[How it is built](https://tojaj.github.io/my-first-bank/en/how-it-is-built/) describes the design and the
way of working. The original Android specification is archived in
[Tojaj/my-first-bank-specs](https://github.com/Tojaj/my-first-bank-specs).

## License

GPL-3.0.

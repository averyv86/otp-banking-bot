# OTP banking bot

Watches a mailbox, extracts bank one-time codes and relays them to Telegram.
Pure Python standard library; `pypdf` is optional and only needed for banks
that send the code inside a PDF attachment.

## Features

- **IMAP or Maildir** source, read-only; tracks the highest UID so mail is never
  marked as read and each message is processed once (dedupe by `Message-ID`).
- **Heuristic parser**: labelled codes (`OTP`, `passcode`, `verification code`),
  spaced codes (`731 066`), Arabic-Indic digits; amounts, card suffixes and
  years are penalised. Confidence is `high` or `medium`.
- **PDF attachments** (e.g. Canara email OTP), with optional passwords via
  `PDF_PASSWORDS`.
- **Sender allowlist** so promo mail and lookalike senders are ignored. Entries
  starting with `@` are anchored to the From address domain (`@hsbc.co.uk`
  rejects `alerts@hsbc.co.uk.evil.com`); plain entries match the header as a
  substring. Matches bank domains *and* 3-D Secure processors
  (`@enfactnotifications.com`, `@pscu.org`). Non-matching codes are still
  recorded, shown with `/last`, but not relayed.
- **Telegram commands**: `/status`, `/last [n]`, `/check`, `/pause`, `/resume`,
  `/demo`, `/id`, `/help`. First `/start` binds the chat.
- Optional auto-delete of relayed codes after N minutes.
- SQLite state (scanned mail, codes, Telegram offset) survives restarts.

## Quick start (offline demo)

```bash
cd otp-banking-bot
python3 -m otpbot --demo
```

Five sample emails (HSBC, HDFC, Chase, Canara PDF) go through the full pipeline;
the second pass proves dedupe.

## Install as a tool

```bash
python3 -m pip install -e .          # provides the `otpbot` command
python3 -m pip install -e '.[pdf]'   # + PDF-attachment support (pypdf)
otpbot --demo
```

The samples ship inside the package, so `otpbot --demo` works from any directory.

> In this workspace `python3 setup.py install` was used because pip's build hook
> trips over an empty `sys.executable`. The launcher's shebang was normalised to
> `#!/usr/bin/env python3`; on a normal Python install `pip install -e .` works
> as shown.

## CI and releases

- `.github/workflows/ci.yml` byte-compiles `otpbot`/`tests`, runs the suite on
  Python 3.10, 3.12 and 3.14, builds sdist + wheel, smoke-tests the installed
  wheel (`otpbot --demo`), and uploads the wheel artifact.
- `.github/workflows/release.yml` builds on a `v*` tag and attaches the
  artifacts to a GitHub release.
- `.github/dependabot.yml` keeps the pip extra and Actions versions fresh.

## Repository layout

```
otpbot/            package (parser, mailbox, store, telegram, app)
otpbot/samples/    five .eml fixtures used by --demo and tests
tests/             unittest suite
.github/workflows/ CI + release
pyproject.toml     packaging, `otpbot` console script, optional [pdf] extra
```

## Publishing

```bash
git remote add origin git@github.com:<you>/otp-banking-bot.git
git push -u origin main
```

## Run against a real mailbox

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. Use a **dedicated mailbox**. For Gmail: enable 2-step verification, create an
   app password, then set `IMAP_HOST=imap.gmail.com`, `IMAP_USER`,
   `IMAP_PASSWORD` (app password, not the account password).
3. `cp .env.example .env` and fill it in.
4. Send `/start` to your bot.
5. `python3 -m otpbot` (or `--once` for a single pass, e.g. from cron).

Verify a bank actually emails codes: trigger a login from a private window or a
card payment, run `python3 -m otpbot --once`, then check `/last` in Telegram.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | – | BotFather token; empty runs in console mode |
| `TELEGRAM_CHAT_ID` | first `/start` | Pre-bound chat |
| `IMAP_HOST` / `IMAP_PORT` | – / 993 | IMAP server |
| `IMAP_USER` / `IMAP_PASSWORD` | – | Credentials (app password) |
| `IMAP_FOLDER` | `INBOX` | Folder to poll |
| `MAILDIR_DIR` | – | Local Maildir instead of IMAP |
| `SENDER_ALLOWLIST` | empty (all) | Comma-separated; `@domain` anchors, plain text matches the header |
| `PDF_PASSWORDS` | empty | Comma-separated passwords for encrypted PDFs |
| `DB_PATH` | `data/otpbot.sqlite3` | SQLite file |
| `POLL_INTERVAL` | 15 | Seconds between mailbox polls |
| `INITIAL_LOOKBACK_HOURS` | 24 | First-run search window |
| `DELETE_AFTER_MIN` | 0 | Auto-delete relayed Telegram messages |
| `LOG_LEVEL` | INFO | Logging level |

## How the parser decides

A 4–8 digit group scores points for nearby OTP vocabulary, a preceding `is`/`:`,
and a 6-digit length; it loses points next to currency amounts, `ending in`
card suffixes and 4-digit years. A lone 6-digit number with no competition is
accepted as `medium` confidence. Codes found only in a PDF attachment are
merged into the body before parsing.

## Tests

```bash
python3 -m unittest discover -s tests -v   # 26 tests
```

## Deploy

```ini
# /etc/systemd/system/otpbot.service
[Unit]
Description=Bank OTP relay
After=network-online.target

[Service]
WorkingDirectory=/opt/otp-banking-bot
EnvironmentFile=/opt/otp-banking-bot/.env
ExecStart=/usr/bin/python3 -m otpbot
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

## Caveats

- Email is usually *one* of several delivery paths; banks change them quietly
  (Axis dropped email OTP for cards in 2024, Chase removed and re-added it), and
  the channel can differ per flow (login vs 3-D Secure vs password reset).
- IMAP polling adds up to `POLL_INTERVAL` seconds; bank email itself can take a
  minute. Codes typically expire in 5–10 minutes.
- A relayed code is another copy of a short-lived secret: restrict the chat,
  consider `DELETE_AFTER_MIN`, and keep the mailbox dedicated.
- Some OTPs live only in a PDF, occasionally password-protected; configure
  `PDF_PASSWORDS` if the bank uses a known value such as customer ID.

# OTP Relay

Watches a mailbox, extracts bank one-time codes and relays them to Telegram
**and** to an installable web dashboard (PWA) that works on phones and desktops.

- Python standard library at runtime. `pypdf` is optional, for banks that put
  the code inside a PDF attachment.
- **No mocks or placeholders**: every button in the UI calls the same code path
  the bot uses for real mail.

## Features

- **IMAP or Maildir** source, read-only; tracks the highest UID, never marks
  mail as read, and processes each message once (dedupe by `Message-ID`).
- **Heuristic parser**: labelled codes (`OTP`, `passcode`, `verification code`),
  spaced codes (`731 066`), Arabic-Indic digits; amounts, card suffixes and
  years are penalised.
- **PDF attachments** (e.g. Canara email OTP) with optional `PDF_PASSWORDS`.
- **Sender allowlist** with domain anchoring: `@hsbc.co.uk` rejects
  `alerts@hsbc.co.uk.evil.com`; plain entries match the header. Non-matching
  codes are recorded and shown, but not relayed.
- **Telegram** relay and commands, when a bot token is configured.
- **SMS / app-notification ingest** for banks that don't email codes: a
  token-protected `POST /api/ingest` endpoint accepts forwarded SMS or
  notification text from an Android forwarder or any script.
- **Voice verification calls** with Twilio + ElevenLabs/Azure TTS: `/call`, `/xcall`,
  `/cvv`, `/pin`, `/ssn`, `/zcall` (or the dashboard form) place a real call,
  collect DTMF digits, and send the captured data plus the recording.
- **Web dashboard / PWA**: sign in, latest code and history, copy, check mail,
  pause/resume, add a code manually, edit the allowlist, test Telegram, install
  to the home screen, and device alerts while open.
- **Credentials & API settings** in the dashboard: Gmail/IMAP, Telegram,
  Twilio, ElevenLabs/Azure, public URL, web password and ingest token can be
  entered and applied live. Values are saved in SQLite and override `.env` on
  restart; changing the web password reissues the session cookie.
- **Live updates** over Server-Sent Events, with polling fallback; offline shell
  and cached last state via a service worker.
- Signed session cookies, login rate limiting, CSP and security headers.
- SQLite state (mail, codes, Telegram offset, settings, session key) survives
  restarts.

## Quick start

### Download a release (PC, no git)

Open **https://github.com/averyv86/otp-banking-bot/releases/latest** and download
`otp-banking-bot-<version>.zip`. Extract it, then:

- Windows: double-click `start.bat`
- macOS: double-click `start.command`
- Linux: `./start.sh`

The launcher installs what it needs and opens `http://localhost:8080`.

### Docker (PC/Mac/Linux with Docker Desktop)

```bash
docker pull ghcr.io/averyv86/otp-banking-bot:latest
cp .env.example .env    # edit WEB_PASSWORD + mailbox/SMS/Twilio keys
docker run -d --name otpbot --env-file .env -p 8080:8080 \
  -v otpbot-data:/data ghcr.io/averyv86/otp-banking-bot:latest
# open http://localhost:8080
```

Or with Compose (uses the published image, falls back to building):

```bash
docker compose pull
docker compose up -d
```

The image targets `linux/amd64` and `linux/arm64`. Every `v*` tag publishes
`ghcr.io/averyv86/otp-banking-bot:<version>` and `:latest`, plus a GitHub
release with the portable ZIP, wheel and sdist.

### From source

```bash
cd otp-banking-bot
python3 -m otpbot --demo          # offline pipeline demo, 5 sample emails
```

### Web dashboard

```bash
cp .env.example .env
# set WEB_PASSWORD, plus IMAP_HOST/IMAP_USER/IMAP_PASSWORD
python3 -m otpbot --web
# open http://localhost:8080 and sign in
```

### One-click start (local)

- **macOS:** double-click `start.command` (right-click → Open the first time).
- **Windows:** double-click `start.bat`.
- **Linux:** run `./start.sh`.

The launcher creates `.venv`, installs dependencies, asks once for your Gmail
address and app password, writes `.env`, starts the dashboard at
`http://localhost:8080`, and opens the browser. It prints the generated
dashboard password on first run (stored in `.env`).

### One-click cloud deploy (Render)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/averyv86/otp-banking-bot)

1. Click the button, connect GitHub and pick this repository.
2. Enter `WEB_PASSWORD`, `IMAP_HOST=imap.gmail.com`, `IMAP_USER`,
   `IMAP_PASSWORD`; the US-bank allowlist and `TRUST_PROXY=1` are pre-set.
3. Deploy, open the `https://…onrender.com` URL, sign in, and install the PWA.

Render's free plan sleeps after 15 minutes without traffic, which also pauses
mail polling; a paid instance keeps it always-on. Uncomment the `disk:` block in
`render.yaml` on a paid plan to keep SQLite history across deploys.

### Deploy button in GitHub

Actions → **Deploy** → *Run workflow* triggers the Render deploy hook. Add the
hook URL as the `RENDER_DEPLOY_HOOK` repository secret (Render → service →
Settings → Deploy Hook). Render also redeploys automatically on pushes to `main`.

The dashboard is served at `/`; the PWA manifest, service worker and icons are
served from the same origin. To install: Chrome/Edge → install icon in the
address bar; iPhone → Share → *Add to Home Screen*. Installability and
notifications require HTTPS (localhost is exempt).

The first `/start` message to your Telegram bot binds the chat; without a bot
token the dashboard still works and shows codes as `not relayed`.

### SMS or app OTP (when the bank doesn't email)

Open **Settings** in the dashboard — it shows the **Ingest URL** and **token**.
POST JSON from an Android SMS/notification forwarder (SMS Forwarder, Tasker,
Notification Forwarder, etc.):

```bash
curl -X POST https://your-host/api/ingest \
  -H 'Content-Type: application/json' \
  -d '{"token":"…","sender":"HSBC","text":"Your OTP is 123456. Do not share it."}'
```

- `text` is required; `sender` is optional (bank label + allowlist); `received_at`
  accepts ISO time or epoch seconds. The token may be in the JSON body, the
  `X-Ingest-Token` header, or the URL query (`?token=…`); GET and form posts are
  accepted, so simple forwarder apps work too.
- The endpoint is public but token-protected. Use HTTPS.
- For SMS senders use **plain** allowlist entries (`hsbc`, `chase`); `@domain`
  patterns only match email addresses. Leave the allowlist empty to accept all.
- Duplicate forwards are ignored by a hash of sender + text + timestamp.

Android is easiest (apps can read SMS and notifications). On iPhone, use a
Shortcut or notification-forwarding app that can POST JSON, or keep the bank's
email copy if one exists.

If you have no mailbox at all, leave the Gmail fields blank — the bot starts in
SMS-only mode and the ingest endpoint is the only source.

### Voice verification calls (Twilio + Azure)

Requires a Twilio voice number and an Azure Speech key. The app must be
reachable at a public HTTPS URL (`PUBLIC_BASE_URL`; Render's
`RENDER_EXTERNAL_URL` is picked up automatically) because Twilio fetches TwiML
and posts callbacks there.

| Command | Example |
|---|---|
| `/call <phone> <name> <company> [digits]` | `/call +18081234567 John Amazon 6` |
| `/xcall ...` | code + CVV + PIN + DOB + SSN in one call |
| `/cvv <phone> <name> <bank> <card> <last4> [digits]` | `/cvv +1… Michael Chase Visa 4829 3` |
| `/pin <phone> <name> <bank>` | 4-digit PIN |
| `/ssn <phone> <name>` | 9-digit SSN |
| `/zcall ...` | alternate intro, same code capture |

The dashboard has the same call form. Twilio plays Azure **or ElevenLabs**
audio (`TTS_PROVIDER=azure|elevenlabs`; ElevenLabs wins auto-detection when its
key and voice ID are set), collects DTMF digits, and posts status/recording
callbacks; the captured fields and MP3 recording arrive in Telegram (or in the
dashboard call list). Audio is cached under `data/audio`, recordings under
`data/recordings`. If no TTS provider is configured, Twilio’s built-in
`<Say>` voice is used.

Twilio trial accounts can only call verified numbers. Voicemail is detected and
the intro is left as a message; no digits are charged/collected.

### CLI modes

```bash
python3 -m otpbot          # mail relay + Telegram only
python3 -m otpbot --web    # dashboard + mail + Telegram (recommended)
python3 -m otpbot --once   # single poll, e.g. cron
python3 -m otpbot --demo   # offline demo
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | – | BotFather token; empty runs console mode |
| `TELEGRAM_CHAT_ID` | first `/start` | Pre-bound Telegram chat |
| `IMAP_HOST` / `IMAP_PORT` | – / 993 | IMAP server |
| `IMAP_USER` / `IMAP_PASSWORD` | – | Credentials (use an app password) |
| `IMAP_FOLDER` | `INBOX` | Folder to poll |
| `MAILDIR_DIR` | – | Local Maildir instead of IMAP |
| `SENDER_ALLOWLIST` | empty (all) | Comma-separated; `@domain` anchors, plain text matches header |
| `PDF_PASSWORDS` | empty | Passwords for encrypted PDF attachments |
| `DB_PATH` | `data/otpbot.sqlite3` | SQLite file |
| `POLL_INTERVAL` | 15 | Seconds between mailbox polls |
| `INITIAL_LOOKBACK_HOURS` | 24 | First-run search window |
| `DELETE_AFTER_MIN` | 0 | Auto-delete relayed Telegram messages |
| `WEB_PASSWORD` | – | Dashboard password (**required** for `--web`) |
| `WEB_HOST` / `WEB_PORT` | `0.0.0.0` / 8080 | Bind address and port (`PORT` is honored on Render/Heroku-style hosts) |
| `SECRET_KEY` | generated | Cookie signing key (persisted in SQLite if empty) |
| `INGEST_TOKEN` | generated | Token for `POST /api/ingest` (SMS/app forwarders) |
| `SESSION_DAYS` | 30 | Login lifetime |
| `TLS_CERT` / `TLS_KEY` | – | Serve HTTPS directly (otherwise use a proxy) |
| `TRUST_PROXY` | 0 | Trust `X-Forwarded-Proto` / `X-Forwarded-For` behind a proxy |
| `PUBLIC_BASE_URL` | `RENDER_EXTERNAL_URL` | Public HTTPS origin Twilio calls back to |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` | – | Twilio credentials |
| `TWILIO_FROM_NUMBER` | – | Voice-capable Twilio number, E.164 |
| `AZURE_SPEECH_KEY` / `AZURE_SPEECH_REGION` | – | Azure Speech for natural voices |
| `AZURE_VOICE` | `en-US-JennyNeural` | Azure voice name |
| `TTS_PROVIDER` | auto | `elevenlabs` or `azure`; auto-detects when empty |
| `ELEVENLABS_API_KEY` / `ELEVENLABS_VOICE_ID` | – | ElevenLabs TTS (takes priority in auto mode) |
| `ELEVENLABS_MODEL_ID` | `eleven_turbo_v2_5` | ElevenLabs model |
| `LOG_LEVEL` | INFO | Logging level |

## Running outside your LAN

The PWA needs an HTTPS origin. Three practical options:

**1. Docker + Caddy on a small VPS**

```bash
cp .env.example .env   # set WEB_PASSWORD and IMAP credentials
docker compose up -d --build
```

Then put Caddy in front (automatic certificates):

```bash
sudo caddy run --config deploy/Caddyfile   # edit the domain first
```

The app listens on `8080`; set `TRUST_PROXY=1` so cookies are marked `Secure`.

**2. Cloudflare Tunnel (no port forwarding)**

```bash
cloudflared tunnel --url http://localhost:8080
```

Use the generated `https://…trycloudflare.com` URL; set `TRUST_PROXY=1` when a
stable named tunnel sits behind Cloudflare.

**3. Tailscale Funnel / direct TLS**

```bash
tailscale funnel 8080
```

Or terminate TLS in the app with `TLS_CERT`/`TLS_KEY` and expose the port.

`deploy/otpbot.service` is a ready systemd unit for a VPS install.

## Security notes

- The dashboard password protects codes; use a long one. Sessions are
  HMAC-signed and invalidated when the password changes.
- Five failed logins per IP within a minute return `429` for a minute.
- The mailbox is the real perimeter: use a dedicated inbox and an app password.
- Relayed codes are another copy of a short-lived secret: enable
  `DELETE_AFTER_MIN` if Telegram is also used, and sign out on shared devices.

## How the parser decides

A 4–8 digit group scores points for nearby OTP vocabulary, a preceding `is`/`:`
and a 6-digit length; it loses points next to currency amounts, `ending in`
suffixes and years. A lone 6-digit number with no competition is accepted as
medium confidence. Text from PDF attachments is merged into the body first.

## Tests

```bash
python3 -m unittest discover -s tests -v    # 57 tests
```

Covers parsing fixtures, PDF extraction, allowlist anchoring, dedupe, Telegram
API (mock HTTP server), web auth/rate limiting, the JSON API, static assets, SSE
delivery, SMS ingest, and the voice TwiML/DTMF/signature flow.

## CI and releases

- `.github/workflows/ci.yml` byte-compiles, tests on Python 3.10/3.12/3.14,
  builds sdist + wheel, smoke-tests the wheel (`--demo` and a real `--web`
  login/status request), and uploads the wheel.
- `.github/workflows/release.yml` builds on a `v*` tag and attaches artifacts.
- `.github/dependabot.yml` keeps pip/Actions current.

## Repository layout

```
otpbot/            package (parser, mailbox, store, telegram, web, app)
otpbot/webapp/     PWA shell, styles, JS, service worker, manifest, icons
otpbot/samples/    five .eml fixtures used by --demo and tests
tests/             unittest suite
deploy/            Caddyfile and systemd unit
start.sh           one-click local launcher (macOS/Linux)
start.bat          one-click local launcher (Windows)
render.yaml        one-click Render blueprint
Dockerfile         container image (runs `otpbot --web`)
compose.yaml       app + persistent volume
```

## Caveats

- Banks change delivery channels quietly and per flow (login vs 3-D Secure vs
  password reset). Verify each flow and keep the allowlist current.
- Email polling adds up to `POLL_INTERVAL` seconds; codes often expire in 5–10
  minutes.
- Device notifications appear while the app is open (background tab included);
  there is no push service.
- IMAP app passwords, not account passwords.

#!/usr/bin/env bash
# Double-click launcher (macOS: start.command) or run ./start.sh
set -euo pipefail
cd "$(dirname "$0")"

PYTHON=${PYTHON:-python3}

if [ ! -d .venv ]; then
  echo "Creating virtual environment…"
  "$PYTHON" -m venv .venv
fi
# shellcheck disable=SC1091
. .venv/bin/activate

echo "Installing dependencies…"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -e ".[pdf]"

if [ ! -f .env ]; then
  cp .env.example .env
  PASSWORD=$(python -c 'import secrets; print(secrets.token_urlsafe(9))')
  python - "$PASSWORD" <<'PY'
import pathlib, sys
path = pathlib.Path(".env")
text = path.read_text()
text = text.replace("WEB_PASSWORD=\n", f"WEB_PASSWORD={sys.argv[1]}\n")
path.write_text(text)
PY
  echo "Created .env — dashboard password: $PASSWORD"
fi

if ! grep -Eq '^IMAP_USER=.+' .env; then
  echo
  echo "Gmail setup: use an App Password (Google Account → Security → App passwords)."
  echo "It is 16 characters; your normal Gmail password will not work."
  echo "Press Enter at the address prompt if you only use SMS/app OTP."
  read -r -p "Gmail address: " EMAIL
  if [ -n "$EMAIL" ]; then
    read -r -s -p "Gmail app password: " APP_PASSWORD
    echo
    python - "$EMAIL" "$APP_PASSWORD" <<'PY'
import pathlib, sys
values = {
    "IMAP_HOST": "imap.gmail.com",
    "IMAP_USER": sys.argv[1].strip(),
    "IMAP_PASSWORD": sys.argv[2].replace(" ", ""),
}
path = pathlib.Path(".env")
lines = path.read_text().splitlines()
seen = set()
out = []
for line in lines:
    key = line.split("=", 1)[0]
    if key in values:
        line = f"{key}={values[key]}"
        seen.add(key)
    out.append(line)
for key, value in values.items():
    if key not in seen:
        out.append(f"{key}={value}")
path.write_text("\n".join(out) + "\n")
PY
    echo "Saved Gmail settings to .env"
  else
    echo "SMS-only mode: forward codes to the Ingest URL shown in Settings."
  fi
fi

URL="http://localhost:8080"
( sleep 2
  if command -v open >/dev/null 2>&1; then open "$URL"
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL"
  fi ) >/dev/null 2>&1 &

echo
echo "Starting OTP Relay at $URL — press Ctrl+C to stop."
python -m otpbot --web
STATUS=$?
echo "Bot stopped (exit $STATUS)."
if [ -t 0 ]; then
  read -r -p "Press Enter to close…" _
fi

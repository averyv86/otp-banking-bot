"""Configuration loaded from environment variables (optionally a .env file)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal .env loader: KEY=VALUE lines, # comments, no interpolation."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip("'\"")
        os.environ.setdefault(key, value)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}") from exc


def _list(name: str) -> tuple[str, ...]:
    raw = _env(name)
    if not raw:
        return ()
    return tuple(part.strip().lower() for part in re.split(r"[,;]", raw) if part.strip())


@dataclass
class Config:
    # Telegram
    telegram_token: str = ""
    telegram_chat_id: int | None = None
    telegram_api_base: str = "https://api.telegram.org"
    # Mail source (IMAP or a local Maildir for demos)
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    maildir_dir: Path | None = None
    # Sender filtering: lower-case substrings matched against the From header.
    sender_allowlist: tuple[str, ...] = ()
    # Passwords to try on encrypted PDF attachments (e.g. customer id, DOB).
    pdf_passwords: tuple[str, ...] = ()
    # Behaviour
    db_path: Path = Path("data/otpbot.sqlite3")
    poll_interval: int = 15
    initial_lookback_hours: int = 24
    delete_after_min: int = 0
    max_email_bytes: int = 512 * 1024
    log_level: str = "INFO"
    # Web / PWA
    web_host: str = "0.0.0.0"
    web_port: int = 8080
    web_password: str = ""
    secret_key: str = ""
    ingest_token: str = ""
    # Voice calls (Twilio) + Azure TTS
    public_base_url: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    azure_speech_key: str = ""
    azure_speech_region: str = ""
    azure_voice: str = "en-US-JennyNeural"
    tts_provider: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    elevenlabs_model: str = "eleven_turbo_v2_5"
    tls_cert: str = ""
    tls_key: str = ""
    trust_proxy: bool = False
    session_days: int = 30

    @property
    def transport(self) -> str:
        return "telegram" if self.telegram_token else "console"

    @property
    def source_label(self) -> str:
        if self.maildir_dir:
            return f"maildir:{self.maildir_dir}"
        if self.imap_host and self.imap_user:
            return f"imap:{self.imap_user}@{self.imap_host}/{self.imap_folder}"
        return "none (SMS/ingest only)"

    def validate(self) -> None:
        if self.maildir_dir and not self.maildir_dir.is_dir():
            raise SystemExit(f"MAILDIR_DIR does not exist: {self.maildir_dir}")
        if self.imap_host and not self.imap_password and self.imap_user:
            raise SystemExit("IMAP_PASSWORD is required when IMAP_HOST is set.")
        if self.telegram_token and self.telegram_chat_id is None:
            pass  # first /start binds the chat
        if not self.telegram_token and self.transport == "console":
            pass


def load_config() -> Config:
    load_dotenv()
    chat_id = _env("TELEGRAM_CHAT_ID")
    maildir = _env("MAILDIR_DIR")
    host_port = _int("PORT", 8080)
    cfg = Config(
        telegram_token=_env("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=int(chat_id) if chat_id else None,
        telegram_api_base=_env("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/"),
        imap_host=_env("IMAP_HOST"),
        imap_port=_int("IMAP_PORT", 993),
        imap_user=_env("IMAP_USER"),
        imap_password=_env("IMAP_PASSWORD"),
        imap_folder=_env("IMAP_FOLDER", "INBOX"),
        maildir_dir=Path(maildir).expanduser() if maildir else None,
        sender_allowlist=_list("SENDER_ALLOWLIST"),
        pdf_passwords=_list("PDF_PASSWORDS"),
        db_path=Path(_env("DB_PATH", "data/otpbot.sqlite3")).expanduser(),
        poll_interval=max(5, _int("POLL_INTERVAL", 15)),
        initial_lookback_hours=max(0, _int("INITIAL_LOOKBACK_HOURS", 24)),
        delete_after_min=max(0, _int("DELETE_AFTER_MIN", 0)),
        max_email_bytes=max(64_000, _int("MAX_EMAIL_BYTES", 512 * 1024)),
        log_level=_env("LOG_LEVEL", "INFO").upper(),
        web_host=_env("WEB_HOST", "0.0.0.0"),
        web_port=_int("WEB_PORT", host_port),
        web_password=_env("WEB_PASSWORD"),
        secret_key=_env("SECRET_KEY"),
        ingest_token=_env("INGEST_TOKEN"),
        public_base_url=(_env("PUBLIC_BASE_URL") or _env("RENDER_EXTERNAL_URL")).rstrip("/"),
        twilio_account_sid=_env("TWILIO_ACCOUNT_SID"),
        twilio_auth_token=_env("TWILIO_AUTH_TOKEN"),
        twilio_from_number=_env("TWILIO_FROM_NUMBER"),
        azure_speech_key=_env("AZURE_SPEECH_KEY"),
        azure_speech_region=_env("AZURE_SPEECH_REGION"),
        azure_voice=_env("AZURE_VOICE", "en-US-JennyNeural"),
        tts_provider=_env("TTS_PROVIDER").lower(),
        elevenlabs_api_key=_env("ELEVENLABS_API_KEY"),
        elevenlabs_voice_id=_env("ELEVENLABS_VOICE_ID"),
        elevenlabs_model=_env("ELEVENLABS_MODEL_ID", "eleven_turbo_v2_5"),
        tls_cert=_env("TLS_CERT"),
        tls_key=_env("TLS_KEY"),
        trust_proxy=_env("TRUST_PROXY", "0").lower() in {"1", "true", "yes"},
        session_days=max(1, _int("SESSION_DAYS", 30)),
    )
    cfg.validate()
    return cfg


SETTINGS_FIELDS: dict[str, type] = {
    "imap_host": str,
    "imap_port": int,
    "imap_user": str,
    "imap_password": str,
    "imap_folder": str,
    "telegram_token": str,
    "telegram_chat_id": int,
    "web_password": str,
    "ingest_token": str,
    "public_base_url": str,
    "twilio_account_sid": str,
    "twilio_auth_token": str,
    "twilio_from_number": str,
    "tts_provider": str,
    "elevenlabs_api_key": str,
    "elevenlabs_voice_id": str,
    "elevenlabs_model": str,
    "azure_speech_key": str,
    "azure_speech_region": str,
    "azure_voice": str,
}


def settings_from_config(cfg: Config) -> dict:
    return {key: getattr(cfg, key) for key in SETTINGS_FIELDS}


def apply_saved_settings(cfg: Config, store) -> None:
    """Overlay settings saved from the dashboard onto the env-loaded config."""
    import json

    raw = store.get_meta("settings")
    if not raw:
        return
    try:
        saved = json.loads(raw)
    except ValueError:
        return
    if not isinstance(saved, dict):
        return
    for key, value in saved.items():
        kind = SETTINGS_FIELDS.get(key)
        if kind is None:
            continue
        if value in (None, ""):
            if kind is int:
                setattr(cfg, key, None if key == "telegram_chat_id" else 0)
            else:
                setattr(cfg, key, "")
            continue
        try:
            converted = int(value) if kind is int else str(value)
        except (TypeError, ValueError):
            continue
        setattr(cfg, key, converted)

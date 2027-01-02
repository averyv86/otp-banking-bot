"""Built-in web app: authenticated dashboard + PWA assets over HTTP(S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import mimetypes
import queue
import secrets
import ssl
import threading
import time
from datetime import datetime, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

from . import __version__
from .app import OTPBot
from .config import SETTINGS_FIELDS, Config, settings_from_config
from .events import Events
from .mailbox import make_source
from .store import Store
from .telegram import TelegramClient, TelegramError, make_transport
from .voice import VoiceError, VoiceService

log = logging.getLogger(__name__)

_COOKIE = "otp_session"


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

class Sessions:
    """HMAC-signed cookie tokens; no server-side session table needed."""

    def __init__(self, secret: str, password: str, days: int) -> None:
        self._key = secret.encode()
        self._digest = hashlib.sha256(password.encode()).hexdigest()[:16]
        self._ttl = days * 86400

    def _sign(self, payload: str) -> str:
        return hmac.new(self._key, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self) -> str:
        expires = int(time.time()) + self._ttl
        nonce = secrets.token_urlsafe(9)
        payload = f"{expires}.{nonce}.{self._digest}"
        return f"{payload}.{self._sign(payload)}"

    def verify(self, token: str | None) -> bool:
        if not token:
            return False
        parts = token.split(".")
        if len(parts) != 4:
            return False
        expires, nonce, digest, signature = parts
        payload = f"{expires}.{nonce}.{digest}"
        if not hmac.compare_digest(signature, self._sign(payload)):
            return False
        if not hmac.compare_digest(digest, self._digest):
            return False  # password changed since the cookie was issued
        try:
            return int(expires) > time.time()
        except ValueError:
            return False


def _parse_cookies(header: str | None) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for chunk in (header or "").split(";"):
        name, sep, value = chunk.strip().partition("=")
        if sep:
            cookies[name] = value
    return cookies


# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"OTPRelay/{__version__}"

    def __init__(self, *args, app: "WebApp", **kwargs) -> None:
        self.app = app
        super().__init__(*args, **kwargs)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def log_message(self, fmt: str, *args) -> None:
        log.debug("%s - %s", self.address_string(), fmt % args)

    # -- dispatch -----------------------------------------------------------
    def _dispatch(self, method: str) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/"):
                self._api(method, path, parse_qs(parsed.query))
            elif path.startswith("/voice/"):
                self._voice(method, path, parse_qs(parsed.query))
            elif method == "GET":
                self._static(path)
            else:
                self._json(405, {"error": "method not allowed"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.exception("request failed: %s %s", method, path)
            try:
                self._json(500, {"error": "internal error"})
            except OSError:
                pass

    # -- auth helpers -------------------------------------------------------
    def _token(self) -> str | None:
        return _parse_cookies(self.headers.get("Cookie")).get(_COOKIE)

    def _authed(self) -> bool:
        return self.app.sessions.verify(self._token())

    def _client_ip(self) -> str:
        if self.app.cfg.trust_proxy:
            forwarded = self.headers.get("X-Forwarded-For", "")
            if forwarded:
                return forwarded.split(",")[0].strip()
        return self.client_address[0]

    def _secure(self) -> bool:
        if self.app.tls:
            return True
        if self.app.cfg.trust_proxy:
            proto = self.headers.get("X-Forwarded-Proto", "")
            return proto.split(",")[0].strip().lower() == "https"
        return False

    # -- api ----------------------------------------------------------------
    def _api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        if path == "/api/session" and method == "GET":
            self._json(200, {"authenticated": self._authed()})
            return
        if path == "/api/login" and method == "POST":
            self._login()
            return
        if path == "/api/logout" and method == "POST":
            self._json(200, {"authenticated": False},
                       cookies=[self._cookie("", 0)])
            return
        if path == "/api/ingest" and method in ("GET", "POST"):
            self._ingest(query)
            return
        if not self._authed():
            self._json(401, {"error": "authentication required"})
            return

        if path == "/api/status" and method == "GET":
            self._json(200, self._status())
        elif path == "/api/codes" and method == "GET":
            self._codes(query)
        elif path == "/api/check" and method == "POST":
            self._check()
        elif path == "/api/manual" and method == "POST":
            self._manual()
        elif path == "/api/pause" and method == "POST":
            self.app.store.set_meta("paused", "1")
            self.app.events.publish({"type": "status"})
            self._json(200, self._status())
        elif path == "/api/resume" and method == "POST":
            self.app.store.set_meta("paused", "0")
            self.app.events.publish({"type": "status"})
            self._json(200, self._status())
        elif path == "/api/allowlist" and method == "GET":
            self._json(200, self._allowlist())
        elif path == "/api/allowlist" and method == "PUT":
            self._save_allowlist()
        elif path == "/api/allowlist" and method == "DELETE":
            self.app.bot.reset_allowlist()
            self._json(200, self._allowlist())
        elif path == "/api/settings" and method == "PUT":
            self._save_settings()
        elif path == "/api/call" and method == "POST":
            self._start_call()
        elif path == "/api/calls" and method == "GET":
            self._list_calls(query)
        elif path == "/api/telegram/test" and method == "POST":
            self._telegram_test()
        elif path == "/api/events" and method == "GET":
            self._events()
        else:
            self._json(404, {"error": "not found"})

    def _login(self) -> None:
        ip = self._client_ip()
        if self.app.rate_limited(ip):
            self._json(429, {"error": "too many attempts, wait a minute"},
                       headers=[("Retry-After", "60")])
            return
        body = self._body()
        password = str(body.get("password") or "")
        if not hmac.compare_digest(password, self.app.cfg.web_password):
            self.app.record_failure(ip)
            self._json(401, {"error": "wrong password"})
            return
        self.app.record_success(ip)
        token = self.app.sessions.issue()
        self._json(
            200,
            {"authenticated": True},
            cookies=[self._cookie(token, self.app.cfg.session_days * 86400)],
        )

    def _status(self) -> dict:
        store = self.app.store
        stats = store.stats()
        paused = store.get_meta("paused") == "1"
        return {
            "paused": paused,
            "source": self.app.cfg.source_label,
            "poll_interval": self.app.cfg.poll_interval,
            "stats": stats,
            "last_check": store.get_meta("last_check"),
            "telegram": {
                "configured": isinstance(self.app.bot.transport, TelegramClient),
                "bound": self.app.bot.chat_id is not None,
            },
            "allowlist": {
                "patterns": list(self.app.bot.allowlist()),
                "custom": store.get_meta("allowlist") is not None,
                "env": list(self.app.cfg.sender_allowlist),
            },
            "delete_after_min": self.app.cfg.delete_after_min,
            "ingest": {
                "url": "/api/ingest",
                "token": self.app.ingest_token,
            },
            "voice": {
                "configured": bool(self.app.voice and self.app.voice.configured),
                "tts": self.app.voice.tts_provider if self.app.voice else "",
                "missing": (
                    list(self.app.voice.missing)
                    if self.app.voice
                    else ["voice module"]
                ),
            },
            "settings": settings_from_config(self.app.cfg),
            "version": __version__,
        }

    def _codes(self, query: dict[str, list[str]]) -> None:
        try:
            limit = int(query.get("limit", ["20"])[0])
            offset = int(query.get("offset", ["0"])[0])
        except ValueError:
            self._json(400, {"error": "limit/offset must be integers"})
            return
        limit = max(1, min(limit, 50))
        offset = max(0, offset)
        records = self.app.store.codes_page(limit, offset)
        self._json(200, {
            "codes": [
                {
                    "id": r.message_id,
                    "code": r.code,
                    "bank": r.bank,
                    "confidence": r.confidence,
                    "received_at": r.received_at,
                    "created_at": r.created_at,
                    "forwarded_at": r.forwarded_at,
                    "subject": r.subject,
                }
                for r in records
            ]
        })

    def _check(self) -> None:
        try:
            forwarded = self.app.bot.check_mail()
        except Exception as exc:
            log.warning("manual check failed: %s", exc)
            self._json(502, {"error": f"mail check failed: {exc}"})
            return
        self._json(200, {"forwarded": forwarded, "stats": self.app.store.stats()})

    def _allowlist(self) -> dict:
        store = self.app.store
        return {
            "patterns": list(self.app.bot.allowlist()),
            "custom": store.get_meta("allowlist") is not None,
            "env": list(self.app.cfg.sender_allowlist),
        }

    def _save_allowlist(self) -> None:
        body = self._body()
        patterns = body.get("patterns")
        if not isinstance(patterns, list) or any(not isinstance(p, str) for p in patterns):
            self._json(400, {"error": "patterns must be a list of strings"})
            return
        self.app.bot.set_allowlist(patterns)
        self._json(200, self._allowlist())

    def _manual(self) -> None:
        body = self._body()
        text = str(body.get("text") or "").strip()
        if not text:
            self._json(400, {"error": "text is required"})
            return
        result = self.app.bot.ingest_text(
            "Manual entry", text, None, enforce_allowlist=False
        )
        self._json(200, result)

    def _save_settings(self) -> None:
        body = self._body()
        cfg = self.app.cfg
        updates: dict = {}
        for key, kind in SETTINGS_FIELDS.items():
            if key not in body:
                continue
            raw = body[key]
            if kind is int:
                if raw in ("", None):
                    if key == "telegram_chat_id":
                        updates[key] = None
                    continue
                try:
                    value = int(raw)
                except (TypeError, ValueError):
                    self._json(400, {"error": f"{key} must be a number"})
                    return
                if key == "imap_port" and not 1 <= value <= 65535:
                    self._json(400, {"error": "imap_port must be 1-65535"})
                    return
                updates[key] = value
            else:
                value = str(raw).strip()
                if len(value) > 500:
                    self._json(400, {"error": f"{key} is too long"})
                    return
                if key == "public_base_url":
                    value = value.rstrip("/")
                if key == "tts_provider":
                    value = value.lower()
                    if value not in ("", "azure", "elevenlabs"):
                        self._json(400, {"error": "tts_provider must be azure or elevenlabs"})
                        return
                if key == "web_password" and not value:
                    self._json(400, {"error": "web_password cannot be empty"})
                    return
                if key == "ingest_token" and not value:
                    self._json(400, {"error": "ingest_token cannot be empty"})
                    return
                updates[key] = value

        old = settings_from_config(cfg)
        for key, value in updates.items():
            setattr(cfg, key, value)

        cfg.telegram_api_base = cfg.telegram_api_base.rstrip("/")

        mail_keys = {"imap_host", "imap_port", "imap_user", "imap_password", "imap_folder"}
        if any(key in updates and updates[key] != old[key] for key in mail_keys):
            self.app.bot.source = make_source(cfg)
            if not cfg.maildir_dir:
                self.app.store.delete_meta("last_uid")

        if any(key in updates for key in ("telegram_token", "telegram_chat_id")):
            if "telegram_chat_id" in updates:
                self.app.bot.chat_id = updates["telegram_chat_id"]
            self.app.bot.transport = make_transport(cfg)
            self.app.bot.ensure_telegram_thread()

        if "ingest_token" in updates:
            self.app.ingest_token = cfg.ingest_token

        password_changed = "web_password" in updates and updates["web_password"] != old["web_password"]
        if password_changed:
            self.app.sessions = Sessions(
                self.app.secret, cfg.web_password, cfg.session_days
            )

        self.app.store.set_meta("settings", json.dumps(settings_from_config(cfg)))
        self.app.events.publish({"type": "status"})

        cookies = None
        if password_changed:
            cookies = [
                self._cookie(self.app.sessions.issue(), cfg.session_days * 86400)
            ]
        self._json(
            200,
            {
                "ok": True,
                "settings": settings_from_config(cfg),
                "voice": {
                    "configured": bool(self.app.voice and self.app.voice.configured),
                    "tts": self.app.voice.tts_provider if self.app.voice else "",
                },
            },
            cookies=cookies,
        )

    def _start_call(self) -> None:
        voice = self.app.voice
        if voice is None or not voice.configured:
            missing = voice.missing if voice else ["voice module"]
            self._json(409, {"error": "Voice calling isn't configured: " + ", ".join(missing)})
            return
        body = self._body()
        try:
            digits = int(body.get("digits") or 6)
        except (TypeError, ValueError):
            self._json(400, {"error": "digits must be a number"})
            return
        try:
            call = voice.start(
                str(body.get("kind") or "call"),
                str(body.get("phone") or ""),
                name=str(body.get("name") or ""),
                company=str(body.get("company") or ""),
                digits=digits,
                card_type=str(body.get("card_type") or "Visa"),
                last4=str(body.get("last4") or ""),
                script=str(body.get("script") or ""),
                chat_id=self.app.bot.chat_id,
            )
        except VoiceError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, {"call": self._call_json(call)})

    def _list_calls(self, query: dict[str, list[str]]) -> None:
        try:
            limit = int(query.get("limit", ["5"])[0])
        except ValueError:
            limit = 5
        limit = max(1, min(limit, 20))
        self._json(
            200, {"calls": [self._call_json(c) for c in self.app.store.recent_calls(limit)]}
        )

    @staticmethod
    def _call_json(call: dict) -> dict:
        result = dict(call)
        try:
            result["data"] = json.loads(result.get("data") or "{}")
        except (TypeError, ValueError):
            result["data"] = {}
        return result

    def _voice(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        voice = self.app.voice
        if voice is None:
            self._json(404, {"error": "voice is not enabled"})
            return

        if path.startswith("/voice/audio/"):
            if method != "GET":
                self._json(405, {"error": "method not allowed"})
                return
            file = voice.audio_path(path.rsplit("/", 1)[-1])
            if not file:
                self._json(404, {"error": "not found"})
                return
            data = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self._common_headers()
            self.end_headers()
            self.wfile.write(data)
            return

        if method != "POST":
            self._json(405, {"error": "method not allowed"})
            return
        body = self._body()
        call_id = query.get("call", [""])[0]
        if not call_id:
            self._xml("<Response><Say>Missing call id</Say></Response>", 400)
            return
        if self.app.cfg.twilio_auth_token and self.app.cfg.public_base_url:
            url = self.app.cfg.public_base_url + self.path
            if not voice.verify_signature(
                url, body, self.headers.get("X-Twilio-Signature", "")
            ):
                log.warning("invalid Twilio signature for %s", path)
                self._xml("<Response><Say>Invalid signature</Say></Response>", 403)
                return

        try:
            if path == "/voice/twiml":
                xml = voice.twiml(call_id, str(body.get("AnsweredBy") or ""))
            elif path == "/voice/gather":
                stage = query.get("stage", [""])[0]
                attempt = int(query.get("try", ["0"])[0] or 0)
                xml = voice.gather(
                    call_id, stage, str(body.get("Digits") or ""), attempt
                )
            elif path == "/voice/status":
                voice.status(call_id, body)
                self._empty()
                return
            elif path == "/voice/recording":
                voice.recording(call_id, body)
                self._empty()
                return
            else:
                self._json(404, {"error": "not found"})
                return
        except VoiceError as exc:
            self._xml(f"<Response><Say>{escape(str(exc))}</Say></Response>", 400)
            return
        except Exception:
            log.exception("voice callback failed")
            self._xml("<Response><Say>Internal error</Say></Response>", 500)
            return
        self._xml(xml)

    def _xml(self, xml: str, status: int = 200) -> None:
        payload = xml.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self._common_headers()
        self.end_headers()
        self.wfile.write(payload)

    def _empty(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self._common_headers()
        self.end_headers()

    def _ingest(self, query: dict[str, list[str]]) -> None:
        body = self._body()
        token = (
            self.headers.get("X-Ingest-Token")
            or str(body.get("token") or "")
            or query.get("token", [""])[0]
        )
        if not hmac.compare_digest(token, self.app.ingest_token):
            self._json(401, {"error": "invalid ingest token"})
            return

        def pick(*keys: str) -> str:
            for key in keys:
                if body.get(key) not in (None, ""):
                    return str(body[key])
            for key in keys:
                if query.get(key):
                    return query[key][0]
            return ""

        text = pick("text", "message", "content", "msg").strip()
        if not text:
            self._json(400, {"error": "text is required"})
            return
        sender = pick("sender", "from").strip() or "SMS"
        received = pick("received_at", "timestamp", "receivedStamp", "receive_time")
        if received and received.isdigit():
            received = datetime.fromtimestamp(
                int(received) / (1000 if len(received) > 10 else 1), timezone.utc
            ).isoformat(timespec="seconds")
        elif not received:
            received = None
        self._json(200, self.app.bot.ingest_text(sender, text, received))

    def _telegram_test(self) -> None:
        try:
            message_id = self.app.bot.send_test_message()
        except RuntimeError as exc:
            self._json(409, {"error": str(exc)})
            return
        except TelegramError as exc:
            self._json(502, {"error": f"Telegram error: {exc}"})
            return
        self._json(200, {"sent": True, "message_id": message_id})

    # -- SSE ----------------------------------------------------------------
    def _events(self) -> None:
        q = self.app.events.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self._common_headers()
            self.end_headers()
            self.close_connection = True
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            while True:
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                else:
                    data = json.dumps(event, separators=(",", ":"))
                    self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.app.events.unsubscribe(q)

    # -- static -------------------------------------------------------------
    def _static(self, path: str) -> None:
        root = self.app.web_root
        static_root = root / "static"
        cache = "public, max-age=3600"
        content_type: str | None = None
        if path in ("/", "/index.html"):
            file = root / "index.html"
            cache = "no-cache"
        elif path == "/sw.js":
            file = root / "sw.js"
            cache = "no-cache"
            content_type = "text/javascript; charset=utf-8"
        elif path == "/manifest.webmanifest":
            file = root / "manifest.webmanifest"
            cache = "no-cache"
            content_type = "application/manifest+json; charset=utf-8"
        elif path == "/favicon.ico":
            file = static_root / "icon-192.png"
            content_type = "image/png"
        elif path.startswith("/static/"):
            rel = path[len("/static/"):]
            file = (static_root / rel).resolve()
            if not file.is_relative_to(static_root.resolve()):
                self._json(404, {"error": "not found"})
                return
        else:
            if "." in path.rsplit("/", 1)[-1]:
                self._json(404, {"error": "not found"})
                return
            file = root / "index.html"
            cache = "no-cache"

        if not file.is_file():
            self._json(404, {"error": "not found"})
            return
        data = file.read_bytes()
        if content_type is None:
            content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type in (
                "application/javascript", "application/json", "image/svg+xml"
            ):
                content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self._common_headers()
        self.end_headers()
        self.wfile.write(data)

    # -- response helpers ---------------------------------------------------
    def _common_headers(self) -> None:
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; connect-src 'self'; manifest-src 'self'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Strict-Transport-Security", "max-age=15552000")
        self.send_header(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )

    def _cookie(self, value: str, max_age: int) -> str:
        parts = [f"{_COOKIE}={value}", "Path=/", "HttpOnly", "SameSite=Lax",
                 f"Max-Age={max_age}"]
        if self._secure():
            parts.append("Secure")
        return "; ".join(parts)

    def _json(self, status: int, obj: dict, cookies: list[str] | None = None,
              headers: list[tuple[str, str]] | None = None) -> None:
        payload = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if cookies:
            for cookie in cookies:
                self.send_header("Set-Cookie", cookie)
        for key, value in headers or []:
            self.send_header(key, value)
        self._common_headers()
        self.end_headers()
        self.wfile.write(payload)

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 1_000_000:
            raise ValueError("request body too large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        content_type = self.headers.get("Content-Type", "").lower()
        if "application/x-www-form-urlencoded" in content_type:
            return {
                key: values[0]
                for key, values in parse_qs(raw.decode("utf-8", "replace")).items()
            }
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# Application wrapper
# ---------------------------------------------------------------------------

class WebApp:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        bot: OTPBot,
        events: Events,
        voice: VoiceService | None = None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.bot = bot
        self.events = events
        self.voice = voice
        self.web_root = Path(__file__).resolve().parent / "webapp"
        self.tls = False
        self.server: ThreadingHTTPServer | None = None

        secret = cfg.secret_key or store.get_meta("web_secret")
        if not secret:
            secret = secrets.token_urlsafe(32)
            store.set_meta("web_secret", secret)
        self.secret = secret
        self.sessions = Sessions(secret, cfg.web_password, cfg.session_days)

        self.ingest_token = cfg.ingest_token or store.get_meta("ingest_token")
        if not self.ingest_token:
            self.ingest_token = secrets.token_urlsafe(24)
            store.set_meta("ingest_token", self.ingest_token)

        self._failures: dict[str, list[float]] = {}
        self._failure_lock = threading.Lock()

    # -- brute-force guard --------------------------------------------------
    def rate_limited(self, ip: str) -> bool:
        now = time.time()
        with self._failure_lock:
            recent = [t for t in self._failures.get(ip, []) if now - t < 60]
            self._failures[ip] = recent
            return len(recent) >= 5

    def record_failure(self, ip: str) -> None:
        with self._failure_lock:
            self._failures.setdefault(ip, []).append(time.time())

    def record_success(self, ip: str) -> None:
        with self._failure_lock:
            self._failures.pop(ip, None)

    # -- server -------------------------------------------------------------
    def make_server(self) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer(
            (self.cfg.web_host, self.cfg.web_port), partial(_Handler, app=self)
        )
        server.daemon_threads = True
        if self.cfg.tls_cert or self.cfg.tls_key:
            if not (self.cfg.tls_cert and self.cfg.tls_key):
                raise SystemExit("TLS_CERT and TLS_KEY must be set together")
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.cfg.tls_cert, self.cfg.tls_key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            self.tls = True
        self.server = server
        return server

    @property
    def url(self) -> str:
        scheme = "https" if self.tls else "http"
        host = self.cfg.web_host
        if host in ("0.0.0.0", "::"):
            host = "localhost"
        return f"{scheme}://{host}:{self.cfg.web_port}/"

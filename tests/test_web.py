import http.cookiejar
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from otpbot.app import OTPBot
from otpbot.config import Config, apply_saved_settings
from otpbot.events import Events
from otpbot.mailbox import RawMessage
from otpbot.store import Store
from otpbot.voice import VoiceError
from otpbot.web import WebApp


class FakeSource:
    def __init__(self, messages):
        self.messages = messages

    def fetch_new(self, last_uid):
        return self.messages


class FakeTransport:
    def __init__(self):
        self.sent = []

    def get_updates(self, offset, timeout=0):
        return []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))
        return len(self.sent)

    def delete_message(self, chat_id, message_id):
        pass


class FakeVoice:
    configured = True
    missing = []
    tts_provider = "elevenlabs"

    def __init__(self):
        self.started = None

    def start(self, kind, phone, **kwargs):
        if not phone.startswith("+"):
            raise VoiceError("phone must be in international format")
        self.started = (kind, phone, kwargs)
        return {
            "id": "c1",
            "kind": kind,
            "phone": phone,
            "status": "queued",
            "data": "{}",
            "code": None,
        }


def bank_mail(code="482913"):
    return RawMessage(
        uid=1,
        message_id="<web-test-1@bank.example>",
        sender="HSBC Alerts <alerts@hsbc.co.uk>",
        subject="Your one-time passcode",
        received_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        body=f"Your one-time passcode is {code}. It expires in 5 minutes.",
    )


class WebAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = Config(
            maildir_dir=root,
            db_path=root / "web.sqlite3",
            web_host="127.0.0.1",
            web_port=0,
            web_password="s3cret",
            ingest_token="ingest-secret",
            sender_allowlist=("@hsbc.co.uk",),
        )
        self.store = Store(self.cfg.db_path)
        self.source = FakeSource([bank_mail()])
        self.transport = FakeTransport()
        self.bot = OTPBot(self.cfg, self.store, self.source, self.transport, events=Events())
        self.voice = FakeVoice()
        self.web = WebApp(self.cfg, self.store, self.bot, self.bot.events, voice=self.voice)
        self.server = self.web.make_server()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.bot.stop()
        self.tmp.cleanup()

    def request(self, path, method="GET", payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers=headers
        )
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, response.read(), dict(response.headers)
        except urllib.error.HTTPError as error:
            try:
                return error.code, error.read(), dict(error.headers)
            finally:
                error.close()

    def login(self):
        status, body, _ = self.request("/api/login", "POST", {"password": "s3cret"})
        self.assertEqual(status, 200, body)

    def json(self, path, method="GET", payload=None):
        status, body, _ = self.request(path, method, payload)
        return status, json.loads(body or b"{}")

    def test_api_requires_auth(self):
        status, data = self.json("/api/status")
        self.assertEqual(status, 401)
        self.assertEqual(data["error"], "authentication required")

    def test_wrong_then_right_password(self):
        status, _ = self.json("/api/login", "POST", {"password": "nope"})
        self.assertEqual(status, 401)
        self.login()
        status, data = self.json("/api/status")
        self.assertEqual(status, 200)
        self.assertFalse(data["paused"])
        self.assertEqual(data["stats"]["codes"], 0)

    def test_check_relays_and_lists_codes(self):
        self.login()
        status, data = self.json("/api/check", "POST")
        self.assertEqual(status, 200)
        self.assertEqual(data["forwarded"], 1)
        status, data = self.json("/api/codes?limit=10")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["codes"]), 1)
        self.assertEqual(data["codes"][0]["code"], "482913")
        self.assertEqual(data["codes"][0]["bank"], "HSBC")
        self.assertIsNone(data["codes"][0]["forwarded_at"])

    def test_pause_and_resume(self):
        self.login()
        status, data = self.json("/api/pause", "POST")
        self.assertEqual(status, 200)
        self.assertTrue(data["paused"])
        status, data = self.json("/api/check", "POST")
        self.assertEqual(data["forwarded"], 0)
        status, data = self.json("/api/resume", "POST")
        self.assertFalse(data["paused"])

    def test_allowlist_override_and_reset(self):
        self.login()
        status, data = self.json("/api/allowlist", "PUT", {"patterns": ["@chase.com"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["patterns"], ["@chase.com"])
        self.assertTrue(data["custom"])

        status, data = self.json("/api/check", "POST")
        self.assertEqual(data["forwarded"], 0, "HSBC mail must be filtered out")
        self.assertEqual(self.store.stats()["codes"], 1)

        status, data = self.json("/api/allowlist", "DELETE")
        self.assertEqual(data["patterns"], ["@hsbc.co.uk"])
        self.assertFalse(data["custom"])

    def test_allowlist_validation(self):
        self.login()
        status, data = self.json("/api/allowlist", "PUT", {"patterns": "nope"})
        self.assertEqual(status, 400)

    def test_static_shell_and_manifest(self):
        status, body, headers = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"OTP Relay", body)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])

        status, body, headers = self.request("/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/manifest+json; charset=utf-8")
        manifest = json.loads(body)
        self.assertEqual(manifest["display"], "standalone")

        status, body, headers = self.request("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn(b"otp-relay-v10", body)

        status, body, headers = self.request("/static/icon-192.png")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/png")

    def test_ingest_sms_code(self):
        payload = {
            "token": "ingest-secret",
            "sender": "HSBC",
            "text": "Your OTP is 918273. Do not share it.",
            "received_at": "2026-12-16T10:00:00+00:00",
        }
        status, data = self.json("/api/ingest", "POST", payload)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["code"], "918273")

        status, data = self.json("/api/ingest", "POST", payload)
        self.assertEqual(status, 200)
        self.assertTrue(data["duplicate"])
        self.assertEqual(self.store.stats()["codes"], 1)

    def test_ingest_rejects_bad_token(self):
        status, data = self.json(
            "/api/ingest", "POST", {"token": "wrong", "text": "code 123456"}
        )
        self.assertEqual(status, 401)

    def test_ingest_token_in_query(self):
        status, body, _ = self.request(
            "/api/ingest?token=ingest-secret&from=HSBC&text=Your+code+is+445566"
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["code"], "445566")

    def test_manual_code_entry(self):
        self.login()
        status, data = self.json(
            "/api/manual", "POST", {"text": "Your OTP is 556677. Do not share it."}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["code"], "556677")
        status, data = self.json("/api/codes?limit=1")
        self.assertEqual(data["codes"][0]["code"], "556677")

    def test_manual_code_requires_text(self):
        self.login()
        status, data = self.json("/api/manual", "POST", {"text": "  "})
        self.assertEqual(status, 400)

    def test_save_settings_and_persist(self):
        self.login()
        status, data = self.json(
            "/api/settings",
            "PUT",
            {
                "twilio_from_number": "+15005550006",
                "public_base_url": "https://relay.example/",
                "tts_provider": "elevenlabs",
                "elevenlabs_api_key": "el-key",
                "elevenlabs_voice_id": "el-voice",
                "imap_user": "person@example.com",
                "imap_password": "app-password",
                "imap_host": "imap.gmail.com",
            },
        )
        self.assertEqual(status, 200, data)
        self.assertEqual(data["settings"]["public_base_url"], "https://relay.example")
        self.assertEqual(data["settings"]["tts_provider"], "elevenlabs")

        status, data = self.json("/api/status")
        self.assertEqual(data["settings"]["twilio_from_number"], "+15005550006")

        reloaded = Config(maildir_dir=Path(self.tmp.name), db_path=self.cfg.db_path)
        apply_saved_settings(reloaded, self.store)
        self.assertEqual(reloaded.twilio_from_number, "+15005550006")
        self.assertEqual(reloaded.elevenlabs_api_key, "el-key")
        self.assertEqual(reloaded.imap_user, "person@example.com")

    def test_save_settings_validation(self):
        self.login()
        status, data = self.json(
            "/api/settings", "PUT", {"tts_provider": "nope"}
        )
        self.assertEqual(status, 400, data)
        status, data = self.json("/api/settings", "PUT", {"imap_port": "99999"})
        self.assertEqual(status, 400, data)

    def test_save_settings_changes_password_session(self):
        self.login()
        status, data = self.json(
            "/api/settings", "PUT", {"web_password": "new-secret"}
        )
        self.assertEqual(status, 200, data)
        status, data = self.json("/api/status")
        self.assertEqual(status, 200, f"{data} (cookie should be reissued after password change)")
        status, _ = self.json("/api/login", "POST", {"password": "new-secret"})
        self.assertEqual(status, 200)

    def test_ingest_token_in_status(self):
        self.login()
        status, data = self.json("/api/status")
        self.assertEqual(data["ingest"]["url"], "/api/ingest")
        self.assertEqual(data["ingest"]["token"], "ingest-secret")
        self.assertTrue(data["voice"]["configured"])

    def test_start_voice_call(self):
        self.login()
        status, data = self.json(
            "/api/call",
            "POST",
            {
                "kind": "call",
                "phone": "+18081234567",
                "name": "John",
                "company": "Amazon",
                "digits": 6,
            },
        )
        self.assertEqual(status, 200, data)
        self.assertEqual(data["call"]["phone"], "+18081234567")
        self.assertEqual(self.voice.started[0], "call")
        self.assertEqual(self.voice.started[2]["digits"], 6)

    def test_start_voice_call_validation(self):
        self.login()
        status, data = self.json(
            "/api/call", "POST", {"kind": "call", "phone": "8081234567"}
        )
        self.assertEqual(status, 400, data)

    def test_logout_clears_session(self):
        self.login()
        status, _ = self.json("/api/logout", "POST")
        self.assertEqual(status, 200)
        status, _ = self.json("/api/status")
        self.assertEqual(status, 401)

    def test_login_rate_limit(self):
        for _ in range(5):
            status, _ = self.json("/api/login", "POST", {"password": "bad"})
            self.assertEqual(status, 401)
        status, data, headers = self.request(
            "/api/login", "POST", {"password": "s3cret"}
        )
        self.assertEqual(status, 429)
        self.assertEqual(headers["Retry-After"], "60")

    def test_sse_pushes_new_code(self):
        self.login()
        request = urllib.request.Request(self.base + "/api/events")
        response = self.opener.open(request, timeout=5)
        try:
            self.assertIn(b"retry:", response.readline())
            self.bot.events.publish(
                {"type": "code", "code": "918273", "bank": "HSBC", "message_id": "x"}
            )
            found = False
            for _ in range(6):
                line = response.readline()
                if b"918273" in line:
                    found = True
                    break
            self.assertTrue(found, "SSE payload should contain the published code")
        finally:
            response.close()


if __name__ == "__main__":
    unittest.main()

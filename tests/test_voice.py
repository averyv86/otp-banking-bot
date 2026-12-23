import base64
import hashlib
import hmac
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from otpbot.config import Config
from otpbot.store import Store
from otpbot.voice import VoiceService

TOKEN = "twilio-test-token"


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = Config(
            maildir_dir=root,
            db_path=root / "voice.sqlite3",
            web_password="x",
            public_base_url="https://example.test",
            twilio_account_sid="ACtest",
            twilio_auth_token=TOKEN,
            twilio_from_number="+15005550006",
        )
        self.store = Store(self.cfg.db_path)
        self.sent: list[tuple] = []
        self.voice = VoiceService(
            self.cfg,
            self.store,
            notifier=lambda chat, text, rec: self.sent.append((chat, text, rec)),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def make_call(self, kind="call", digits=6):
        self.store.create_call(
            id="c1",
            kind=kind,
            phone="+18081234567",
            name="John",
            company="Amazon",
            digits=digits,
            card_type="Visa",
            last4="",
            script=None,
            chat_id=42,
            status="queued",
            data="{}",
        )

    def test_twiml_has_gather_and_public_actions(self):
        self.make_call()
        xml = self.voice.twiml("c1")
        self.assertIn("<Gather", xml)
        self.assertIn('numDigits="1"', xml)
        self.assertIn("https://example.test/voice/gather?call=c1", xml)
        self.assertIn("press 1", xml)

    def test_press_one_then_code_completes(self):
        self.make_call()
        self.voice.twiml("c1")
        xml = self.voice.gather("c1", "press1", "1", 0)
        self.assertIn('numDigits="6"', xml)
        self.assertIn("verification code", xml)

        xml = self.voice.gather("c1", "code", "123456", 0)
        self.assertIn("<Hangup/>", xml)
        call = self.store.get_call("c1")
        self.assertEqual(call["status"], "completed")
        self.assertEqual(call["code"], "123456")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("OTP: 123456", self.sent[0][1])

    def test_extended_call_walks_every_stage(self):
        self.make_call(kind="xcall")
        self.voice.twiml("c1")
        self.voice.gather("c1", "press1", "1", 0)
        self.voice.gather("c1", "code", "123456", 0)
        self.voice.gather("c1", "cvv", "417", 0)
        self.voice.gather("c1", "pin", "8532", 0)
        self.voice.gather("c1", "dob", "03151985", 0)
        xml = self.voice.gather("c1", "ssn", "523456789", 0)
        self.assertIn("<Hangup/>", xml)
        data = self.store.get_call("c1")["data"]
        for value in ("123456", "417", "8532", "03151985", "523456789"):
            self.assertIn(value, data)

    def test_cvv_call_uses_cvv_length(self):
        self.make_call(kind="cvv", digits=3)
        xml = self.voice.twiml("c1")
        self.assertIn('numDigits="3"', xml)
        xml = self.voice.gather("c1", "cvv", "582", 0)
        self.assertIn("<Hangup/>", xml)

    def test_wrong_length_retries(self):
        self.make_call()
        self.voice.twiml("c1")
        self.voice.gather("c1", "press1", "1", 0)
        xml = self.voice.gather("c1", "code", "12", 0)
        self.assertIn("didn't get 6 digits", xml)
        self.assertIn("try=1", xml)

    def test_elevenlabs_provider_caches_audio(self):
        cfg = replace(
            self.cfg,
            tts_provider="elevenlabs",
            elevenlabs_api_key="key",
            elevenlabs_voice_id="voice",
            elevenlabs_model="eleven_turbo_v2_5",
        )
        voice = VoiceService(cfg, self.store)
        self.assertEqual(voice.tts_provider, "elevenlabs")
        voice._elevenlabs_tts = lambda text: b"ID3fake"
        url = voice._audio_url("Hello John")
        self.assertTrue(url.startswith("https://example.test/voice/audio/"))
        self.assertEqual(url, voice._audio_url("Hello John"))
        self.assertIsNotNone(voice.audio_path(url.rsplit("/", 1)[-1]))

    def test_signature(self):
        url = "https://example.test/voice/twiml?call=c1"
        params = {"CallSid": "CA123", "From": "+15005550006", "To": "+18081234567"}
        payload = url + "".join(f"{key}{params[key]}" for key in sorted(params))
        signature = base64.b64encode(
            hmac.new(TOKEN.encode(), payload.encode(), hashlib.sha1).digest()
        ).decode()
        self.assertTrue(self.voice.verify_signature(url, params, signature))
        self.assertFalse(self.voice.verify_signature(url, params, "nope"))

    def test_start_creates_call_without_network(self):
        self.voice._twilio_create = lambda call_id: {"sid": "CA1", "status": "queued"}
        call = self.voice.start(
            "call", "+18081234567", name="John", company="Amazon", digits=6, chat_id=7
        )
        self.assertEqual(call["sid"], "CA1")
        self.assertEqual(call["status"], "queued")
        self.assertEqual(self.store.get_call(call["id"])["sid"], "CA1")


if __name__ == "__main__":
    unittest.main()

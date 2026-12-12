import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from otpbot.app import OTPBot
from otpbot.config import Config
from otpbot.mailbox import RawMessage
from otpbot.store import Store


class FakeSource:
    def __init__(self, messages):
        self.messages = messages
        self.calls = 0

    def fetch_new(self, last_uid):
        self.calls += 1
        return self.messages if self.calls == 1 else []


class FakeTransport:
    def __init__(self):
        self.sent = []
        self.deleted = []

    def get_updates(self, offset, timeout=0):
        return []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))
        return len(self.sent)

    def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


def bank_mail(code_text="Your one-time passcode is 482913."):
    return RawMessage(
        uid=100,
        message_id="<msg-1@bank.example>",
        sender="HSBC Alerts <alerts@hsbc.co.uk>",
        subject="Your one-time passcode",
        received_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        body=code_text,
    )


class BotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(
            maildir_dir=Path(self.tmp.name),
            db_path=Path(self.tmp.name) / "test.sqlite3",
        )
        self.store = Store(self.cfg.db_path)
        self.transport = FakeTransport()

    def tearDown(self):
        self.tmp.cleanup()

    def make_bot(self, messages, bound_chat=None, allowlist=()):
        cfg = Config(
            maildir_dir=Path(self.tmp.name),
            db_path=self.cfg.db_path,
            telegram_chat_id=bound_chat,
            sender_allowlist=allowlist,
        )
        return OTPBot(cfg, self.store, FakeSource(messages), self.transport)

    def test_start_binds_first_chat(self):
        bot = self.make_bot([])
        bot.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": "/start"}})
        self.assertEqual(bot.chat_id, 42)
        self.assertEqual(self.store.get_meta("chat_id"), "42")
        self.assertIn("OTP relay is running", self.transport.sent[0][1])

    def test_foreign_chat_is_rejected(self):
        bot = self.make_bot([], bound_chat=42)
        bot.handle_update({"update_id": 1, "message": {"chat": {"id": 99}, "text": "/start"}})
        self.assertEqual(bot.chat_id, 42)
        self.assertIn("another chat", self.transport.sent[0][1])

    def test_code_is_forwarded_once(self):
        bot = self.make_bot([bank_mail()], bound_chat=42)
        self.assertEqual(bot.check_mail(), 1)
        self.assertEqual(len(self.transport.sent), 1)
        chat_id, text = self.transport.sent[0]
        self.assertEqual(chat_id, 42)
        self.assertIn("482913", text)
        self.assertIn("HSBC", text)

        self.assertEqual(bot.check_mail(), 0)
        self.assertEqual(len(self.transport.sent), 1)

    def test_pause_skips_polling(self):
        bot = self.make_bot([bank_mail()], bound_chat=42)
        self.store.set_meta("paused", "1")
        self.assertEqual(bot.check_mail(), 0)
        self.assertEqual(self.transport.sent, [])

    def test_last_command(self):
        bot = self.make_bot([bank_mail()], bound_chat=42)
        bot.check_mail()
        bot.handle_update({"update_id": 2, "message": {"chat": {"id": 42}, "text": "/last"}})
        self.assertIn("482913", self.transport.sent[-1][1])

    def test_demo_command(self):
        bot = self.make_bot([], bound_chat=42)
        bot.handle_update({"update_id": 3, "message": {"chat": {"id": 42}, "text": "/demo"}})
        self.assertIn("482913", self.transport.sent[-1][1])
        self.assertIn("sample", self.transport.sent[-1][1])

    def test_unknown_command(self):
        bot = self.make_bot([], bound_chat=42)
        bot.handle_update({"update_id": 4, "message": {"chat": {"id": 42}, "text": "/nope"}})
        self.assertIn("Unknown command", self.transport.sent[-1][1])

    def test_allowlisted_sender_is_relayed(self):
        bot = self.make_bot([bank_mail()], bound_chat=42, allowlist=("@hsbc.co.uk",))
        self.assertEqual(bot.check_mail(), 1)
        self.assertIn("482913", self.transport.sent[0][1])

    def test_unknown_sender_is_recorded_but_not_relayed(self):
        bot = self.make_bot([bank_mail()], bound_chat=42, allowlist=("@chase.com", "@enfactnotifications.com"))
        self.assertEqual(bot.check_mail(), 0)
        self.assertEqual(self.transport.sent, [])
        self.assertEqual(self.store.stats()["codes"], 1)
        record = self.store.recent_codes(1)[0]
        self.assertIsNone(record.forwarded_at)

    def test_anchored_domain_rejects_lookalike(self):
        mail = bank_mail()
        spoof = RawMessage(**{**mail.__dict__, "sender": "HSBC <alerts@hsbc.co.uk.evil.com>"})
        bot = self.make_bot([spoof], bound_chat=42, allowlist=("@hsbc.co.uk",))
        self.assertEqual(bot.check_mail(), 0)
        self.assertEqual(self.transport.sent, [])

    def test_anchored_domain_rejects_local_part_trick(self):
        mail = bank_mail()
        trick = RawMessage(**{**mail.__dict__, "sender": "hsbc.co.uk@evil.com"})
        bot = self.make_bot([trick], bound_chat=42, allowlist=("@hsbc.co.uk",))
        self.assertEqual(bot.check_mail(), 0)
        self.assertEqual(self.transport.sent, [])

    def test_allowlist_matches_processor_domain(self):
        mail = bank_mail()
        mail = RawMessage(**{**mail.__dict__, "sender": "Visa Secure <noreply@enfactnotifications.com>"})
        bot = self.make_bot([mail], bound_chat=42, allowlist=("@enfactnotifications.com",))
        self.assertEqual(bot.check_mail(), 1)
        self.assertIn("482913", self.transport.sent[0][1])


if __name__ == "__main__":
    unittest.main()

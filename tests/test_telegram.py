import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

from otpbot.telegram import TelegramClient, TelegramError


class _Handler(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = parse_qs(self.rfile.read(length).decode())
        _Handler.calls.append((self.path, body))
        if not self.path.startswith("/botTEST/"):
            payload = {"ok": False, "description": "Unauthorized"}
        elif self.path.endswith("/getMe"):
            payload = {"ok": True, "result": {"username": "test_bot"}}
        elif self.path.endswith("/getUpdates"):
            payload = {"ok": True, "result": []}
        elif self.path.endswith("/sendMessage"):
            payload = {"ok": True, "result": {"message_id": 7}}
        else:
            payload = {"ok": False, "description": "not found"}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TelegramClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Handler.calls = []
        self.client = TelegramClient("TEST", f"http://127.0.0.1:{self.port}")

    def test_get_me(self):
        self.assertEqual(self.client.get_me()["username"], "test_bot")

    def test_send_message(self):
        self.assertEqual(self.client.send_message(42, "hello"), 7)
        path, body = _Handler.calls[-1]
        self.assertTrue(path.endswith("/sendMessage"))
        self.assertEqual(body["chat_id"], ["42"])
        self.assertEqual(body["text"], ["hello"])

    def test_get_updates(self):
        self.assertEqual(self.client.get_updates(5, 1), [])
        _, body = _Handler.calls[-1]
        self.assertEqual(body["offset"], ["5"])

    def test_bad_token_raises(self):
        broken = TelegramClient("TEST", f"http://127.0.0.1:{self.port}/nope")
        with self.assertRaises(TelegramError):
            broken.get_me()


if __name__ == "__main__":
    unittest.main()

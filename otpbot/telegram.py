"""Telegram Bot API client (stdlib only) plus a console transport for demos."""

from __future__ import annotations

import json
import logging
import secrets
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, token: str, api_base: str = "https://api.telegram.org") -> None:
        self.base = f"{api_base.rstrip('/')}/bot{token}/"

    def _call(self, method: str, params: dict, timeout: float = 40) -> object:
        data = urllib.parse.urlencode(
            {k: v for k, v in params.items() if v is not None}
        ).encode()
        request = urllib.request.Request(
            self.base + method,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise TelegramError(f"{method}: HTTP {exc.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TelegramError(f"{method}: {exc}") from None
        if not payload.get("ok"):
            raise TelegramError(f"{method}: {payload.get('description')}")
        return payload.get("result")

    def get_me(self) -> dict:
        return self._call("getMe", {})  # type: ignore[return-value]

    def get_updates(self, offset: int, timeout: int = 25) -> list[dict]:
        result = self._call(
            "getUpdates",
            {"offset": offset, "timeout": timeout, "allowed_updates": '["message"]'},
            timeout=timeout + 15,
        )
        return result or []  # type: ignore[return-value]

    def send_message(self, chat_id: int, text: str) -> int | None:
        result = self._call(
            "sendMessage",
            {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"},
        )
        return (result or {}).get("message_id")  # type: ignore[union-attr]

    def send_audio(
        self, chat_id: int, path: str, caption: str = ""
    ) -> int | None:
        data = Path(path).read_bytes()
        boundary = "----otp" + secrets.token_hex(8)
        chunks: list[bytes] = []

        def field(name: str, value: str) -> None:
            chunks.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                f"{value}\r\n".encode()
            )

        field("chat_id", str(chat_id))
        if caption:
            field("caption", caption)
        chunks.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"audio\"; "
                f"filename=\"call.mp3\"\r\nContent-Type: audio/mpeg\r\n\r\n"
            ).encode()
            + data
            + b"\r\n"
        )
        chunks.append(f"--{boundary}--\r\n".encode())
        body = b"".join(chunks)
        request = urllib.request.Request(
            self.base + "sendAudio",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise TelegramError(f"sendAudio: HTTP {exc.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TelegramError(f"sendAudio: {exc}") from None
        if not payload.get("ok"):
            raise TelegramError(f"sendAudio: {payload.get('description')}")
        return (payload.get("result") or {}).get("message_id")

    def delete_message(self, chat_id: int, message_id: int) -> None:
        try:
            self._call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
        except TelegramError as exc:
            log.debug("deleteMessage failed: %s", exc)


class ConsoleTransport:
    """Prints outgoing messages; useful without a bot token."""

    def __init__(self) -> None:
        self._next_id = 1

    def get_updates(self, offset: int, timeout: int = 0) -> list[dict]:
        return []

    def send_message(self, chat_id: int | None, text: str) -> int:
        print(f"\n--- message to {chat_id if chat_id is not None else 'console'} ---\n{text}\n")
        message_id = self._next_id
        self._next_id += 1
        return message_id

    def delete_message(self, chat_id: int, message_id: int) -> None:
        print(f"(delete message {message_id} in chat {chat_id})")

    def send_audio(self, chat_id: int, path: str, caption: str = "") -> int:
        print(f"\n--- audio to {chat_id}: {path} ({caption}) ---\n")
        return 0


def make_transport(cfg) -> TelegramClient | ConsoleTransport:
    if cfg.transport == "telegram":
        return TelegramClient(cfg.telegram_token, cfg.telegram_api_base)
    return ConsoleTransport()

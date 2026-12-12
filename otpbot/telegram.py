"""Telegram Bot API client (stdlib only) plus a console transport for demos."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request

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


def make_transport(cfg) -> TelegramClient | ConsoleTransport:
    if cfg.transport == "telegram":
        return TelegramClient(cfg.telegram_token, cfg.telegram_api_base)
    return ConsoleTransport()

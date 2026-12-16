"""Mail sources: read-only IMAP and a local Maildir (for demos/tests)."""

from __future__ import annotations

import email
import hashlib
import imaplib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.utils import parsedate_to_datetime
from io import BytesIO
from pathlib import Path

from .parser import html_to_text

try:  # optional: only needed for PDF-attachment OTPs
    from pypdf import PdfReader
except ImportError:  # pragma: no cover - depends on environment
    PdfReader = None

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RawMessage:
    uid: int
    message_id: str
    sender: str
    subject: str
    received_at: str
    body: str


def _decode_header(value) -> str:
    if value is None:
        return ""
    try:
        return str(value).strip()
    except Exception:
        return ""


def _message_text(
    msg: email.message.EmailMessage,
    max_bytes: int,
    pdf_passwords: tuple[str, ...] = (),
) -> str:
    """Prefer text/plain; fall back to stripped HTML; add PDF attachment text."""
    parts = []
    try:
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_maintype() != "text":
                    continue
                if part.get_filename():
                    continue
                try:
                    content = part.get_content()
                except (LookupError, ValueError):
                    payload = part.get_payload(decode=True) or b""
                    content = payload.decode(part.get_content_charset() or "utf-8", "replace")
                if part.get_content_subtype() == "plain":
                    parts.append(content)
        else:
            content = msg.get_content()
            if msg.get_content_subtype() == "html":
                content = html_to_text(content)
            parts.append(content)
    except Exception as exc:  # malformed MIME
        log.debug("MIME parse issue: %s", exc)
        payload = msg.get_payload(decode=True) or b""
        if isinstance(payload, bytes):
            parts.append(payload.decode("utf-8", "replace"))

    text = "\n".join(p for p in parts if p)
    if not text.strip():
        html_part = None
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                html_part = part.get_payload(decode=True)
                break
        if html_part:
            charset = "utf-8"
            text = html_to_text(html_part.decode(charset, "replace"))

    # Some banks (e.g. Canara) send the code only inside a PDF attachment.
    for part in msg.walk():
        if part.get_content_type() != "application/pdf":
            continue
        data = part.get_payload(decode=True) or b""
        if not data:
            continue
        attachment = _pdf_text(data, pdf_passwords)
        if attachment:
            text = f"{text}\n{attachment}"
    return text[:max_bytes]


def _pdf_text(data: bytes, passwords: tuple[str, ...] = ()) -> str:
    if PdfReader is None:
        log.debug("pypdf not installed; skipping PDF attachment")
        return ""
    try:
        reader = PdfReader(BytesIO(data))
    except Exception as exc:
        log.debug("PDF parse failed: %s", exc)
        return ""
    if reader.is_encrypted:
        for password in ("", *passwords):
            try:
                if reader.decrypt(password):
                    break
            except Exception:
                continue
        else:
            log.warning("PDF is encrypted and none of the configured passwords worked")
            return ""
    chunks = []
    for page in reader.pages[:5]:
        try:
            chunks.append(page.extract_text() or "")
        except Exception:
            continue
    return "\n".join(c for c in chunks if c)


def _received_at(msg: email.message.EmailMessage) -> str:
    try:
        dt = parsedate_to_datetime(str(msg.get("date", "")))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _message_id(msg: email.message.EmailMessage, raw: bytes) -> str:
    mid = str(msg.get("message-id", "") or "").strip()
    if mid:
        return mid[:255]
    return "sha1:" + hashlib.sha1(raw).hexdigest()


def parse_message(
    uid: int,
    raw: bytes,
    max_bytes: int = 512 * 1024,
    pdf_passwords: tuple[str, ...] = (),
) -> RawMessage:
    msg = email.message_from_bytes(raw, policy=policy.default)
    sender = _decode_header(msg.get("from"))
    subject = _decode_header(msg.get("subject"))
    body = _message_text(msg, max_bytes, pdf_passwords)
    return RawMessage(
        uid=uid,
        message_id=_message_id(msg, raw),
        sender=sender[:200],
        subject=subject[:300],
        received_at=_received_at(msg),
        body=body,
    )


class ImapSource:
    """Read-only IMAP polling; tracks the highest UID it has seen."""

    def __init__(self, host: str, port: int, user: str, password: str,
                 folder: str = "INBOX", lookback_hours: int = 24,
                 max_email_bytes: int = 512 * 1024,
                 pdf_passwords: tuple[str, ...] = ()) -> None:
        self.host, self.port = host, port
        self.user, self.password = user, password
        self.folder = folder
        self.lookback_hours = lookback_hours
        self.max_email_bytes = max_email_bytes
        self.pdf_passwords = pdf_passwords

    def fetch_new(self, last_uid: int | None) -> list[RawMessage]:
        conn = imaplib.IMAP4_SSL(self.host, self.port, timeout=30)
        try:
            conn.login(self.user, self.password)
            typ, _ = conn.select(self.folder, readonly=True)
            if typ != "OK":
                raise RuntimeError(f"cannot select folder {self.folder!r}")

            if last_uid is None:
                since = (datetime.now(timezone.utc) - timedelta(hours=self.lookback_hours))
                criteria = f'(SINCE {since.strftime("%d-%b-%Y")})'
                typ, data = conn.uid("SEARCH", None, criteria)
            else:
                typ, data = conn.uid("SEARCH", None, f"UID {last_uid + 1}:*")
            if typ != "OK":
                raise RuntimeError("IMAP search failed")

            uids = sorted(int(x) for x in (data[0] or b"").split() if x.isdigit())
            if last_uid is not None:
                uids = [u for u in uids if u > last_uid]

            messages: list[RawMessage] = []
            for uid in uids[-50:]:
                typ, payload = conn.uid("FETCH", str(uid), "(RFC822)")
                if typ != "OK" or not payload or not isinstance(payload[0], tuple):
                    log.warning("could not fetch UID %s", uid)
                    continue
                try:
                    messages.append(
                        parse_message(uid, payload[0][1], self.max_email_bytes, self.pdf_passwords)
                    )
                except Exception as exc:
                    log.warning("could not parse UID %s: %s", uid, exc)
            return messages
        finally:
            try:
                conn.close()
            except Exception:
                pass
            try:
                conn.logout()
            except Exception:
                pass


class MaildirSource:
    """Scans new/ and cur/ of a Maildir; uses file mtime as the UID."""

    def __init__(self, root: Path, max_email_bytes: int = 512 * 1024,
                 pdf_passwords: tuple[str, ...] = ()) -> None:
        self.root = root
        self.max_email_bytes = max_email_bytes
        self.pdf_passwords = pdf_passwords

    def fetch_new(self, last_uid: int | None) -> list[RawMessage]:
        entries: list[tuple[int, Path]] = []
        for sub in ("new", "cur"):
            folder = self.root / sub
            if not folder.is_dir():
                continue
            for path in folder.iterdir():
                if not path.is_file() or path.name.startswith("."):
                    continue
                try:
                    uid = path.stat().st_mtime_ns
                except OSError:
                    continue
                if last_uid is None or uid > last_uid:
                    entries.append((uid, path))
        entries.sort()

        messages: list[RawMessage] = []
        for uid, path in entries:
            try:
                raw = path.read_bytes()
            except OSError as exc:
                log.warning("cannot read %s: %s", path.name, exc)
                continue
            try:
                messages.append(parse_message(uid, raw, self.max_email_bytes, self.pdf_passwords))
            except Exception as exc:
                log.warning("cannot parse %s: %s", path.name, exc)
        return messages


class NullSource:
    """No mailbox configured; codes arrive via POST /api/ingest."""

    def fetch_new(self, last_uid: int | None) -> list[RawMessage]:
        return []


def make_source(cfg) -> ImapSource | MaildirSource | NullSource:
    if cfg.maildir_dir:
        return MaildirSource(cfg.maildir_dir, cfg.max_email_bytes, cfg.pdf_passwords)
    if cfg.imap_host and cfg.imap_user:
        return ImapSource(
            cfg.imap_host, cfg.imap_port, cfg.imap_user, cfg.imap_password,
            cfg.imap_folder, cfg.initial_lookback_hours, cfg.max_email_bytes,
            cfg.pdf_passwords,
        )
    return NullSource()

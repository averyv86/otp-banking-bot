"""Heuristic extraction of one-time codes from bank emails.

The parser is deliberately conservative: a bare 4-8 digit number is only
accepted when it sits next to OTP vocabulary (or when it is the only
plausible code in the message). Amounts, card suffixes and years are
penalised so "transfer of INR 25,000" does not become the code.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

_DIGIT_MAP = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹०१२३४५६७८९",
    "012345678901234567890123456789",
)


def normalize_digits(text: str) -> str:
    """Map Arabic-Indic / Devanagari digits to ASCII."""
    return text.translate(_DIGIT_MAP)


def html_to_text(html: str) -> str:
    class _Extractor(HTMLParser):
        SKIP = {"script", "style", "head", "title"}
        BLOCK = {
            "br", "p", "div", "tr", "td", "th", "li", "ul", "ol",
            "h1", "h2", "h3", "h4", "table", "section", "article",
        }

        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.parts: list[str] = []
            self._skip = 0

        def handle_starttag(self, tag: str, attrs) -> None:
            if tag in self.SKIP:
                self._skip += 1
            elif tag in self.BLOCK:
                self.parts.append("\n")

        def handle_endtag(self, tag: str) -> None:
            if tag in self.SKIP and self._skip:
                self._skip -= 1
            elif tag in self.BLOCK:
                self.parts.append("\n")

        def handle_data(self, data: str) -> None:
            if not self._skip:
                self.parts.append(data)

    parser = _Extractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # malformed HTML: fall back to a crude strip
        return re.sub(r"<[^>]+>", " ", html)
    text = "".join(parser.parts)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = normalize_digits(text)
    text = text.replace("\xa0", " ").replace("\u200f", "").replace("\u200e", "")
    text = re.sub(r"[ \t]+", " ", text)
    return text


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ParsedOTP:
    code: str
    confidence: str  # "high" | "medium"
    score: float
    context: str
    bank: str

    @property
    def is_confident(self) -> bool:
        return self.confidence == "high"


# ---------------------------------------------------------------------------
# Recognition
# ---------------------------------------------------------------------------

_STRONG = re.compile(
    r"(?:otp|one[\s-]?time(?:\s+(?:password|passcode|pin|code))?|"
    r"verification\s+code|security\s+code|passcode|access\s+code|"
    r"authentication\s+code|confirmation\s+code|رمز\s+التحقق|رمز)",
    re.IGNORECASE,
)
_MEDIUM = re.compile(r"\b(?:code|pin)\b", re.IGNORECASE)

# 6-digit codes are often printed as "123 456" or "123-456".
_SPACED = re.compile(r"(?<!\d)(\d{3})[ \-](\d{3})(?!\d)")
_DIGITS = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")
_CODE_BEFORE = re.compile(r"(?:code|otp|passcode|pin|رمز)\D{0,25}$", re.IGNORECASE)
_IS_BEFORE = re.compile(r"(?:\bis|:|=)\s*$", re.IGNORECASE)
_CURRENCY_BEFORE = re.compile(
    r"(?:[$€£₹¥]|usd|eur|gbp|inr|aed|sgd|aud|cad|chf|jpy)\s*$", re.IGNORECASE
)
_CARD_BEFORE = re.compile(r"(?:ending(?:\s+in)?|last\s+4|ends\s+in)\D{0,5}$", re.IGNORECASE)
_YEAR = re.compile(r"^(?:19|20)\d{2}$")


def _window(text: str, start: int, end: int, before: int = 60, after: int = 50) -> str:
    return text[max(0, start - before): min(len(text), end + after)]


def _context(text: str, start: int, end: int) -> str:
    snippet = text[max(0, start - 40): min(len(text), end + 40)]
    return " ".join(snippet.split())


def _score_candidate(text: str, start: int, end: int, value: str, subject: str) -> float:
    before = text[max(0, start - 60):start]
    after = text[end:end + 50]
    window = _window(text, start, end)
    score = 0.0

    if _STRONG.search(window):
        score += 4.0
    elif _MEDIUM.search(before):
        score += 2.0

    if _CODE_BEFORE.search(before):
        score += 1.0
    if _IS_BEFORE.search(before):
        score += 1.0
    if len(value) == 6:
        score += 0.5

    if _CURRENCY_BEFORE.search(before):
        score -= 3.0
    if _CARD_BEFORE.search(before):
        score -= 2.0
    if len(value) == 4 and _YEAR.match(value):
        score -= 1.5
    if re.match(r"\d{1,2}[:/]\d{2}$", before):  # time or date fragment
        score -= 0.5
    if value in subject:
        score += 1.0
    return score


def extract_otp(body: str, subject: str = "", sender: str = "") -> ParsedOTP | None:
    """Return the most likely OTP in an email body, or None."""
    text = clean_text(body or "")
    subject = clean_text(subject or "")
    if not text.strip() and not subject.strip():
        return None

    haystack = f"{subject}\n{text}" if subject else text
    bank = detect_bank(sender) if sender else ""

    candidates: list[tuple[float, int, str, int, int]] = []
    seen: set[tuple[int, int]] = set()

    for match in _SPACED.finditer(haystack):
        code = match.group(1) + match.group(2)
        if _has_adjacent_digit(haystack, match.start(), match.end()):
            continue
        score = _score_candidate(haystack, match.start(), match.end(), code, subject)
        candidates.append((score, len(code), code, match.start(), match.end()))
        seen.add((match.start(), match.end()))

    for match in _DIGITS.finditer(haystack):
        if (match.start(), match.end()) in seen:
            continue
        value = match.group(1)
        score = _score_candidate(haystack, match.start(), match.end(), value, subject)
        candidates.append((score, len(value), value, match.start(), match.end()))

    if not candidates:
        return None

    candidates.sort(key=lambda c: (c[0], c[1] == 6, c[1]), reverse=True)
    score, _length, code, start, end = candidates[0]

    if score >= 5.0:
        confidence = "high"
    elif score >= 3.0:
        confidence = "medium"
    else:
        # Fallback: a lone 6-digit group with no competing context.
        six = [c for c in candidates if c[1] == 6]
        if len(six) == 1 and score >= -1.0:
            score, _, code, start, end = six[0]
            confidence = "medium"
        else:
            return None

    return ParsedOTP(
        code=code,
        confidence=confidence,
        score=round(score, 1),
        context=_context(haystack, start, end),
        bank=bank,
    )


def _has_adjacent_digit(text: str, start: int, end: int) -> bool:
    return (
        (start > 0 and text[start - 1].isdigit())
        or (end < len(text) and text[end].isdigit())
    )


# ---------------------------------------------------------------------------
# Bank detection
# ---------------------------------------------------------------------------

_KNOWN_BANKS = {
    "hsbc": "HSBC",
    "chase": "Chase",
    "hdfc": "HDFC Bank",
    "icici": "ICICI Bank",
    "sbi": "State Bank of India",
    "axis": "Axis Bank",
    "kotak": "Kotak Mahindra Bank",
    "barclays": "Barclays",
    "lloyds": "Lloyds Bank",
    "natwest": "NatWest",
    "monzo": "Monzo",
    "revolut": "Revolut",
    "citi": "Citi",
    "wellsfargo": "Wells Fargo",
    "bankofamerica": "Bank of America",
    "capitalone": "Capital One",
    "amex": "American Express",
    "dbs": "DBS",
    "ocbc": "OCBC",
    "uob": "UOB",
    "emiratesnbd": "Emirates NBD",
}


def detect_bank(sender: str) -> str:
    lowered = sender.lower()
    for key, name in _KNOWN_BANKS.items():
        if key in lowered:
            return name
    # Fall back to the display name, e.g. "HSBC Alerts <alerts@hsbc.co.uk>".
    display = re.sub(r"<[^>]*>", "", sender).strip().strip('"')
    display = re.sub(r"\s+(?:alerts?|notifications?|online|banking)$", "", display, flags=re.I)
    if display:
        return display[:40]
    domain = sender.split("@")[-1].split(">")[0]
    root = domain.split(".")[-2] if "." in domain else domain
    return root.capitalize()

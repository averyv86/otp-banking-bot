import unittest
from pathlib import Path

import otpbot
from otpbot.mailbox import parse_message
from otpbot.parser import extract_otp, html_to_text, normalize_digits

try:
    import pypdf  # noqa: F401
    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False

SAMPLES = Path(otpbot.__file__).resolve().parent / "samples"


def load(name: str):
    return parse_message(1, (SAMPLES / name).read_bytes())


class SampleEmailTests(unittest.TestCase):
    def test_hsbc_multipart_otp(self):
        msg = load("hsbc_otp.eml")
        otp = extract_otp(msg.body, msg.subject, msg.sender)
        self.assertIsNotNone(otp)
        self.assertEqual(otp.code, "482913")
        self.assertEqual(otp.confidence, "high")
        self.assertEqual(otp.bank, "HSBC")

    def test_hdfc_spaced_otp(self):
        msg = load("hdfc_transfer.eml")
        otp = extract_otp(msg.body, msg.subject, msg.sender)
        self.assertIsNotNone(otp)
        self.assertEqual(otp.code, "731066")
        self.assertEqual(otp.bank, "HDFC Bank")

    def test_chase_promo_has_no_code(self):
        msg = load("chase_offer.eml")
        self.assertIsNone(extract_otp(msg.body, msg.subject, msg.sender))

    def test_statement_has_no_code(self):
        msg = load("hdfc_statement.eml")
        self.assertIsNone(extract_otp(msg.body, msg.subject, msg.sender))

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_pdf_attachment_otp(self):
        msg = load("canara_otp.eml")
        otp = extract_otp(msg.body, msg.subject, msg.sender)
        self.assertIsNotNone(otp)
        self.assertEqual(otp.code, "918273")


class SyntheticTests(unittest.TestCase):
    def test_html_only_email(self):
        body = html_to_text(
            "<html><body><p>Your verification code is <b>908172</b>.</p></body></html>"
        )
        otp = extract_otp(body, "Sign-in code", "Bank <alerts@bank.example>")
        self.assertIsNotNone(otp)
        self.assertEqual(otp.code, "908172")

    def test_arabic_indic_digits(self):
        self.assertEqual(normalize_digits("٤٨٢٩١٣"), "482913")
        otp = extract_otp("رمز التحقق ٤٨٢٩١٣", "", "")
        self.assertIsNotNone(otp)
        self.assertEqual(otp.code, "482913")

    def test_amount_is_not_a_code(self):
        self.assertIsNone(extract_otp("Your transfer of INR 25,000 is complete.", "", ""))

    def test_card_suffix_is_not_a_code(self):
        self.assertIsNone(extract_otp("Your card ending in 4821 was used at a store.", "", ""))

    def test_year_is_not_a_code(self):
        self.assertIsNone(extract_otp("Statement for the year 2026 is ready.", "", ""))

    def test_bare_six_digit_code(self):
        otp = extract_otp("123456", "", "")
        self.assertIsNotNone(otp)
        self.assertEqual(otp.code, "123456")
        self.assertEqual(otp.confidence, "medium")

    def test_labeled_spaced_code(self):
        otp = extract_otp("Your code: 123 456", "", "")
        self.assertIsNotNone(otp)
        self.assertEqual(otp.code, "123456")


if __name__ == "__main__":
    unittest.main()

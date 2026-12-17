"""v2.1.4 ছবি থেকে ফোন নাম্বার: extraction + clipboard gate."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import phone_ocr
from phone_ocr import ClipboardImageGate, extract_phone


class ExtractPhoneTests(unittest.TestCase):
    def test_user_screenshot_text(self):
        text = ("Completed\nThanks for your order\n"
                "Order Number: BS12263794751517\n"
                "Order Date: Dec 15, 2026\n"
                "Phone: 01823881186\n"
                "Payment: Cash on delivery\nTotal 1485.00")
        self.assertEqual(extract_phone(text), "01823881186")

    def test_bangla_digits(self):
        self.assertEqual(extract_phone("ফোন: ০১৮২৩৮৮১১৮৬"),
                         "01823881186")

    def test_plus880_and_separators(self):
        self.assertEqual(extract_phone("+880 1823-881186"),
                         "01823881186")
        self.assertEqual(extract_phone("8801823881186"),
                         "01823881186")
        self.assertEqual(extract_phone("01823 881 186"),
                         "01823881186")

    def test_labelled_wins_over_hotline(self):
        text = "Hotline 09612345678\nPhone: 01712345678"
        # 096... is not a mobile prefix; labelled mobile wins anyway
        self.assertEqual(extract_phone(text), "01712345678")
        text = "Shop 01911111111\nMobile: 01822222222"
        self.assertEqual(extract_phone(text), "01822222222")

    def test_no_number_no_button(self):
        self.assertIsNone(extract_phone("Order BS12263794751517"))
        self.assertIsNone(extract_phone("Total 1485.00 shipping 110"))
        self.assertIsNone(extract_phone(""))
        self.assertIsNone(extract_phone(None))
        # landline / invalid prefix
        self.assertIsNone(extract_phone("Phone: 0212345678"))
        self.assertIsNone(extract_phone("01212345678"))

    def test_not_inside_longer_digit_run(self):
        self.assertIsNone(extract_phone("1018238811865"))

    def test_phone_from_png_mocked_ocr(self):
        phone = phone_ocr.phone_from_png(
            b"fake-png", ocr_file=lambda p: "Phone: 01823881186")
        self.assertEqual(phone, "01823881186")
        self.assertIsNone(phone_ocr.phone_from_png(
            b"fake", ocr_file=lambda p: "no number here"))
        self.assertIsNone(phone_ocr.phone_from_png(
            b"fake", ocr_file=lambda p: (_ for _ in ()).throw(OSError())))


class ClipboardGateTests(unittest.TestCase):
    def test_same_image_once_then_rearm(self):
        gate = ClipboardImageGate()
        self.assertTrue(gate.accept(b"img-a"))
        self.assertFalse(gate.accept(b"img-a"))   # duplicate copy
        self.assertTrue(gate.accept(b"img-b"))    # new image
        gate.note_non_image()                     # text copied
        self.assertTrue(gate.accept(b"img-b"))    # re-armed
        self.assertFalse(gate.accept(b""))
        self.assertFalse(gate.accept(None))


class SettingsTests(unittest.TestCase):
    def test_default_on_and_sanitised(self):
        import polish
        from engine import MODES
        self.assertTrue(polish.DEFAULT_SETTINGS["phone_ocr_enabled"])
        out = polish.sanitize_settings(
            {"phone_ocr_enabled": False}, MODES)
        self.assertFalse(out["phone_ocr_enabled"])


if __name__ == "__main__":
    unittest.main()

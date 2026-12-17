"""v2.1.6 ছবি থেকে ফোন নাম্বার: extraction + clipboard gate."""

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



class BundledTesseractTests(unittest.TestCase):
    """v2.1.6: bundled Tesseract first, Windows OCR fallback."""

    def _fake_bundle(self):
        import tempfile
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "tessdata"))
        open(os.path.join(d, "tesseract.exe"), "wb").close()
        open(os.path.join(d, "tessdata", "eng.traineddata"),
             "wb").close()
        return d

    def test_find_and_run_tesseract_first(self):
        from unittest import mock

        class Proc:
            returncode = 0
            stdout = "Phone: 01823881186\n"

        calls = []

        def runner(cmd, **kw):
            calls.append(cmd)
            return Proc()

        with mock.patch.dict(os.environ,
                             {"KOLOM_TESSERACT_DIR":
                              self._fake_bundle()}):
            found = phone_ocr.find_tesseract()
            self.assertIsNotNone(found)
            text = phone_ocr.ocr_image_file("shot.png",
                                            runner=runner)
        self.assertEqual(phone_ocr.extract_phone(text),
                         "01823881186")
        # Tesseract ran; PowerShell fallback never needed.
        self.assertTrue(calls[0][0].endswith("tesseract.exe"))
        self.assertIn("--psm", calls[0])
        self.assertFalse(any("powershell" in str(c) for c in calls))

    def test_digits_whitelist_second_pass(self):
        from unittest import mock

        class Proc:
            def __init__(self, out):
                self.returncode = 0
                self.stdout = out

        def runner(cmd, **kw):
            if any("tessedit_char_whitelist" in str(c)
                   for c in cmd):
                return Proc("01823881186")
            return Proc("garbled no digits")

        with mock.patch.dict(os.environ,
                             {"KOLOM_TESSERACT_DIR":
                              self._fake_bundle()}):
            text = phone_ocr.ocr_with_tesseract("shot.png",
                                                runner=runner)
        self.assertEqual(phone_ocr.extract_phone(text),
                         "01823881186")

    def test_windows_fallback_when_no_tesseract(self):
        from unittest import mock

        class Proc:
            returncode = 0
            stdout = "Phone: 01712345678\n"

        with mock.patch.dict(os.environ,
                             {"KOLOM_TESSERACT_DIR": "/nonexistent"}), \
                mock.patch.object(phone_ocr, "_candidate_tesseract_dirs",
                                  return_value=["/nonexistent"]):
            text = phone_ocr.ocr_image_file(
                "shot.png", runner=lambda cmd, **kw: Proc())
        self.assertEqual(phone_ocr.extract_phone(text),
                         "01712345678")


class AutoCopyTests(unittest.TestCase):
    """v2.1.6: copy image -> number auto-copied, popup confirms."""

    def test_popup_text(self):
        title, number, order, sub = phone_ocr.popup_lines("01823881186")
        self.assertEqual(title, "✓ নাম্বার কপি হয়েছে")
        self.assertEqual(number, "01823 881186")
        self.assertIsNone(order)
        self.assertIn("Ctrl+V", sub)
        self.assertEqual(phone_ocr.format_phone(""), "")

    def test_own_write_loop_guard(self):
        c = phone_ocr.AutoCopyCoordinator()
        c.note_own_write("01823881186")
        self.assertTrue(c.is_own_write("01823881186"))
        self.assertFalse(c.is_own_write("অন্য লেখা"))
        self.assertFalse(c.is_own_write(""))
        self.assertFalse(c.is_own_write(None))
        c.clear_own_write()
        self.assertFalse(c.is_own_write("01823881186"))

    def test_pending_image_not_lost(self):
        c = phone_ocr.AutoCopyCoordinator()
        self.assertTrue(c.begin(b"img-a"))       # OCR starts
        self.assertFalse(c.begin(b"img-b"))      # queued
        self.assertFalse(c.begin(b"img-c"))      # latest wins
        self.assertEqual(c.finish(), b"img-c")   # process next
        self.assertTrue(c.busy)
        self.assertIsNone(c.finish())
        self.assertFalse(c.busy)
        self.assertTrue(c.begin(b"img-d"))       # free again

    def test_auto_copy_flow_mocked_clipboard(self):
        # Simulate app flow: OCR -> coordinator -> clipboard write.
        clipboard = {}
        coord = phone_ocr.AutoCopyCoordinator()
        gate = ClipboardImageGate()
        png = b"screenshot-bytes"
        self.assertTrue(gate.accept(png))
        self.assertTrue(coord.begin(png))
        phone = phone_ocr.phone_from_png(
            png, ocr_file=lambda p: "Phone: 01823881186")
        self.assertIsNone(coord.finish())
        coord.note_own_write(phone)
        clipboard["text"] = phone                # auto-copy
        self.assertEqual(clipboard["text"], "01823881186")
        # Own write must not retrigger: it is text, gate re-arms
        # only for a genuinely new user image copy.
        self.assertTrue(coord.is_own_write(clipboard["text"]))
        title, number, _order, _sub = phone_ocr.popup_lines(phone)
        self.assertIn("কপি হয়েছে", title)
        self.assertIn("01823", number)


if __name__ == "__main__":
    unittest.main()

"""v2.1.7/v2.1.8: status bridge (localhost), copied-text phone, order ID."""

import json
import os
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import phone_ocr
import status_bridge
from status_bridge import (ClipboardTextGate, LatestPhoneStore,
                           StatusBridgeServer, phone_from_copied_text)


class OrderIdTests(unittest.TestCase):
    def test_user_screenshot(self):
        text = ("Completed\nThanks for your order\n"
                "Order Number: BS12263794751517\n"
                "Order Date: Dec 15, 2026\n"
                "Phone: 01823881186\nTotal 1485.00")
        self.assertEqual(phone_ocr.extract_order_id(text),
                         "BS12263794751517")
        self.assertEqual(phone_ocr.extract_phone(text), "01823881186")

    def test_labelled_generic(self):
        self.assertEqual(
            phone_ocr.extract_order_id("Order ID: DB301126PRSUQV"),
            "DB301126PRSUQV")
        self.assertEqual(
            phone_ocr.extract_order_id("অর্ডার আইডি: BS12345678901"),
            "BS12345678901")
        self.assertEqual(
            phone_ocr.extract_order_id("order id bs12345678901"),
            "BS12345678901")

    def test_bare_bs_token(self):
        self.assertEqual(
            phone_ocr.extract_order_id("আপনার BS98765432109 অর্ডার"),
            "BS98765432109")

    def test_no_false_positives(self):
        self.assertIsNone(phone_ocr.extract_order_id(""))
        self.assertIsNone(phone_ocr.extract_order_id(None))
        self.assertIsNone(phone_ocr.extract_order_id(
            "Order Date: Dec 15, 2026"))
        self.assertIsNone(phone_ocr.extract_order_id(
            "Phone: 01823881186"))
        self.assertIsNone(phone_ocr.extract_order_id(
            "Thanks for your order"))
        # phone after an order label is not an order ID
        self.assertIsNone(phone_ocr.extract_order_id(
            "Order: 01823881186"))

    def test_details_from_png(self):
        phone, order = phone_ocr.details_from_png(
            b"fake", ocr_file=lambda p:
            "Order Number: BS12263794751517\nPhone: 01823881186")
        self.assertEqual((phone, order),
                         ("01823881186", "BS12263794751517"))
        # order ID without phone stays silent (v2.1.6 behaviour)
        phone, order = phone_ocr.details_from_png(
            b"fake", ocr_file=lambda p: "Order ID: BS12263794751517")
        self.assertEqual((phone, order), (None, None))
        phone, order = phone_ocr.details_from_png(
            b"fake", ocr_file=lambda p: "Phone: 01823881186")
        self.assertEqual((phone, order), ("01823881186", None))

    def test_popup_lines_variants(self):
        title, number, order, sub = phone_ocr.popup_lines(
            "01823881186", "BS12263794751517", "image")
        self.assertEqual(title, "✓ নাম্বার কপি হয়েছে")
        self.assertIn("BS12263794751517", order)
        title, number, order, sub = phone_ocr.popup_lines(
            "01823881186", None, "text")
        self.assertEqual(
            title, "নাম্বার পেয়েছি — স্ট্যাটাস খোঁজা হচ্ছে")
        self.assertIsNone(order)
        self.assertIn("বদলানো হয়নি", sub)


class CopiedTextTests(unittest.TestCase):
    def test_extracts_phone_forms(self):
        self.assertEqual(phone_from_copied_text("আমার নাম্বার 01823881186"),
                         "01823881186")
        self.assertEqual(phone_from_copied_text("০১৮২৩৮৮১১৮৬"),
                         "01823881186")
        self.assertEqual(phone_from_copied_text("+880 1823-881186"),
                         "01823881186")

    def test_long_or_no_phone_ignored(self):
        self.assertIsNone(phone_from_copied_text("x" * 501 + "01823881186"))
        self.assertIsNone(phone_from_copied_text("কোনো নাম্বার নেই"))
        self.assertIsNone(phone_from_copied_text(""))
        self.assertIsNone(phone_from_copied_text(None))

    def test_gate_dedupe_and_rearm(self):
        now = [1000.0]
        gate = ClipboardTextGate(clock=lambda: now[0])
        self.assertEqual(gate.accept("নাম্বার 01823881186"), "01823881186")
        self.assertIsNone(gate.accept("নাম্বার 01823881186"))  # same again
        self.assertIsNone(gate.accept("অন্য লেখা"))
        # v2.1.8: intermediate text no longer re-arms the same
        # phone inside 2 minutes (saved-message restore bug)
        self.assertIsNone(gate.accept("নাম্বার 01823881186"))
        gate.note_other()
        self.assertIsNone(gate.accept("নাম্বার 01823881186"))
        now[0] += 121                       # window over: allowed
        self.assertEqual(gate.accept("অন্য লেখা ২"), None)
        self.assertEqual(gate.accept("নাম্বার 01823881186"), "01823881186")
        # a different phone is never suppressed
        self.assertEqual(gate.accept("নাম্বার 01912345678"), "01912345678")

    def test_saved_message_restore_never_republishes(self):
        """v2.1.8 bug: copy number text -> insert saved message
        (clipboard := message, paste, restore := number text)
        -> Enter.  The restore must not publish again."""
        import clipboard_guard
        import fast_insert
        now = [2000.0]
        gate = ClipboardTextGate(clock=lambda: now[0])
        copied = "আমার নাম্বার 01823881186"
        self.assertEqual(gate.accept(copied), "01823881186")  # 1st: ok
        gate.note_published("01823881186")

        class Clip:
            def __init__(self, text): self.text = text
            def get_text(self): return self.text
            def set_text(self, text): self.text = text

        class Timer:
            instances = []
            def __init__(self, delay, fn):
                self.fn, self.daemon = fn, False
                Timer.instances.append(self)
            def start(self): pass

        clip = Clip(copied)
        saved = "আসসালামু আলাইকুম স্যার, অর্ডার কনফার্ম হয়েছে।"
        path = fast_insert.insert_text_fast(
            saved, clipboard=clip, send_paste=lambda: None,
            send_batch=lambda e: None, timer_factory=Timer)
        self.assertEqual(path, "clipboard")
        # watcher sees the saved message on the clipboard
        self.assertIsNone(gate.accept(clip.text))
        Timer.instances[0].fn()             # restore previous
        self.assertEqual(clip.text, copied)
        # watcher sees the restored number text: own write + the
        # 2-minute suppression both block a republish
        self.assertTrue(clipboard_guard.is_own_write(clip.text))
        self.assertIsNone(gate.accept(clip.text))
        # ... and again on the next saved message + Enter
        fast_insert.insert_text_fast(
            saved, clipboard=clip, send_paste=lambda: None,
            send_batch=lambda e: None, timer_factory=Timer)
        self.assertIsNone(gate.accept(clip.text))
        Timer.instances[-1].fn()
        self.assertIsNone(gate.accept(clip.text))

    def test_image_publish_suppresses_text_restore(self):
        now = [3000.0]
        gate = ClipboardTextGate(clock=lambda: now[0])
        gate.note_published("01823881186")          # image source
        self.assertIsNone(gate.accept("01823881186"))   # restore
        now[0] += 121
        self.assertIsNone(gate.accept("অন্য"))
        self.assertEqual(gate.accept("01823881186"), "01823881186")

    def test_gate_ignores_own_writes(self):
        gate = ClipboardTextGate()
        saved = "কর্পোরেট অর্ডার: 01898878525"
        self.assertIsNone(gate.accept(saved, ignore={saved}))
        self.assertIsNone(gate.accept("01823881186",
                                      ignore={"01823881186"}))


class StoreTests(unittest.TestCase):
    def test_publish_payload(self):
        store = LatestPhoneStore(clock=lambda: 1700000000.5,
                                 id_factory=lambda: "abc123")
        self.assertIsNone(store.latest())
        payload = store.publish("01823881186", "BS12263794751517",
                                source="text")
        self.assertEqual(payload, {
            "phone": "01823881186", "order_id": "BS12263794751517",
            "ts": 1700000000500, "id": "abc123", "source": "text"})
        self.assertEqual(store.latest(), payload)
        # copy, not the live dict
        payload["phone"] = "x"
        self.assertEqual(store.latest()["phone"], "01823881186")
        self.assertIsNone(store.publish(""))


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.server = StatusBridgeServer(port=0)   # ephemeral
        self.assertTrue(self.server.start())
        self.port = self.server._server.server_address[1]

    def tearDown(self):
        self.server.stop()

    def _get(self, path):
        with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, dict(r.headers), json.loads(r.read())

    def test_endpoints(self):
        status, headers, body = self._get("/health")
        self.assertEqual((status, body["ok"]), (200, True))
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

        status, _h, body = self._get("/latest-phone")
        self.assertIsNone(body["phone"])           # nothing yet

        self.server.publish("01823881186", "BS12263794751517",
                            source="image")
        status, _h, body = self._get("/latest-phone")
        self.assertEqual(body["phone"], "01823881186")
        self.assertEqual(body["order_id"], "BS12263794751517")
        self.assertEqual(body["source"], "image")
        self.assertTrue(body["id"] and body["ts"] > 0)

    def test_unknown_and_write_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/settings")
        self.assertEqual(ctx.exception.code, 404)
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/latest-phone",
            data=b"{}", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 405)

    def test_port_conflict_graceful(self):
        logs = []
        other = StatusBridgeServer(port=self.port, log=logs.append)
        self.assertFalse(other.start())            # no crash
        self.assertTrue(logs and "unavailable" in logs[0])
        other.stop()


class SettingsTests(unittest.TestCase):
    def test_default_on_and_sanitised(self):
        import polish
        from engine import MODES
        self.assertTrue(polish.DEFAULT_SETTINGS["status_bridge_enabled"])
        out = polish.sanitize_settings(
            {"status_bridge_enabled": False}, MODES)
        self.assertFalse(out["status_bridge_enabled"])
        self.assertTrue(polish.sanitize_settings({}, MODES)
                        ["status_bridge_enabled"])


if __name__ == "__main__":
    unittest.main()

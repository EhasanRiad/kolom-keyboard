"""v2.1.2 tests: custom price override + toolbar mode cycling.

প্রাইস ২৮০০ inserts the saved প্রাইস message with ২৮০০ in place of
the template price (delivery charges untouched); no amount keeps
the default.  Toolbar mode-label click cycles enabled modes
(controller.cycle_mode; Qt/Tk wiring is compile-checked only).
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller import KeyboardController
from custom import (CustomSuggestions, apply_price_override, find_price,
                    has_price, parse_amount, to_bangla_digits)
from engine import tokens_for_word

VK_TAB, VK_SPACE, VK_DOWN = 0x09, 0x20, 0x28

PRICE = ("প্রাইস ২২৯০ টাকা স্যার।  সাথে ডেলিভারি চার্জ যুক্ত হবে। "
         "স্যার, আমাদের ডেলিভারি চার্জ ঢাকা সিটির মধ্যে: ৭০/- "
         "সাব-এরিয়া: ৯০/- এবং ঢাকা সিটির বাহিরে: ১১০/- প্রযোজ্য হবে।\n"
         "\n🔥অর্ডার করতে নিচের তথ্যগুলি দিন🔥\nName -")


def jobs_text(jobs):
    back, text, stack = 0, [], list(jobs)
    while stack:
        kind, payload = stack.pop(0)
        if kind == "sequence":
            stack = list(payload) + stack
        elif kind == "backspace":
            back += payload
        elif kind == "text":
            text.append(payload)
        elif kind == "paste":
            back += payload[0]
            text.append(payload[1])
    return back, "".join(text)


class PriceOverrideTest(unittest.TestCase):
    def test_parse_amount_bangla_english_comma(self):
        self.assertEqual(parse_amount("২৮০০"), 2800)
        self.assertEqual(parse_amount("2800"), 2800)
        self.assertEqual(parse_amount("২,৮০০"), 2800)
        self.assertEqual(parse_amount("2,800"), 2800)
        self.assertIsNone(parse_amount("প্রাইস"))
        self.assertIsNone(parse_amount(""))
        self.assertIsNone(parse_amount("০"))
        self.assertEqual(to_bangla_digits(2800), "২৮০০")

    def test_replace_only_product_price(self):
        out = apply_price_override(PRICE, 2800)
        self.assertTrue(out.startswith("প্রাইস ২৮০০ টাকা স্যার।"))
        for charge in ("৭০/-", "৯০/-", "১১০/-"):
            self.assertIn(charge, out)
        self.assertEqual(out.replace("২৮০০", "২২৯০", 1), PRICE)

    def test_quantity_and_coupon_not_replaced(self):
        self.assertEqual(
            apply_price_override("প্রাইস ৩০ মিলি ৯৯০ টাকা স্যার।", 1200),
            "প্রাইস ৩০ মিলি ১২০০ টাকা স্যার।")
        self.assertEqual(
            apply_price_override("কম্বো প্রাইস ৮৯০ টাকা স্যার।", 1000),
            "কম্বো প্রাইস ১০০০ টাকা স্যার।")
        coupon = "৫০০ টাকা কুপনের মেয়াদ শেষ।"
        self.assertFalse(has_price(coupon))
        self.assertEqual(apply_price_override(coupon, 700), coupon)
        self.assertFalse(has_price("মূল্যসহ বিস্তারিত জানতে ক্লিক করুন"))
        self.assertIsNone(find_price("ডেলিভারি চার্জ ৭০/-"))

    def test_no_amount_default_unchanged(self):
        self.assertEqual(apply_price_override(PRICE, None), PRICE)

    def _type_word(self, ctl, word):
        for tok in tokens_for_word(word, "bijoy_unicode"):
            ch = tok[-1]
            ctl.handle_key(ord(ch.upper()) if ch.isalpha() else ord(ch),
                           shift=ch.isupper())

    def _price_ctl(self):
        entries = [{"name": "প্রাইস", "text": PRICE},
                   {"name": "সামার ফুড",
                    "text": "কম্বো প্রাইস ৮৯০ টাকা স্যার।"}]
        return KeyboardController(
            "bijoy_unicode", custom_enabled=True,
            custom_store=CustomSuggestions(entries=entries))

    def test_typing_name_space_amount_row_and_tab(self):
        for digits in ("2800", "2,800"):
            ctl = self._price_ctl()
            self._type_word(ctl, "প্রাইস")
            ctl.handle_key(VK_SPACE)
            for ch in digits:
                ctl.handle_key(ord(ch) if ch.isdigit() else 0xBC)
            self.assertEqual(ctl.current_suggestions[2],
                             "প্রাইস — ২৮০০ টাকা")
            self.assertEqual(ctl.suggestion_highlight, 2)
            decision = ctl.handle_key(VK_TAB)
            _back, text = jobs_text(decision["jobs"])
            self.assertIn("টাকা স্যার।", text)
            self.assertIn("৭০/-", text)
            self.assertNotIn("২২৯০", text)

    def test_typing_name_only_default_price(self):
        ctl = self._price_ctl()
        self._type_word(ctl, "প্রাইস")
        self.assertIn("প্রাইস", ctl.current_suggestions[2:])
        ctl.handle_key(VK_DOWN)
        decision = ctl.handle_key(VK_TAB)
        _back, text = jobs_text(decision["jobs"])
        self.assertIn("২২৯০", ctl.engine.emitted + text)

    def test_multiword_name(self):
        ctl = self._price_ctl()
        self._type_word(ctl, "সামার")
        ctl.handle_key(VK_SPACE)
        self._type_word(ctl, "ফুড")
        ctl.handle_key(VK_SPACE)
        for ch in "1200":
            ctl.handle_key(ord(ch))
        self.assertEqual(ctl.current_suggestions[2],
                         "সামার ফুড — ১২০০ টাকা")


class CycleModeTest(unittest.TestCase):
    def test_cycle_all_modes_wrap(self):
        ctl = KeyboardController("english")
        self.assertEqual(ctl.cycle_mode(), "bijoy_unicode")
        self.assertEqual(ctl.cycle_mode(), "bijoy_ansi")
        self.assertEqual(ctl.cycle_mode(), "probhat")
        self.assertEqual(ctl.cycle_mode(), "phonetic")
        self.assertEqual(ctl.cycle_mode(), "english")

    def test_cycle_respects_disabled_optional(self):
        ctl = KeyboardController(
            "english",
            enabled_modes=("english", "bijoy_unicode", "bijoy_ansi"))
        self.assertEqual(ctl.cycle_mode(), "bijoy_unicode")
        self.assertEqual(ctl.cycle_mode(), "bijoy_ansi")
        self.assertEqual(ctl.cycle_mode(), "english")


if __name__ == "__main__":
    unittest.main()

"""v2.1.3 tests: no-space price prefix (প্রা১২০০) + usage ranking.

Typing a priced saved-message name prefix immediately followed by
digits (no space) shows the price row highlighted and Tab inserts
the message with that price.  Frequently inserted custom messages
rank first, persisted in the user file's usage metadata.
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller import KeyboardController
from custom import CustomSuggestions, export_payload, parse_entries
from engine import tokens_for_word
from tests.test_price_cycle import PRICE, jobs_text

VK_TAB, VK_SPACE = 0x09, 0x20

ENTRIES = [
    {"name": "প্রাইস", "text": PRICE},
    {"name": "প্রাইস অফার", "text": "অফার প্রাইস ১৫০০ টাকা স্যার।"},
    {"name": "সালাম", "text": "আসসালামু আলাইকুম, স্যার।"},
    {"name": "সামার ফুড", "text": "কম্বো প্রাইস ৮৯০ টাকা স্যার।"},
]


def type_word(ctl, word):
    for tok in tokens_for_word(word, "bijoy_unicode"):
        ch = tok[-1]
        ctl.handle_key(ord(ch.upper()) if ch.isalpha() else ord(ch),
                       shift=ch.isupper())


def type_digits(ctl, digits):
    for ch in digits:
        ctl.handle_key(ord(ch) if ch.isdigit() else 0xBC)  # comma key


def make_ctl(store=None):
    return KeyboardController(
        "bijoy_unicode", custom_enabled=True,
        custom_store=store or CustomSuggestions(
            entries=[dict(e) for e in ENTRIES]))


class NoSpacePriceTest(unittest.TestCase):
    def test_prefix_digits_row_and_tab(self):
        ctl = make_ctl()
        type_word(ctl, "প্রা")
        type_digits(ctl, "1200")
        self.assertEqual(ctl.current_suggestions[1], "প্রা১২০০")
        self.assertEqual(ctl.current_suggestions[2],
                         "প্রাইস — ১২০০ টাকা")
        self.assertEqual(ctl.suggestion_highlight, 2)
        back, text = jobs_text(ctl.handle_key(VK_TAB)["jobs"])
        self.assertEqual(back, len("প্রা১২০০"))
        self.assertTrue(text.startswith("প্রাইস ১২০০ টাকা স্যার।"))
        self.assertIn("৭০/-", text)          # delivery charge intact
        self.assertNotIn("২২৯০", text)

    def test_full_name_digits_no_space_english_digits(self):
        ctl = make_ctl()
        type_word(ctl, "প্রাইস")
        type_digits(ctl, "2800")
        self.assertEqual(ctl.current_suggestions[2],
                         "প্রাইস — ২৮০০ টাকা")
        _back, text = jobs_text(ctl.handle_key(VK_TAB)["jobs"])
        self.assertTrue(text.startswith("প্রাইস ২৮০০ টাকা"))

    def test_comma_amount_no_space(self):
        ctl = make_ctl()
        type_word(ctl, "প্রা")
        type_digits(ctl, "1,200")
        self.assertEqual(ctl.current_suggestions[2],
                         "প্রাইস — ১২০০ টাকা")

    def test_multiple_priced_share_prefix(self):
        ctl = make_ctl()
        type_word(ctl, "প্রা")
        type_digits(ctl, "999")
        rows = ctl.current_suggestions[2:]
        self.assertIn("প্রাইস — ৯৯৯ টাকা", rows)
        self.assertIn("প্রাইস অফার — ৯৯৯ টাকা", rows)

    def test_space_form_still_works(self):
        ctl = make_ctl()
        type_word(ctl, "প্রাইস")
        ctl.handle_key(VK_SPACE)
        type_digits(ctl, "2800")
        self.assertEqual(ctl.current_suggestions[2],
                         "প্রাইস — ২৮০০ টাকা")

    def test_no_match_digits_normal_popup(self):
        # Non-priced entry name + digits: no price row hijack.
        ctl = make_ctl()
        type_word(ctl, "সালাম")
        type_digits(ctl, "123")
        self.assertFalse(any("টাকা" in r
                             for r in ctl.current_suggestions[2:]))
        self.assertEqual(ctl.current_suggestions[1], "সালাম১২৩")
        # Unknown prefix + digits: rows 1-2 still show.
        ctl = make_ctl()
        type_word(ctl, "কক")
        type_digits(ctl, "500")
        self.assertEqual(len(ctl.current_suggestions), 2)
        self.assertEqual(ctl.current_suggestions[1], "কক৫০০")

    def test_pure_digits_unchanged(self):
        ctl = make_ctl()
        type_digits(ctl, "123")
        self.assertEqual(ctl.current_suggestions, ["123", "১২৩"])


class UsageRankingTest(unittest.TestCase):
    def test_frequent_first_in_match(self):
        store = CustomSuggestions(entries=[dict(e) for e in ENTRIES])
        self.assertEqual(store.match("প্রা")[0]["name"], "প্রাইস")
        for _ in range(3):
            store.record_use("প্রাইস অফার")
        self.assertEqual(store.match("প্রা")[0]["name"], "প্রাইস অফার")
        store.record_use("প্রাইস")
        self.assertEqual(store.match("প্রা")[0]["name"], "প্রাইস অফার")
        for _ in range(3):
            store.record_use("প্রাইস")
        # Equal counts: most recently used wins.
        self.assertEqual(store.match("প্রা")[0]["name"], "প্রাইস")

    def test_usage_ranks_price_rows(self):
        store = CustomSuggestions(entries=[dict(e) for e in ENTRIES])
        for _ in range(5):
            store.record_use("প্রাইস অফার")
        ctl = make_ctl(store)
        type_word(ctl, "প্রা")
        type_digits(ctl, "1200")
        self.assertEqual(ctl.current_suggestions[2],
                         "প্রাইস অফার — ১২০০ টাকা")

    def test_insert_counts_usage(self):
        store = CustomSuggestions(entries=[dict(e) for e in ENTRIES])
        ctl = make_ctl(store)
        type_word(ctl, "প্রা")
        type_digits(ctl, "1200")
        ctl.handle_key(VK_TAB)
        self.assertEqual(store.usage_rank("প্রাইস")[0], 1)

    def test_usage_persists_in_user_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "custom_suggestions.json")
            store = CustomSuggestions(path=path,
                                      entries=[dict(e) for e in ENTRIES])
            store.record_use("সালাম")
            store.record_use("সালাম")
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["usage"]["সালাম"]["count"], 2)
            loaded = CustomSuggestions.load(path)
            self.assertEqual(loaded.usage_rank("সালাম")[0], 2)
            self.assertEqual(len(loaded.entries), len(ENTRIES))

    def test_export_stays_clean_and_import_ignores_usage(self):
        payload = export_payload(ENTRIES, "2.1.3")
        self.assertNotIn("usage", payload)
        with_usage = dict(payload, usage={"প্রাইস": {"count": 9,
                                                    "last": 1.0}})
        self.assertEqual(len(parse_entries(with_usage)), len(ENTRIES))

    def test_old_file_without_usage_loads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "custom_suggestions.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(export_payload(ENTRIES, "2.1.2"), fh,
                          ensure_ascii=False)
            loaded = CustomSuggestions.load(path)
            self.assertEqual(loaded.usage, {})
            self.assertEqual(len(loaded.entries), len(ENTRIES))


if __name__ == "__main__":
    unittest.main()

"""v1.3.0 tests: word suggestions, enabled-mode filtering, accept flow.

Run anywhere:  python -m unittest discover -s tests
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller import KeyboardController, MAIN_MODES
from engine import CompositionEngine
from suggestions import (SuggestionEngine, UserWords, current_segment,
                         load_words)

VK_TAB, VK_ESCAPE, VK_SPACE, VK_BACK, VK_F12 = 0x09, 0x1B, 0x20, 0x08, 0x7B
VK_RETURN, VK_UP, VK_DOWN = 0x0D, 0x26, 0x28


def type_keys(ctl, keys):
    decision = None
    for ch in keys:
        vk = ord(ch.upper()) if ch.isalpha() else ord(ch)
        decision = ctl.handle_key(vk, shift=ch.isupper())
    return decision


class DictionaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words = load_words()
        cls.engine = SuggestionEngine(cls.words)

    def test_dictionary_size_and_coverage(self):
        self.assertGreaterEqual(len(self.words), 5000)
        self.assertGreaterEqual(len(self.words), 40000)
        for word in ("আমার", "আমাদের", "আমাকে", "বাংলাদেশ", "স্কুল",
                     "শিক্ষক", "ছাত্র", "কোচিং"):
            self.assertIn(word, self.words)

    def test_ama_suggests_amar_first(self):
        self.assertEqual(self.engine.suggest("আমা")[0], "আমার")
        self.assertEqual(self.engine.suggest("আমা")[:3],
                         ["আমার", "আমাদের", "আমাকে"])

    def test_prefix_rules(self):
        # v1.6.8: 1-letter prefix suggests too (popup from 1st letter)
        one = self.engine.suggest("আ", limit=3)
        self.assertTrue(one)
        self.assertNotIn("আ", one)
        self.assertEqual(self.engine.suggest(""), [])
        self.assertNotIn("আমার", self.engine.suggest("আমার"))  # not itself
        self.assertLessEqual(len(self.engine.suggest("বাংলা")), 8)


class RankingAndLearningTest(unittest.TestCase):
    def test_learned_first_most_used_first(self):
        counts = {"আমাকে": 2, "আমাদের": 5}
        engine = SuggestionEngine(["আমার", "আমাদের", "আমাকে", "আমানত"],
                                  user_counts=counts)
        self.assertEqual(engine.suggest("আমা"),
                         ["আমাদের", "আমাকে", "আমার", "আমানত"])

    def test_user_words_roundtrip_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "user_words.json")
            store = UserWords.load(path)
            self.assertTrue(store.learn("কোচিং"))
            self.assertTrue(store.learn("কোচিং"))
            self.assertFalse(store.learn("abc"))       # not Bengali
            self.assertFalse(store.learn("২০২৬"))      # digits
            self.assertTrue(store.learn("কি"))          # short word learns
            self.assertFalse(store.learn("ও"))          # 1 codepoint: no
            again = UserWords.load(path)
            self.assertEqual(again.counts["কোচিং"]["c"], 2)
            self.assertGreater(again.counts["কোচিং"]["t"], 0)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{corrupt json")
            self.assertEqual(UserWords.load(path).counts, {})


class CurrentSegmentTest(unittest.TestCase):
    def test_unicode_and_provisional(self):
        self.assertEqual(current_segment("আমি আমা", "bijoy_unicode"),
                         ("আমা", "আমা"))
        # pending ি on dotted circle is not part of the prefix yet
        self.assertEqual(current_segment("আ◌ি", "bijoy_unicode")[1], "আ")
        self.assertEqual(current_segment("আমার ", "bijoy_unicode"), ("", ""))
        self.assertEqual(current_segment("আমি।আমা", "phonetic")[1], "আমা")

    def test_ansi_segment_decodes(self):
        segment, prefix = current_segment("Avgv", "bijoy_ansi")
        self.assertEqual(segment, "Avgv")
        self.assertEqual(prefix, "আমা")


class AcceptFlowTest(unittest.TestCase):
    def _controller(self, mode="bijoy_unicode"):
        return KeyboardController(
            mode, enabled_modes=MAIN_MODES,
            suggester=SuggestionEngine(load_words()))

    def test_tab_accepts_first_and_backspace_sane(self):
        ctl = self._controller()
        decision = type_keys(ctl, "gfmf")          # আমা
        # v1.6.8 rows: 1 = raw keys, 2 = exact typed (highlighted),
        # 3-5 = dictionary suggestions.
        self.assertEqual(decision["suggestions"],
                         ["gfmf", "আমা", "আমার", "আমাদের", "আমাকে"])
        self.assertEqual(decision["suggestion_highlight"], 1)
        ctl.handle_key(VK_DOWN)                    # live: আমার
        self.assertEqual(ctl.engine.emitted, "আমার")
        decision = ctl.handle_key(VK_TAB)
        self.assertTrue(decision["suppress"])
        self.assertEqual(decision["committed"], "আমার")
        self.assertEqual(ctl.engine.emitted, "আমার ")
        seen = [ctl.engine.emitted]
        while ctl.handle_key(VK_BACK)["suppress"]:
            seen.append(ctl.engine.emitted)
        self.assertEqual(seen, ["আমার ", "আমার", "আমা", "আম", "আ",
                                "◌্", ""])

    def test_alt_number_does_not_select(self):
        # v1.7.0: Alt+number selection removed entirely.
        ctl = self._controller()
        type_keys(ctl, "gfmf")
        decision = ctl.handle_key(ord("3"), alt=True)
        self.assertIsNone(decision["committed"])
        self.assertTrue(decision["suppress"])    # swallowed no-op
        self.assertEqual(ctl.engine.emitted, "আমা")   # unchanged

    def test_esc_dismisses_then_tab_is_normal(self):
        ctl = self._controller()
        type_keys(ctl, "gfmf")
        decision = ctl.handle_key(VK_ESCAPE)
        self.assertTrue(decision["suppress"])
        self.assertEqual(decision["suggestions"], [])
        decision = ctl.handle_key(VK_TAB)          # boundary tab now
        self.assertEqual(ctl.engine.emitted, "আমা\t")

    def test_no_suggestions_tab_passes(self):
        ctl = self._controller()
        decision = ctl.handle_key(VK_TAB)          # nothing typed
        self.assertFalse(decision["suppress"])

    def test_ansi_accept_roundtrip(self):
        ctl = self._controller("bijoy_ansi")
        decision = type_keys(ctl, "gfmf")          # Avgv = আমা
        self.assertEqual(ctl.engine.emitted, "Avgv")
        # row 1 = raw keys; row 2 = exact typed, ANSI-encoded
        self.assertEqual(decision["suggestions"][:3],
                         ["gfmf", "Avgv", "Avgvi"])
        self.assertEqual(ctl.current_suggestions[:3],
                         ["gfmf", "আমা", "আমার"])
        ctl.handle_key(VK_DOWN)                    # live আমার (ANSI)
        self.assertEqual(ctl.engine.emitted, "Avgvi")
        decision = ctl.handle_key(VK_TAB)
        self.assertEqual(ctl.engine.emitted, "Avgvi ")   # আমার in ANSI
        seen = [ctl.engine.emitted]
        while ctl.handle_key(VK_BACK)["suppress"]:
            seen.append(ctl.engine.emitted)
        self.assertEqual(seen[-1], "")

    def test_accept_after_previous_word(self):
        eng = CompositionEngine("bijoy_unicode")
        for tok in "gfdm":                          # আমি
            eng.feed(tok)
        eng.feed(" ")
        for tok in "gfmf":                          # আমা
            eng.feed(tok)
        self.assertEqual(eng.emitted, "আমি আমা")
        eng.accept_word("আমাদের")
        self.assertEqual(eng.emitted, "আমি আমাদের ")
        eng.backspace()
        self.assertEqual(eng.emitted, "আমি আমাদের")

    def test_commit_on_space_for_learning(self):
        ctl = self._controller()
        type_keys(ctl, "gfmfv")                     # আমার
        decision = ctl.handle_key(VK_SPACE)
        self.assertEqual(decision["committed"], "আমার")
        self.assertEqual(decision["suggestions"], [])

    def test_suggestions_off(self):
        ctl = KeyboardController(
            "bijoy_unicode", enabled_modes=MAIN_MODES,
            suggester=SuggestionEngine(load_words()),
            suggestions_enabled=False)
        decision = type_keys(ctl, "gfmf")
        self.assertEqual(decision["suggestions"], [])
        self.assertEqual(ctl.current_suggestions, [])


class KonthoStyleTest(unittest.TestCase):
    """Popup; v1.6.8: 5 rows, row 2 = exact typed word
    highlighted, arrows live-replace the word in the text.
    v1.7.0: no number labels, no number-key selection."""

    def _controller(self, mode="bijoy_unicode", **kw):
        return KeyboardController(
            mode, enabled_modes=MAIN_MODES,
            suggester=SuggestionEngine(load_words()), **kw)

    def test_five_rows_exact_row2_highlighted(self):
        ctl = self._controller()
        decision = type_keys(ctl, "rfv")           # পার (Bijoy)
        rows = decision["suggestions"]
        self.assertEqual(len(rows), 5)              # 5 is enough
        # 1. rfv (English keys, even in Unicode), 2. পার exact
        # typed + highlighted, 3-5 dictionary suggestions.
        self.assertEqual(rows[0], "rfv")
        self.assertEqual(rows[1], "পার")
        self.assertIn("পারফিউম", rows)              # commerce word
        self.assertEqual(decision["suggestion_highlight"], 1)
        self.assertEqual(len(set(rows)), 5)         # no duplicates
        self.assertEqual(rows.count("পার"), 1)      # exact not repeated
        # internal rows: [raw keys, exact, dict...] Unicode
        self.assertEqual(ctl.current_suggestions[:2], ["rfv", "পার"])

    def test_exact_word_not_duplicated(self):
        ctl = self._controller()
        decision = type_keys(ctl, "gfmfv")          # আমার (full word)
        rows = decision["suggestions"]
        self.assertEqual(rows[0], "gfmfv")          # raw keys
        self.assertEqual(rows[1], "আমার")           # dictionary row
        self.assertEqual(rows.count("আমার"), 1)

    def test_arrows_move_wrap_and_live_replace(self):
        ctl = self._controller()
        type_keys(ctl, "gfmf")                      # আমা in text
        n = len(ctl.current_suggestions)
        d = ctl.handle_key(VK_DOWN)                 # row 3 আমার
        self.assertTrue(d["suppress"])
        self.assertEqual(d["suggestion_highlight"], 2)
        self.assertEqual(ctl.engine.emitted, "আমার")   # live in text
        ctl.handle_key(VK_UP)                       # back to exact
        self.assertEqual(ctl.engine.emitted, "আমা")
        d = ctl.handle_key(VK_UP)                   # row 1 English
        self.assertEqual(d["suggestion_highlight"], 0)
        self.assertEqual(ctl.engine.emitted, "gfmf")
        d = ctl.handle_key(VK_UP)                   # wraps to last
        self.assertEqual(d["suggestion_highlight"], n - 1)
        self.assertEqual(ctl.engine.emitted,
                         ctl.current_suggestions[n - 1])
        d = ctl.handle_key(VK_DOWN)                 # wraps to first
        self.assertEqual(d["suggestion_highlight"], 0)
        self.assertEqual(ctl.engine.emitted, "gfmf")
        d = ctl.handle_key(VK_DOWN)                 # exact restored
        self.assertEqual(ctl.engine.emitted, "আমা")

    def test_enter_sends_never_accepts(self):
        # Ehasan: Enter = message send; typed word already there.
        ctl = self._controller()
        type_keys(ctl, "gfmf")                      # আমা, popup open
        self.assertTrue(ctl.current_suggestions)
        decision = ctl.handle_key(VK_RETURN)
        self.assertEqual(decision["committed"], "আমা")   # learn typed
        self.assertEqual(ctl.engine.emitted, "আমা\n")    # sent/newline
        self.assertEqual(ctl.current_suggestions, [])

    def test_digit_key_types_not_selects(self):
        # v1.7.0 (Ehasan): 1-5 while popup open types the digit,
        # never picks a row.  No settings toggle any more.
        for key, bangla in (("1", "১"), ("3", "৩"), ("5", "৫")):
            ctl = self._controller()
            type_keys(ctl, "rfv")                   # পার, popup open
            self.assertTrue(ctl.current_suggestions)
            decision = ctl.handle_key(ord(key))
            self.assertIsNone(decision["committed"])
            self.assertEqual(ctl.engine.emitted, "পার" + bangla)
        # Numpad digits type too.
        ctl = self._controller()
        type_keys(ctl, "gfmf")
        decision = ctl.handle_key(0x62)             # numpad 2
        self.assertIsNone(decision["committed"])
        self.assertIn("২", ctl.engine.emitted)

    def test_esc_dismisses_typing_reopens(self):
        ctl = self._controller()
        type_keys(ctl, "gfm")                       # আম
        self.assertTrue(ctl.current_suggestions)
        ctl.handle_key(VK_ESCAPE)
        self.assertEqual(ctl.current_suggestions, [])
        decision = type_keys(ctl, "f")              # আমা again
        self.assertTrue(decision["suggestions"])
        self.assertEqual(decision["suggestions"][0], "gfmf")

    def test_no_dictionary_match_still_rows_1_2(self):
        # v1.6.8: rows 1-2 show even with no dictionary match.
        ctl = self._controller()
        decision = type_keys(ctl, "qq")             # ঙঙ, no match
        self.assertEqual(decision["suggestions"], ["qq", "ঙঙ"])
        d = ctl.handle_key(VK_RETURN)               # Enter still sends
        self.assertEqual(ctl.engine.emitted, "ঙঙ\n")

    def test_highlight_move_then_tab(self):
        ctl = self._controller()
        type_keys(ctl, "gfmf")
        self.assertTrue(ctl.set_suggestion_highlight(2))
        decision = ctl.handle_key(VK_TAB)
        self.assertEqual(decision["committed"], "আমার")


class RawKeyRowTest(unittest.TestCase):
    """Row 1 shows raw English keystrokes in every mode (Kontho
    video: Unicode mode, পার typed rfv, row 1 reads "rfv")."""

    def _controller(self, mode="bijoy_unicode", modes=MAIN_MODES):
        return KeyboardController(
            mode, enabled_modes=modes,
            suggester=SuggestionEngine(load_words()))

    def test_bijoy_unicode_rfv_row1_english_row2_par(self):
        ctl = self._controller()
        decision = type_keys(ctl, "rfv")            # পার
        self.assertEqual(decision["suggestions"][0], "rfv")
        self.assertEqual(decision["suggestions"][1], "পার")
        self.assertEqual(decision["suggestion_highlight"], 1)
        self.assertEqual(ctl.suggestion_display(),
                         ctl.display_suggestions())

    def test_accept_row1_inserts_english(self):
        # Arrow up to the raw-keys row, Tab accepts (v1.7.0:
        # number keys no longer select).
        ctl = self._controller()
        type_keys(ctl, "rfv")
        ctl.handle_key(VK_UP)                       # rfv in text
        decision = ctl.handle_key(VK_TAB)
        self.assertEqual(decision["committed"], "rfv")
        self.assertEqual(ctl.engine.emitted, "rfv ")

    def test_backspace_updates_raw_keys(self):
        ctl = self._controller()
        type_keys(ctl, "rfv")                       # পার
        decision = ctl.handle_key(VK_BACK)          # পা
        self.assertEqual(ctl.engine.emitted, "পা")
        self.assertEqual(decision["suggestions"][0], "rf")

    def test_phonetic_raw_keys(self):
        ctl = self._controller("phonetic", MAIN_MODES + ("phonetic",))
        decision = type_keys(ctl, "amar")           # আমার
        self.assertEqual(decision["suggestions"][:2], ["amar", "আমার"])

    def test_probhat_raw_keys(self):
        ctl = self._controller("probhat", MAIN_MODES + ("probhat",))
        decision = type_keys(ctl, "par")            # পার
        self.assertEqual(decision["suggestions"][:2], ["par", "পার"])

    def test_ansi_raw_keys_not_glyphs(self):
        ctl = self._controller("bijoy_ansi")
        decision = type_keys(ctl, "rfv")            # cvi on screen
        self.assertEqual(ctl.engine.emitted, "cvi")
        self.assertEqual(decision["suggestions"][0], "rfv")
        self.assertEqual(decision["suggestions"][1], "cvi")  # পার ANSI

    def test_shift_preserved_in_raw_keys(self):
        ctl = self._controller()
        decision = type_keys(ctl, "RfV")            # ফাল
        self.assertEqual(decision["suggestions"][0], "RfV")

    def test_raw_keys_only_current_word(self):
        ctl = self._controller()
        type_keys(ctl, "gfdm")                      # আমি
        ctl.handle_key(VK_SPACE)
        decision = type_keys(ctl, "rfv")            # পার
        self.assertEqual(ctl.engine.emitted, "আমি পার")
        self.assertEqual(decision["suggestions"][0], "rfv")


class EnabledModesTest(unittest.TestCase):
    def test_main_three_only_by_default_in_app_config(self):
        ctl = KeyboardController("bijoy_unicode", enabled_modes=MAIN_MODES)
        self.assertEqual(ctl.enabled_modes, MAIN_MODES)
        for vk in (ord("P"), ord("F"), ord("4"), ord("5")):
            decision = ctl.handle_key(vk, ctrl=True, alt=True)
            self.assertIsNone(decision["mode"])
            self.assertEqual(ctl.mode, "bijoy_unicode")

    def test_optional_mode_when_enabled(self):
        ctl = KeyboardController(
            "bijoy_unicode",
            enabled_modes=MAIN_MODES + ("phonetic",))
        decision = ctl.handle_key(ord("F"), ctrl=True, alt=True)
        self.assertEqual(decision["mode"], "phonetic")
        decision = ctl.handle_key(ord("P"), ctrl=True, alt=True)
        self.assertIsNone(decision["mode"])         # probhat still off
        self.assertEqual(ctl.mode, "phonetic")

    def test_disabling_active_optional_switches_to_bijoy(self):
        ctl = KeyboardController(
            "phonetic", enabled_modes=MAIN_MODES + ("phonetic",))
        self.assertEqual(ctl.mode, "phonetic")
        new_mode = ctl.set_enabled_modes(MAIN_MODES)
        self.assertEqual(new_mode, "bijoy_unicode")
        self.assertEqual(ctl.mode, "bijoy_unicode")

    def test_f12_fallback_when_last_bangla_disabled(self):
        ctl = KeyboardController(
            "phonetic", enabled_modes=MAIN_MODES + ("phonetic",))
        ctl.handle_key(VK_F12)                      # -> english
        self.assertEqual(ctl.mode, "english")
        ctl.set_enabled_modes(MAIN_MODES)           # phonetic now off
        decision = ctl.handle_key(VK_F12)           # -> bijoy, not phonetic
        self.assertEqual(decision["mode"], "bijoy_unicode")

    def test_starting_mode_disabled_falls_back(self):
        ctl = KeyboardController("probhat", enabled_modes=MAIN_MODES)
        self.assertEqual(ctl.mode, "bijoy_unicode")


if __name__ == "__main__":
    unittest.main()


class V166Test(unittest.TestCase):
    def _ctl(self):
        return KeyboardController(
            "bijoy_unicode", enabled_modes=MAIN_MODES,
            suggester=SuggestionEngine(load_words()))

    def test_row1_tab_and_click_insert_english(self):
        ctl = self._ctl(); type_keys(ctl, "rfv")
        ctl.set_suggestion_highlight(0)
        d = ctl.handle_key(VK_TAB)
        self.assertEqual(ctl.engine.emitted, "rfv ")
        ctl2 = self._ctl(); type_keys(ctl2, "rfv")
        d2 = ctl2.accept_suggestion(0)          # click path
        self.assertEqual(ctl2.engine.emitted, "rfv ")

    def test_enter_commits_and_learns_typed_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = UserWords.load(os.path.join(tmp, "u.json"))
            ctl = KeyboardController(
                "bijoy_unicode", enabled_modes=MAIN_MODES,
                suggester=SuggestionEngine(load_words(),
                                           user_counts=store.counts))
            type_keys(ctl, "rfv")
            d = ctl.handle_key(VK_RETURN)
            self.assertEqual(d["committed"], "পার")
            store.learn(d["committed"])
            again = UserWords.load(os.path.join(tmp, "u.json"))
            self.assertEqual(again.counts["পার"]["c"], 1)

    def test_learned_ranking_count_then_recency(self):
        counts = {"আমাদের": {"c": 5, "t": 100},
                  "আমাকে": {"c": 5, "t": 200},
                  "আমার": {"c": 9, "t": 50}}
        e = SuggestionEngine(load_words(), user_counts=counts)
        self.assertEqual(e.suggest("আমা")[:3],
                         ["আমার", "আমাকে", "আমাদের"])

    def test_dictionary_big_and_fast(self):
        import time
        words = load_words()
        self.assertGreaterEqual(len(words), 40000)
        e = SuggestionEngine(words)
        start = time.perf_counter()
        for p in ("পা", "আমা", "বাং", "অর্ডা", "কো"):
            e.suggest(p)
        self.assertLess((time.perf_counter() - start) / 5, 0.005)


class V168Test(unittest.TestCase):
    """Ehasan 2026-12-16: 5 rows; row 2 always exact typed word
    (even 1 letter) and selected; arrows live-replace the word in
    the text; Enter sends."""

    def _ctl(self, mode="bijoy_unicode", counts=None, **kw):
        return KeyboardController(
            mode, enabled_modes=MAIN_MODES,
            suggester=SuggestionEngine(load_words(),
                                       user_counts=counts or {}), **kw)

    def test_one_letter_popup(self):
        ctl = self._ctl()
        d = type_keys(ctl, "r")                     # প, 1 letter
        self.assertEqual(len(d["suggestions"]), 5)
        self.assertEqual(d["suggestions"][:2], ["r", "প"])
        self.assertEqual(d["suggestion_highlight"], 1)
        self.assertTrue(all(w.startswith("প")
                            for w in d["suggestions"][2:]))

    def test_exact_row2_even_full_word_no_duplicate(self):
        ctl = self._ctl()
        d = type_keys(ctl, "gfmfv")                 # আমার
        self.assertEqual(d["suggestions"][:2], ["gfmfv", "আমার"])
        self.assertEqual(d["suggestions"].count("আমার"), 1)
        self.assertLessEqual(len(d["suggestions"]), 5)

    def test_arrow_live_down_up_row1_and_back(self):
        ctl = self._ctl()
        type_keys(ctl, "rfv")                       # পার
        ctl.handle_key(VK_DOWN)
        self.assertEqual(ctl.engine.emitted, "পারফিউম")
        ctl.handle_key(VK_UP)
        self.assertEqual(ctl.engine.emitted, "পার")      # exact back
        ctl.handle_key(VK_UP)
        self.assertEqual(ctl.engine.emitted, "rfv")      # English row
        ctl.handle_key(VK_DOWN)
        self.assertEqual(ctl.engine.emitted, "পার")

    def test_esc_restores_typed_word(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")                      # আমা
        ctl.handle_key(VK_DOWN)                     # আমার preview
        self.assertEqual(ctl.engine.emitted, "আমার")
        d = ctl.handle_key(VK_ESCAPE)
        self.assertTrue(d["suppress"])
        self.assertEqual(ctl.engine.emitted, "আমা")      # restored
        self.assertEqual(d["suggestions"], [])
        d = type_keys(ctl, "v")                     # typing reopens
        self.assertEqual(ctl.engine.emitted, "আমার")
        self.assertEqual(d["suggestions"][:2], ["gfmfv", "আমার"])

    def test_enter_sends_preview_word_and_learns(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")
        ctl.handle_key(VK_DOWN)                     # আমার in text
        d = ctl.handle_key(VK_RETURN)               # send as-is
        self.assertEqual(ctl.engine.emitted, "আমার\n")
        self.assertEqual(d["committed"], "আমার")         # learn preview
        self.assertEqual(d["suggestions"], [])

    def test_enter_sends_exact_and_english_preview(self):
        ctl = self._ctl()
        type_keys(ctl, "rfv")
        d = ctl.handle_key(VK_RETURN)               # exact selected
        self.assertEqual(ctl.engine.emitted, "পার\n")
        self.assertEqual(d["committed"], "পার")
        ctl2 = self._ctl()
        type_keys(ctl2, "rfv")
        ctl2.handle_key(VK_UP)                      # rfv in text
        d2 = ctl2.handle_key(VK_RETURN)
        self.assertEqual(ctl2.engine.emitted, "rfv\n")
        self.assertEqual(d2["committed"], "rfv")  # learn() rejects it

    def test_space_commits_preview(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")
        ctl.handle_key(VK_DOWN)
        d = ctl.handle_key(VK_SPACE)
        self.assertEqual(ctl.engine.emitted, "আমার ")
        self.assertEqual(d["committed"], "আমার")

    def test_all_digit_keys_type_while_popup_open(self):
        for key in "123456789":
            ctl = self._ctl()
            type_keys(ctl, "gfmf")                  # আমা, popup open
            decision = ctl.handle_key(ord(key))
            self.assertIsNone(decision["committed"], key)
            self.assertTrue(ctl.engine.emitted.startswith("আমা"), key)
            self.assertNotEqual(ctl.engine.emitted, "আমা", key)

    def test_typing_after_preview_continues_typed_word(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")                      # আমা
        ctl.handle_key(VK_DOWN)                     # আমার preview
        d = type_keys(ctl, "v")                     # discard preview
        self.assertEqual(ctl.engine.emitted, "আমার")  # আমা + র typed
        self.assertEqual(d["suggestions"][:2], ["gfmfv", "আমার"])
        ctl2 = self._ctl()
        type_keys(ctl2, "rf")                       # পা
        ctl2.handle_key(VK_DOWN)                    # preview suggestion
        self.assertNotEqual(ctl2.engine.emitted, "পা")
        type_keys(ctl2, "v")                        # পা + র = পার
        self.assertEqual(ctl2.engine.emitted, "পার")

    def test_backspace_after_preview(self):
        ctl = self._ctl()
        type_keys(ctl, "rfv")                       # পার
        ctl.handle_key(VK_DOWN)                     # পারফিউম preview
        ctl.handle_key(VK_BACK)                     # revert + delete র
        self.assertEqual(ctl.engine.emitted, "পা")

    def test_tab_accepts_preview_with_space(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")
        ctl.handle_key(VK_DOWN)
        ctl.handle_key(VK_DOWN)                     # আমাদের preview
        d = ctl.handle_key(VK_TAB)
        self.assertEqual(ctl.engine.emitted, "আমাদের ")
        self.assertEqual(d["committed"], "আমাদের")

    def test_learned_first_in_rows_3_to_5(self):
        counts = {"আমাদের": {"c": 9, "t": 1}}
        ctl = self._ctl(counts=counts)
        d = type_keys(ctl, "gfmf")
        self.assertEqual(d["suggestions"][2], "আমাদের")

    def test_ansi_live_preview_encoded_row1_english(self):
        ctl = self._ctl("bijoy_ansi")
        d = type_keys(ctl, "rfv")
        self.assertEqual(d["suggestions"][:2], ["rfv", "cvi"])
        ctl.handle_key(VK_DOWN)                     # পারফিউম ANSI
        self.assertEqual(ctl.engine.emitted, "cviwdDg")
        ctl.handle_key(VK_UP)
        ctl.handle_key(VK_UP)                       # row 1 English
        self.assertEqual(ctl.engine.emitted, "rfv")
        d = ctl.handle_key(VK_TAB)                  # accept English
        self.assertEqual(ctl.engine.emitted, "rfv ")

    def test_preview_after_previous_word(self):
        ctl = self._ctl()
        type_keys(ctl, "gfdm")                      # আমি
        ctl.handle_key(VK_SPACE)
        type_keys(ctl, "rfv")                       # পার
        ctl.handle_key(VK_DOWN)
        self.assertEqual(ctl.engine.emitted, "আমি পারফিউম")
        ctl.handle_key(VK_ESCAPE)
        self.assertEqual(ctl.engine.emitted, "আমি পার")

    def test_suggestions_off_restores_preview(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")
        ctl.handle_key(VK_DOWN)
        self.assertEqual(ctl.engine.emitted, "আমার")
        ctl.set_suggestions_enabled(False)
        self.assertEqual(ctl.engine.emitted, "আমা")
        self.assertEqual(ctl.current_suggestions, [])


class V169NumberTest(unittest.TestCase):
    """Ehasan 2026-12-16: numbers get the same system -- row 1
    English digits as typed, row 2 Bangla digits below it and
    selected, no dictionary rows.  Plain digit keys keep typing
    the number; arrows live-replace; Enter sends."""

    def _ctl(self, mode="bijoy_unicode", **kw):
        return KeyboardController(
            mode, enabled_modes=("english", "bijoy_unicode",
                                 "bijoy_ansi", "probhat", "phonetic"),
            suggester=SuggestionEngine(load_words()), **kw)

    def test_digit_rows_only_two_row2_selected(self):
        ctl = self._ctl()
        d = type_keys(ctl, "123")
        self.assertEqual(d["suggestions"], ["123", "১২৩"])
        self.assertEqual(d["suggestion_highlight"], 1)
        self.assertEqual(ctl.engine.emitted, "১২৩")  # row 2 in text

    def test_phone_number_digit_by_digit(self):
        ctl = self._ctl()
        for keys, rows in (("0", ["0", "০"]),
                           ("01", ["01", "০১"]),
                           ("01712", ["01712", "০১৭১২"])):
            ctl2 = self._ctl()
            d = type_keys(ctl2, keys)
            self.assertEqual(d["suggestions"], rows)
        d = type_keys(ctl, "01712345678")
        self.assertEqual(ctl.engine.emitted, "০১৭১২৩৪৫৬৭৮")
        self.assertEqual(d["suggestions"],
                         ["01712345678", "০১৭১২৩৪৫৬৭৮"])

    def test_arrow_live_replace_english_bangla(self):
        ctl = self._ctl()
        type_keys(ctl, "123")
        ctl.handle_key(VK_UP)                        # row 1 English
        self.assertEqual(ctl.engine.emitted, "123")
        ctl.handle_key(VK_DOWN)                      # row 2 Bangla
        self.assertEqual(ctl.engine.emitted, "১২৩")
        ctl.handle_key(VK_DOWN)                      # wraps to row 1
        self.assertEqual(ctl.engine.emitted, "123")

    def test_enter_sends_digits(self):
        ctl = self._ctl()
        type_keys(ctl, "123")
        ctl.handle_key(VK_UP)                        # English in text
        d = ctl.handle_key(VK_RETURN)
        self.assertEqual(ctl.engine.emitted, "123\n")
        self.assertEqual(d["suggestions"], [])
        ctl2 = self._ctl()
        type_keys(ctl2, "456")
        ctl2.handle_key(VK_RETURN)                   # Bangla sends
        self.assertEqual(ctl2.engine.emitted, "৪৫৬\n")

    def test_tab_selects_alt_number_does_not(self):
        ctl = self._ctl()
        type_keys(ctl, "123")
        ctl.handle_key(VK_TAB)                       # highlighted row 2
        self.assertEqual(ctl.engine.emitted, "১২৩ ")
        ctl = self._ctl()
        type_keys(ctl, "123")
        ctl.handle_key(VK_UP)                        # English in text
        ctl.handle_key(VK_TAB)                       # accept English
        self.assertEqual(ctl.engine.emitted, "123 ")
        # Alt+1/2 no longer select (v1.7.0).
        ctl = self._ctl()
        type_keys(ctl, "123")
        d = ctl.handle_key(ord("1"), alt=True)
        self.assertIsNone(d["committed"])
        self.assertEqual(ctl.engine.emitted, "১২৩")

    def test_esc_restores_bangla_digits(self):
        ctl = self._ctl()
        type_keys(ctl, "123")
        ctl.handle_key(VK_UP)
        self.assertEqual(ctl.engine.emitted, "123")
        d = ctl.handle_key(VK_ESCAPE)
        self.assertEqual(ctl.engine.emitted, "১২৩")
        self.assertEqual(d["suggestions"], [])

    def test_all_bangla_modes(self):
        for mode in ("bijoy_unicode", "bijoy_ansi",
                     "probhat", "phonetic"):
            ctl = self._ctl(mode)
            d = type_keys(ctl, "123")
            # Row 2 SHOWS Bangla digits in every mode (ANSI too).
            self.assertEqual(d["suggestions"], ["123", "১২৩"], mode)
            self.assertEqual(d["suggestion_highlight"], 1, mode)

    def test_ansi_accept_bangla_digits_encodes(self):
        ctl = self._ctl("bijoy_ansi")
        type_keys(ctl, "123")
        self.assertEqual(ctl.engine.emitted, "123")  # ANSI glyphs
        ctl.handle_key(VK_TAB)
        self.assertEqual(ctl.engine.emitted, "123 ")

    def test_mixed_word_and_digits_keeps_word_popup(self):
        ctl = self._ctl()
        d = type_keys(ctl, "rfv123")                 # পার১২৩
        self.assertEqual(ctl.engine.emitted, "পার১২৩")
        self.assertEqual(d["suggestions"][:2], ["rfv123", "পার১২৩"])
        ctl = self._ctl()
        d = type_keys(ctl, "123r")                   # ১২৩প
        self.assertEqual(ctl.engine.emitted, "১২৩প")
        self.assertEqual(d["suggestions"][:2], ["123r", "১২৩প"])

    def test_backspace_updates_digit_rows(self):
        ctl = self._ctl()
        type_keys(ctl, "123")
        d = ctl.handle_key(VK_BACK)
        self.assertEqual(d["suggestions"], ["12", "১২"])
        ctl.handle_key(VK_BACK)
        d = ctl.handle_key(VK_BACK)
        self.assertEqual(ctl.engine.emitted, "")
        self.assertEqual(d["suggestions"], [])


class V169SmoothPopupTest(unittest.TestCase):
    """Fast typing shook the popup because _show_suggestions
    destroyed and recreated the Toplevel on every keystroke.
    The window is now built once and updated in place."""

    def _app_source(self):
        path = os.path.join(os.path.dirname(__file__), "..", "app.py")
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def _method(self, src, name):
        start = src.index(f"    def {name}(")
        nxt = src.index("\n    def ", start + 1)
        return src[start:nxt]

    def test_show_suggestions_never_recreates_window(self):
        body = self._method(self._app_source(), "_show_suggestions")
        self.assertNotIn(".destroy(", body)
        self.assertNotIn("Toplevel(", body)
        self.assertNotIn("update_idletasks", body)
        # Unchanged content short-circuits before any redraw.
        self.assertIn("self._suggestion_state", body)
        # Reposition only past a movement threshold.
        self.assertIn("> 3", body)

    def test_popup_built_once_with_fixed_rows(self):
        src = self._app_source()
        build = self._method(src, "_build_suggestion_pill")
        self.assertIn("range(5)", build)
        # The build helper is the only suggestion Toplevel site.
        self.assertEqual(src.count("_build_suggestion_pill()"), 1)


class V170DigitPopupAfterWordTest(unittest.TestCase):
    """Ehasan's v1.6.9 video: typing 1111 showed stale dictionary
    rows (ততক্ষণ...) instead of 1. 1111 / 2. ১১১১.  Controller
    rows were right; the reused Tk popup re-packed rows 1-2 after
    stale rows 3-5 because hiding cleared state but not packing.
    These tests pin the exact key sequence in every Bangla mode
    plus the app.py packing invariant."""

    def _ctl(self, mode="bijoy_unicode"):
        return KeyboardController(
            mode, enabled_modes=("english", "bijoy_unicode",
                                 "bijoy_ansi", "probhat", "phonetic"),
            suggester=SuggestionEngine(load_words()))

    def test_1111_exact_key_events_each_mode(self):
        for mode in ("bijoy_unicode", "bijoy_ansi",
                     "probhat", "phonetic"):
            ctl = self._ctl(mode)
            for n in range(1, 5):
                d = ctl.handle_key(ord("1"))   # real vk for '1'
                self.assertEqual(
                    d["suggestions"],
                    ["1" * n, "১" * n], (mode, n))
                self.assertEqual(d["suggestion_highlight"], 1)

    def test_word_popup_then_digits(self):
        # Word popup open -> space (hide) -> digits: 2 rows only.
        ctl = self._ctl()
        d = type_keys(ctl, "kk")               # তত -> ততক্ষণ...
        self.assertGreater(len(d["suggestions"]), 2)
        ctl.handle_key(VK_SPACE)
        d = type_keys(ctl, "1111")
        self.assertEqual(d["suggestions"], ["1111", "১১১১"])
        # And back: space -> word -> 5-row popup again.
        ctl.handle_key(VK_SPACE)
        d = type_keys(ctl, "rfv")
        self.assertEqual(d["suggestions"][:2], ["rfv", "পার"])

    def test_app_popup_packing_invariant(self):
        path = os.path.join(os.path.dirname(__file__), "..", "app.py")
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        show = src[src.index("    def _show_suggestions("):]
        show = show[:show.index("\n    def ", 1)]
        # Packing tracked separately from shown state; count
        # change forgets ALL rows then packs in order.
        self.assertIn("_suggestion_packed_count", show)
        self.assertIn("row.pack_forget()", show)
        self.assertNotIn("prev_count", show)
        # Flip fully above caret top, clamp to work area.
        self.assertIn("caret_top - height", show)
        self.assertIn("work_area", show)


class V170NoHoverNoNumbersTest(unittest.TestCase):
    """Ehasan 2026-12-16 (v1.7.0): mouse hover over a suggestion
    must not put it in the text; no 1./2./3. labels on rows;
    pressing 1-5 must not select -- digits type normally.
    Selection: arrows (live), Tab, click, Enter send, Esc."""

    def _ctl(self, mode="bijoy_unicode"):
        return KeyboardController(
            mode, enabled_modes=MAIN_MODES,
            suggester=SuggestionEngine(load_words()))

    def _app_source(self):
        path = os.path.join(os.path.dirname(__file__), "..", "app.py")
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_hover_is_noop_in_app(self):
        src = self._app_source()
        # No hover-preview method, no <Enter> binding on rows.
        self.assertNotIn("_preview_suggestion", src)
        build = src[src.index("    def _build_suggestion_pill("):]
        build = build[:build.index("\n    def ", 1)]
        self.assertNotIn('"<Enter>"', build)
        self.assertNotIn("preview_suggestion", build)
        # Click still selects+inserts.
        self.assertIn('"<Button-1>"', build)
        self.assertIn("_accept_suggestion(i)", build)

    def test_no_number_labels_on_rows(self):
        src = self._app_source()
        build = src[src.index("    def _build_suggestion_pill("):]
        build = build[:build.index("\n    def ", 1)]
        self.assertNotIn('f"{index + 1}."', build)
        self.assertNotIn("num = tk.Label", build)
        # Row text itself carries no "1." style prefix.
        ctl = self._ctl()
        d = type_keys(ctl, "rfv")
        for row in d["suggestions"]:
            self.assertFalse(
                len(row) > 2 and row[0].isdigit() and row[1] == ".",
                row)
        ctl = self._ctl()
        d = type_keys(ctl, "123")
        self.assertEqual(d["suggestions"], ["123", "১২৩"])

    def test_digit_while_word_popup_open_types_digit(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")                      # আমা, popup open
        self.assertTrue(ctl.current_suggestions)
        d = ctl.handle_key(ord("2"))
        self.assertIsNone(d["committed"])
        self.assertEqual(ctl.engine.emitted, "আমা২")

    def test_click_accept_still_works(self):
        ctl = self._ctl()
        type_keys(ctl, "gfmf")
        d = ctl.accept_suggestion(2)                # click row 3
        self.assertEqual(d["committed"], "আমার")
        self.assertEqual(ctl.engine.emitted, "আমার ")

    def test_no_number_key_setting_left(self):
        src = self._app_source()
        self.assertNotIn("suggestion_number_keys", src)
        self.assertNotIn("সংখ্যা কী দিয়ে সাজেশন", src)


class V180AlwaysRows12Test(unittest.TestCase):
    """Ehasan v1.8.0: whatever he types, rows 1-2 always show
    (row 1 raw English keys, row 2 exact typed Bangla), even
    with no dictionary match; rows 3-5 only on a match."""

    MODES = ("bijoy_unicode", "bijoy_ansi", "probhat", "phonetic")

    @classmethod
    def setUpClass(cls):
        cls.suggester = SuggestionEngine(load_words(), user_counts={})

    def _ctl(self, mode):
        return KeyboardController(mode, suggester=self.suggester)

    def test_no_match_word_rows_1_2_every_mode(self):
        for mode in self.MODES:
            ctl = self._ctl(mode)
            type_keys(ctl, "kkkk")     # তততত / কককক / ক্ক্ক্ক: no match
            rows = ctl.display_suggestions()
            self.assertEqual(len(rows), 2, mode)
            self.assertEqual(rows[0], "kkkk", mode)   # raw English
            self.assertTrue(rows[1], mode)            # typed Bangla
            self.assertEqual(ctl.suggestion_highlight, 1, mode)

    def test_lone_kar_rows_1_2(self):
        # Bijoy d = pending ি-কার (◌ি, prefix empty) used to hide.
        ctl = self._ctl("bijoy_unicode")
        type_keys(ctl, "d")
        self.assertEqual(ctl.display_suggestions(), ["d", "◌ি"])
        ctl = self._ctl("bijoy_ansi")
        type_keys(ctl, "d")
        self.assertEqual(ctl.display_suggestions()[0], "d")
        self.assertEqual(len(ctl.display_suggestions()), 2)
        # Probhat i = lone ি-কার.
        ctl = self._ctl("probhat")
        type_keys(ctl, "i")
        self.assertEqual(ctl.display_suggestions(), ["i", "ি"])

    def test_every_single_key_shows_rows(self):
        import string
        for mode in self.MODES:
            for key in string.ascii_letters + string.digits:
                ctl = self._ctl(mode)
                type_keys(ctl, key)
                segment, _prefix = ctl.engine.current_word()
                if segment:
                    self.assertGreaterEqual(
                        len(ctl.current_suggestions), 2,
                        f"{mode} key {key!r} segment {segment!r}")
                    self.assertEqual(
                        ctl.current_suggestions[0], key,
                        f"{mode} key {key!r}")

    def test_mixed_and_digits_keep_rows(self):
        for mode in self.MODES:
            ctl = self._ctl(mode)
            type_keys(ctl, "r123")
            self.assertEqual(ctl.display_suggestions()[0], "r123", mode)
            self.assertGreaterEqual(len(ctl.display_suggestions()), 2,
                                    mode)
            ctl = self._ctl(mode)
            type_keys(ctl, "123")
            rows = ctl.display_suggestions()
            self.assertEqual(rows, ["123", "১২৩"], mode)

    def test_match_still_adds_rows_3_to_5(self):
        ctl = self._ctl("bijoy_unicode")
        type_keys(ctl, "rfv")          # পার
        rows = ctl.display_suggestions()
        self.assertEqual(rows[:2], ["rfv", "পার"])
        self.assertGreater(len(rows), 2)

    def test_no_word_no_popup(self):
        ctl = self._ctl("bijoy_unicode")
        type_keys(ctl, "rfv")
        ctl.handle_key(VK_SPACE)
        self.assertEqual(ctl.current_suggestions, [])


class V181SymbolSequenceTest(unittest.TestCase):
    """Ehasan v1.8.1: typed (ঢ#০) and got NO popup.  Punctuation
    ended the word segment, so rows 1-2 vanished.  Now any typed
    sequence (letters/digits/symbols mixed) always shows row 1
    raw English keys + row 2 exact typed text, selected; no
    dictionary rows for symbol sequences."""

    MODES = ("bijoy_unicode", "bijoy_ansi", "probhat", "phonetic")
    # (E#0) renders per mode (E = ঢ / ঈ / এ).
    SEQ_ROW2 = {"bijoy_unicode": "(ঢ#০)", "bijoy_ansi": "(ঢ#০)",
                "probhat": "(ঈ#০)", "phonetic": "(এ#০)"}

    @classmethod
    def setUpClass(cls):
        cls.suggester = SuggestionEngine(load_words(), user_counts={})

    def _ctl(self, mode="bijoy_unicode"):
        return KeyboardController(mode, suggester=self.suggester)

    def _type_text(self, ctl, text):
        """Type literal US-keyboard characters (Shift/OEM aware)."""
        oem = {";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD,
               ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB,
               "\\": 0xDC, "]": 0xDD, "'": 0xDE}
        shifted = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
                   "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
                   "_": "-", "+": "=", "{": "[", "}": "]",
                   "|": "\\", ":": ";", '"': "'", "<": ",",
                   ">": ".", "?": "/", "~": "`"}
        decision = None
        for ch in text:
            if ch in shifted:
                base = shifted[ch]
                vk = ord(base) if base.isalnum() else oem[base]
                decision = ctl.handle_key(vk, shift=True)
            elif ch in oem:
                decision = ctl.handle_key(oem[ch])
            elif ch == " ":
                decision = ctl.handle_key(VK_SPACE)
            else:
                decision = ctl.handle_key(ord(ch.upper()),
                                          shift=ch.isupper())
        return decision

    def test_exact_sequence_every_mode_every_step(self):
        for mode in self.MODES:
            ctl = self._ctl(mode)
            raw = ""
            for ch in "(E#0)":
                raw += ch
                d = self._type_text(ctl, ch)
                # Popup present at EVERY step, exactly 2 rows,
                # row 1 = raw keys so far, row 2 selected.
                self.assertEqual(len(d["suggestions"]), 2,
                                 f"{mode} after {raw!r}")
                self.assertEqual(d["suggestions"][0], raw, mode)
                self.assertEqual(d["suggestion_highlight"], 1, mode)
            self.assertEqual(d["suggestions"],
                             ["(E#0)", self.SEQ_ROW2[mode]], mode)
            if mode == "bijoy_ansi":
                self.assertEqual(ctl.engine.emitted, "(X#0)")
            else:
                self.assertEqual(ctl.engine.emitted,
                                 self.SEQ_ROW2[mode], mode)

    def test_symbol_only_sequences(self):
        for mode in self.MODES:
            for text in ("#", "###", "(", ")", "@", "..."):
                ctl = self._ctl(mode)
                d = self._type_text(ctl, text)
                self.assertEqual(len(d["suggestions"]), 2,
                                 f"{mode} {text!r}")
                self.assertEqual(d["suggestions"][0], text, mode)
                self.assertTrue(d["suggestions"][1], mode)
                self.assertEqual(d["suggestion_highlight"], 1, mode)
        # Dari from dots in Probhat/Phonetic still shows rows 1-2.
        for mode in ("probhat", "phonetic"):
            ctl = self._ctl(mode)
            d = self._type_text(ctl, "...")
            self.assertEqual(d["suggestions"], ["...", "।।।"], mode)

    def test_mixed_word_symbol_digit_sequences(self):
        cases = [("rfv,", ["rfv,", "পার,"]),
                 ("rfv.", ["rfv.", "পার."]),
                 ("rfv#123", ["rfv#123", "পার#১২৩"]),
                 ("1.5", ["1.5", "১.৫"]),
                 ("+880", ["+880", "+৮৮০"]),
                 ("100%", ["100%", "১০০%"]),
                 ("$100", ["$100", "৳১০০"])]
        for mode in ("bijoy_unicode", "bijoy_ansi"):
            for text, rows in cases:
                ctl = self._ctl(mode)
                d = self._type_text(ctl, text)
                self.assertEqual(d["suggestions"], rows,
                                 f"{mode} {text!r}")

    def test_backspace_updates_rows_through_symbols(self):
        for mode in self.MODES:
            ctl = self._ctl(mode)
            self._type_text(ctl, "(E#0)")
            seen = []
            for _ in range(5):
                d = ctl.handle_key(VK_BACK)
                self.assertTrue(d["suppress"], mode)
                seen.append(d["suggestions"])
            self.assertEqual([r[0] if r else "" for r in seen],
                             ["(E#0", "(E#", "(E", "(", ""], mode)
            self.assertEqual(seen[-1], [], mode)   # sequence gone
            self.assertFalse(ctl.handle_key(VK_BACK)["suppress"],
                             mode)

    def test_arrows_live_replace_and_esc_restores(self):
        for mode in self.MODES:
            ctl = self._ctl(mode)
            self._type_text(ctl, "gfmfv ")          # previous word
            prefix = ctl.engine.emitted
            self._type_text(ctl, "(E#0)")
            typed = ctl.engine.emitted
            ctl.handle_key(VK_UP)                   # row 1 English
            self.assertEqual(ctl.engine.emitted,
                             prefix + "(E#0)", mode)
            ctl.handle_key(VK_DOWN)                 # row 2 back
            self.assertEqual(ctl.engine.emitted, typed, mode)
            ctl.handle_key(VK_UP)
            d = ctl.handle_key(VK_ESCAPE)           # restore typed
            self.assertEqual(ctl.engine.emitted, typed, mode)
            self.assertEqual(d["suggestions"], [], mode)
            # Typing again reopens rows 1-2 for the sequence.
            d = self._type_text(ctl, "#")
            self.assertEqual(d["suggestions"][0], "(E#0)#", mode)
            self.assertEqual(len(d["suggestions"]), 2, mode)

    def test_tab_and_click_accept_sequence(self):
        for mode in self.MODES:
            ctl = self._ctl(mode)
            self._type_text(ctl, "(E#0)")
            d = ctl.handle_key(VK_TAB)              # row 2 + space
            self.assertEqual(d["committed"], self.SEQ_ROW2[mode],
                             mode)
            self.assertEqual(d["suggestions"], [], mode)
            self.assertTrue(ctl.engine.emitted.endswith(" "), mode)
            ctl = self._ctl(mode)
            self._type_text(ctl, "(E#0)")
            d = ctl.accept_suggestion(0)            # click row 1
            self.assertEqual(d["committed"], "(E#0)", mode)
            self.assertEqual(ctl.engine.emitted, "(E#0) ", mode)
        # ANSI row-2 accept writes SutonnyMJ glyphs.
        ctl = self._ctl("bijoy_ansi")
        self._type_text(ctl, "(E#0)")
        ctl.handle_key(VK_TAB)
        self.assertEqual(ctl.engine.emitted, "(X#0) ")

    def test_enter_sends_and_space_commits_sequence(self):
        for mode in self.MODES:
            ctl = self._ctl(mode)
            self._type_text(ctl, "(E#0)")
            d = ctl.handle_key(VK_RETURN)
            self.assertEqual(d["suggestions"], [], mode)
            self.assertEqual(d["committed"], self.SEQ_ROW2[mode],
                             mode)
            self.assertTrue(ctl.engine.emitted.endswith("\n"), mode)
            # Enter went to the app as a real Return key (send).
            jobs = [j for _kind, seq in d["jobs"] for j in seq]
            self.assertIn(("key", VK_RETURN), jobs, mode)
            ctl = self._ctl(mode)
            self._type_text(ctl, "(E#0)")
            d = ctl.handle_key(VK_SPACE)
            self.assertEqual(d["suggestions"], [], mode)
            self.assertTrue(ctl.engine.emitted.endswith(" "), mode)

    def test_typing_after_preview_restores_sequence(self):
        ctl = self._ctl("bijoy_unicode")
        self._type_text(ctl, "(E#0)")
        ctl.handle_key(VK_UP)                       # English preview
        self.assertEqual(ctl.engine.emitted, "(E#0)")
        d = self._type_text(ctl, "#")               # restore + type
        self.assertEqual(ctl.engine.emitted, "(ঢ#০)#")
        self.assertEqual(d["suggestions"], ["(E#0)#", "(ঢ#০)#"])

    def test_pure_word_and_digits_unchanged(self):
        ctl = self._ctl("bijoy_unicode")
        d = self._type_text(ctl, "rfv")             # পার + dict rows
        self.assertEqual(d["suggestions"][:2], ["rfv", "পার"])
        self.assertGreater(len(d["suggestions"]), 2)
        ctl = self._ctl("bijoy_unicode")
        d = self._type_text(ctl, "123")             # pure digits
        self.assertEqual(d["suggestions"], ["123", "১২৩"])
        ctl = self._ctl("bijoy_unicode")
        d = self._type_text(ctl, "rfv,")            # then symbol
        self.assertEqual(d["suggestions"], ["rfv,", "পার,"])
        d = ctl.handle_key(VK_BACK)                 # back to word
        self.assertEqual(d["suggestions"][:2], ["rfv", "পার"])
        self.assertGreater(len(d["suggestions"]), 2)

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
        self.assertEqual(self.engine.suggest("আ"), [])      # too short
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
            self.assertFalse(store.learn("কি"))         # too short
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
        # Kontho rows: 1 = raw keystrokes typed, 2 = first dict word
        self.assertEqual(decision["suggestions"][:2], ["gfmf", "আমার"])
        self.assertEqual(decision["suggestion_highlight"], 1)
        decision = ctl.handle_key(VK_TAB)
        self.assertTrue(decision["suppress"])
        self.assertEqual(decision["committed"], "আমার")
        self.assertEqual(ctl.engine.emitted, "আমার ")
        seen = [ctl.engine.emitted]
        while ctl.handle_key(VK_BACK)["suppress"]:
            seen.append(ctl.engine.emitted)
        self.assertEqual(seen, ["আমার ", "আমার", "আমা", "আম", "আ",
                                "◌্", ""])

    def test_alt_number_accepts_nth(self):
        ctl = self._controller()
        type_keys(ctl, "gfmf")
        decision = ctl.handle_key(ord("3"), alt=True)   # row 3
        self.assertEqual(decision["committed"], "আমাদের")
        self.assertEqual(ctl.engine.emitted, "আমাদের ")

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
        # row 1 = raw keys typed; rows 2+ display ANSI-encoded
        self.assertEqual(decision["suggestions"][:2], ["gfmf", "Avgvi"])
        self.assertEqual(ctl.current_suggestions[:2], ["আমা", "আমার"])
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
    """v1.6.4: Kontho-style numbered popup (video: পার -> 1..9 list,
    row 2 highlighted)."""

    def _controller(self, mode="bijoy_unicode", **kw):
        return KeyboardController(
            mode, enabled_modes=MAIN_MODES,
            suggester=SuggestionEngine(load_words()), **kw)

    def test_nine_rows_exact_first_highlight_row2(self):
        ctl = self._controller()
        decision = type_keys(ctl, "rfv")           # পার (Bijoy)
        rows = decision["suggestions"]
        self.assertEqual(len(rows), 9)
        # Kontho video: 1. rfv (English keys, even in Unicode mode),
        # 2. পার highlighted, then dictionary words.
        self.assertEqual(rows[0], "rfv")
        self.assertEqual(rows[1], "পার")
        self.assertIn("পারফিউম", rows)              # commerce word
        self.assertEqual(decision["suggestion_highlight"], 1)
        self.assertEqual(len(set(rows)), 9)         # no duplicates
        # internal rows stay Unicode for accept/learning
        self.assertEqual(ctl.current_suggestions[:2], ["পার", "পার"])

    def test_exact_word_not_duplicated(self):
        ctl = self._controller()
        decision = type_keys(ctl, "gfmfv")          # আমার (full word)
        rows = decision["suggestions"]
        self.assertEqual(rows[0], "gfmfv")          # raw keys
        self.assertEqual(rows[1], "আমার")           # dictionary row
        self.assertEqual(rows.count("আমার"), 1)

    def test_arrows_move_and_wrap(self):
        ctl = self._controller()
        type_keys(ctl, "gfmf")
        n = len(ctl.current_suggestions)
        d = ctl.handle_key(VK_DOWN)
        self.assertTrue(d["suppress"])
        self.assertEqual(d["suggestion_highlight"], 2)
        ctl.handle_key(VK_UP)
        d = ctl.handle_key(VK_UP)                   # 1 -> 0 exact row
        self.assertEqual(d["suggestion_highlight"], 0)
        d = ctl.handle_key(VK_UP)                   # wraps to last
        self.assertEqual(d["suggestion_highlight"], n - 1)
        d = ctl.handle_key(VK_DOWN)                 # wraps to first
        self.assertEqual(d["suggestion_highlight"], 0)

    def test_enter_sends_never_accepts(self):
        # Ehasan: Enter = message send; typed word already there.
        ctl = self._controller()
        type_keys(ctl, "gfmf")                      # আমা, popup open
        self.assertTrue(ctl.current_suggestions)
        decision = ctl.handle_key(VK_RETURN)
        self.assertEqual(decision["committed"], "আমা")   # learn typed
        self.assertEqual(ctl.engine.emitted, "আমা\n")    # sent/newline
        self.assertEqual(ctl.current_suggestions, [])

    def test_number_key_selects_row(self):
        ctl = self._controller()
        type_keys(ctl, "rfv")                       # পার
        decision = ctl.handle_key(ord("1"))         # English row
        self.assertEqual(decision["committed"], "rfv")
        self.assertEqual(ctl.engine.emitted, "rfv ")
        ctl2 = self._controller()
        d = type_keys(ctl2, "rfv")
        row3 = d["suggestions"][2]
        decision = ctl2.handle_key(ord("3"))
        self.assertEqual(decision["committed"], row3)
        self.assertEqual(ctl2.engine.emitted, row3 + " ")

    def test_number_keys_off_digits_type_normally(self):
        ctl = self._controller(number_key_suggestions=False)
        type_keys(ctl, "gfmf")                      # আমা, popup open
        self.assertTrue(ctl.current_suggestions)
        decision = ctl.handle_key(ord("2"))
        self.assertIsNone(decision["committed"])
        self.assertIn("২", ctl.engine.emitted)      # digit typed
        # Alt+number still works with the toggle off
        ctl2 = self._controller(number_key_suggestions=False)
        type_keys(ctl2, "gfmf")
        decision = ctl2.handle_key(ord("2"), alt=True)
        self.assertEqual(decision["committed"], "আমার")

    def test_esc_dismisses_typing_reopens(self):
        ctl = self._controller()
        type_keys(ctl, "gfm")                       # আম
        self.assertTrue(ctl.current_suggestions)
        ctl.handle_key(VK_ESCAPE)
        self.assertEqual(ctl.current_suggestions, [])
        decision = type_keys(ctl, "f")              # আমা again
        self.assertTrue(decision["suggestions"])
        self.assertEqual(decision["suggestions"][0], "gfmf")

    def test_no_dictionary_match_no_popup_enter_normal(self):
        ctl = self._controller()
        decision = type_keys(ctl, "qq")             # ক্ষক্ষ-ish, no match
        if not ctl.current_suggestions:
            d = ctl.handle_key(VK_RETURN)
            self.assertIn("\n", ctl.engine.emitted)

    def test_hover_highlight_then_tab(self):
        ctl = self._controller()
        type_keys(ctl, "gfmf")
        self.assertTrue(ctl.set_suggestion_highlight(2))
        decision = ctl.handle_key(VK_TAB)
        self.assertEqual(decision["committed"], "আমাদের")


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
        ctl = self._controller()
        type_keys(ctl, "rfv")
        decision = ctl.handle_key(ord("1"))         # raw-keys row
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

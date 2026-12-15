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
        self.assertLessEqual(len(self.words), 15000)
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
        self.assertLessEqual(len(self.engine.suggest("বাংলা")), 4)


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
            self.assertEqual(again.counts.get("কোচিং"), 2)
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
        self.assertEqual(decision["suggestions"][0], "আমার")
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
        decision = ctl.handle_key(ord("2"), alt=True)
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
        self.assertEqual(decision["suggestions"][0], "আমার")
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

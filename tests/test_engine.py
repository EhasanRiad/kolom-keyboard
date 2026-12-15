"""Engine tests -- run anywhere:  python -m unittest discover -s tests"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from engine import (CompositionEngine, compute_diff, render,
                    render_bijoy_unicode, render_phonetic)
from controller import KeyboardController, vk_to_token


def bijoy(keys):
    """'g f m f v' or 'gfmfv' -> rendered Unicode."""
    tokens = keys.split() if " " in keys else list(keys)
    return render_bijoy_unicode(tokens)


class BijoyUnicodeTest(unittest.TestCase):
    def test_words(self):
        cases = {
            "g f m f v": "আমার",
            "g f d m": "আমি",
            "h f Q V f": "বাংলা",
            "d j": "কি",
            "c j": "কে",
            "c j f": "কো",
            "c j X": "কৌ",
            "j g k": "ক্ত",
            "j m A": "কর্ম",
            "c l M": "দেশ",
            "d M j g N f": "শিক্ষা",
            "h f Q V f c l M": "বাংলাদেশ",
            "h g d": "বই",
            "F K A": "অর্থ",
            "d j g k": "ক্তি",
            "c j g k f": "ক্তো",
            "j z": "ক্র",
            "j Z": "ক্য",
            "d r z": "প্রি",
        }
        for keys, expected in cases.items():
            with self.subTest(keys=keys):
                self.assertEqual(bijoy(keys), expected)

    def test_independent_vowels(self):
        cases = {"F": "অ", "g f": "আ", "g d": "ই", "g D": "ঈ",
                 "g s": "উ", "g S": "ঊ", "g a": "ঋ", "g c": "এ",
                 "g C": "ঐ", "x": "ও", "g X": "ঔ"}
        for keys, expected in cases.items():
            with self.subTest(keys=keys):
                self.assertEqual(bijoy(keys), expected)

    def test_signs_and_digits(self):
        self.assertEqual(bijoy("h f Q"), "বাং")
        self.assertEqual(bijoy("n \\"), "সৎ")          # সরৎ-এর ৎ
        self.assertEqual(bijoy("l s | J"), "দুঃখ")
        self.assertEqual(render_bijoy_unicode(list("2026")), "২০২৬")
        self.assertEqual(render_bijoy_unicode(["j", "&"]), "কঁ")
        self.assertEqual(render_bijoy_unicode(["j", "G"]), "ক।")


class PhoneticTest(unittest.TestCase):
    def test_words(self):
        cases = {
            "amar": "আমার", "ami": "আমি", "bangla": "বাংলা",
            "bondhu": "বন্ধু", "shikkha": "শিক্ষা", "dhorrmo": "ধর্ম",
            "bidyaloy": "বিদ্যালয়", "bishwo": "বিশ্ব", "bhalO": "ভালো",
            "onek": "অনেক", "kemon": "কেমন", "tumi": "তুমি",
            "bOI": "বৈ", "boi": "বই", "ek`i": "একই",
            "kok": "কক", "kk": "ক্ক", "kt": "ক্ত",
            "korbo": "করব", "kd": "কদ", "km": "কম",
            "banga": "বাঙ্গা", "angul": "আঙ্গুল", "onko": "অঙ্ক",
            "chobi": "ছবি", "cobi": "চবি", "Taka": "টাকা", "Dhaka": "ঢাকা",
            "gyan": "জ্ঞান", "biggan": "বিজ্ঞান", "podma": "পদ্মা",
            "atma": "আত্মা", "jonmo": "জন্ম", "niyom": "নিয়ম",
            "du:kho": "দুঃখ", "ca^d": "চাঁদ", "$500": "৳৫০০",
            "okTOpas": "অক্টোপাস", "lokkhmI": "লক্ষ্মী", "onto": "অন্ত",
            "okkhor": "অক্ষর", "brahmoN": "ব্রাহ্মণ", "sombol": "সম্বল",
            "prosonno": "প্রসন্ন", "hoThat``": "হঠাৎ", "bybohar": "ব্যবহার",
            "k,,": "ক্‌", "ami.": "আমি।", "2026": "২০২৬",
        }
        for typed, expected in cases.items():
            with self.subTest(typed=typed):
                self.assertEqual(render_phonetic(list(typed)), expected)


class CompositionTest(unittest.TestCase):
    def test_diff(self):
        self.assertEqual(compute_diff("কে", "কো"), (1, "ো"))
        self.assertEqual(compute_diff("আমা", "আমার"), (0, "র"))
        self.assertEqual(compute_diff("কি", ""), (2, ""))
        self.assertEqual(compute_diff("", "ক"), (0, "ক"))

    def test_feed_and_backspace_pop(self):
        eng = CompositionEngine("bijoy_unicode")
        for tok in "gfmfv":
            eng.feed(tok)
        self.assertEqual(eng.emitted, "আমার")
        eng.backspace()                      # pop v (র)
        self.assertEqual(eng.emitted, "আমা")
        eng.backspace()                      # pop f (া)
        self.assertEqual(eng.emitted, "আম")
        for _ in range(3):
            eng.backspace()
        self.assertEqual(eng.emitted, "")
        self.assertIsNone(eng.backspace())   # empty -> key passes through

    def test_prekar_reorder_diff(self):
        eng = CompositionEngine("bijoy_unicode")
        self.assertEqual(eng.feed("d"), (0, "ি"))
        # ি shown provisionally, then replaced by কি
        self.assertEqual(eng.feed("j"), (1, "কি"))
        self.assertEqual(eng.emitted, "কি")


class ControllerTest(unittest.TestCase):
    def test_vk_to_token(self):
        self.assertEqual(vk_to_token(ord("J"), shift=False, caps=False), "j")
        self.assertEqual(vk_to_token(ord("J"), shift=True, caps=False), "J")
        self.assertEqual(vk_to_token(ord("J"), shift=False, caps=True), "J")
        self.assertEqual(vk_to_token(ord("7"), shift=True, caps=False), "&")
        self.assertEqual(vk_to_token(0xDC, shift=True, caps=False), "|")

    def test_mode_switches(self):
        ctl = KeyboardController("bijoy_unicode")
        d = ctl.handle_key(0x7B)  # F12
        self.assertTrue(d["suppress"])
        self.assertEqual(d["mode"], "english")
        d = ctl.handle_key(0x7B)  # F12 back to last Bangla mode
        self.assertEqual(d["mode"], "bijoy_unicode")
        d = ctl.handle_key(ord("F"), ctrl=True, alt=True)
        self.assertEqual(d["mode"], "phonetic")
        d = ctl.handle_key(ord("3"), ctrl=True, alt=True)
        self.assertEqual(d["mode"], "bijoy_ansi")

    def test_english_passthrough(self):
        ctl = KeyboardController("english")
        d = ctl.handle_key(ord("J"))
        self.assertFalse(d["suppress"])

    def test_bangla_typing_and_space_commit(self):
        ctl = KeyboardController("bijoy_unicode")
        for vk in [ord("G"), ord("F"), ord("M"), ord("F"), ord("V")]:
            d = ctl.handle_key(vk)
            self.assertTrue(d["suppress"])
        self.assertEqual(ctl.engine.emitted, "আমার")
        d = ctl.handle_key(0x20)  # space commits, queued after the word
        self.assertTrue(d["suppress"])
        self.assertEqual(d["jobs"], [("text", " ")])
        self.assertFalse(ctl.engine.active)
        # backspace with empty buffer passes through
        self.assertFalse(ctl.handle_key(0x08)["suppress"])

    def test_ctrl_combo_passes_and_resets(self):
        ctl = KeyboardController("phonetic")
        ctl.handle_key(ord("A"))
        d = ctl.handle_key(ord("C"), ctrl=True)
        self.assertFalse(d["suppress"])
        self.assertFalse(ctl.engine.active)



class BijoyAnsiTest(unittest.TestCase):
    """ANSI mode = Bijoy keystrokes -> Unicode -> SutonnyMJ encoding."""

    def test_keystroke_vectors(self):
        cases = {
            "g f m f v": "Avgvi",        # আমার
            "g f d m": "Avwg",           # আমি
            "h f Q V f": "evsjv",        # বাংলা
            "h f Q V f c l M": "evsjv‡`k",   # বাংলাদেশ
            "j m A": "Kg©",              # কর্ম
            "d M j g N j": "wk¶K",       # শিক্ষক
            "c j": "‡K",                 # কে
            "c j f": "‡Kv",              # কো
        }
        for keys, expected in cases.items():
            with self.subTest(keys=keys):
                self.assertEqual(render(keys.split(), "bijoy_ansi"), expected)

    def test_digits_stay_ascii(self):
        self.assertEqual(render(list("2026"), "bijoy_ansi"), "2026")


class ProbhatTest(unittest.TestCase):
    def test_words_logical_order(self):
        cases = {
            "vmar": "আমার",
            "baLla": "বাংলা",
            "ki": "কি",
            "k/f": "ক্ত",
            "An[k": "অনেক",
            "baLlaq[x": "বাংলাদেশ",
        }
        for keys, expected in cases.items():
            with self.subTest(keys=keys):
                self.assertEqual(render(list(keys), "probhat"), expected)


class ConverterTest(unittest.TestCase):
    def test_vectors_both_ways(self):
        from converter import unicode_to_bijoy, bijoy_to_unicode
        vectors = [
            ("আমার", "Avgvi"), ("আমি", "Avwg"), ("বাংলা", "evsjv"),
            ("বাংলাদেশ", "evsjv‡`k"), ("কোথায়", "‡Kv_vq"),
            ("কর্ম", "Kg©"), ("প্রথম", "cÖ_g"), ("কৃষক", "K„lK"),
            ("শিক্ষক", "wk¶K"), ("আমার সোনার বাংলা", "Avgvi ‡mvbvi evsjv"),
            ("বিশ্ব", "wek¦"), ("বন্ধু", "eÜy"), ("শিক্ষা", "wk¶v"),
        ]
        for uni, ansi in vectors:
            with self.subTest(uni=uni):
                self.assertEqual(unicode_to_bijoy(uni), ansi)
                self.assertEqual(bijoy_to_unicode(ansi), uni)

    def test_round_trips(self):
        from converter import unicode_to_bijoy, bijoy_to_unicode
        texts = [
            "বাংলাদেশ একটি নদী মাতৃক দেশ।",
            "আমার সোনার বাংলা, আমি তোমায় ভালোবাসি।",
            "বিশ্ববিদ্যালয়", "স্বাস্থ্য", "প্রধানমন্ত্রী", "সরকার",
            "কর্মকর্তা", "নির্দেশ", "স্থিতি", "কিন্তু", "স্ত্রী",
            "ক্ষমা", "জ্ঞান", "অঙ্ক", "দুঃখ", "চাঁদ", "২০২৬",
            "গুরুত্বপূর্ণ", "শ্রমিক", "ক্রম", "ত্রিভুজ", "বিদ্যালয়",
        ]
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(bijoy_to_unicode(unicode_to_bijoy(text)), text)

    def test_decode_variants(self):
        from converter import bijoy_to_unicode
        self.assertEqual(bijoy_to_unicode("wkÿK"), "শিক্ষক")   # modern ক্ষ
        self.assertEqual(bijoy_to_unicode("K…lK"), "কৃষক")    # … ৃ variant
        self.assertEqual(bijoy_to_unicode("we¯ÍvwiZ"), "বিস্তারিত")


if __name__ == "__main__":
    unittest.main()

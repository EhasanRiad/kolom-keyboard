"""v1.8.0 production polish: themes, settings export/import,
per-app mode memory, toolbar snapping, crash watchdog, learned
word management.  Pure logic only (polish.py / suggestions.py)."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import polish
from engine import MODES
from suggestions import SuggestionEngine, UserWords


class ThemeTest(unittest.TestCase):
    def test_light_is_design_b(self):
        palette = polish.theme_palette("light")
        self.assertEqual(palette["BG"], "#F7F3EA")     # warm paper
        self.assertEqual(palette["GREEN"], "#046A4A")  # deep green
        self.assertEqual(palette["RED"], "#DC2626")    # red dot

    def test_dark_differs_and_keeps_green_family(self):
        light = polish.theme_palette("light")
        dark = polish.theme_palette("dark")
        self.assertNotEqual(light["BG"], dark["BG"])
        self.assertNotEqual(light["CARD"], dark["CARD"])
        self.assertEqual(set(light), set(dark))  # same token set

    def test_unknown_theme_falls_back_light(self):
        self.assertEqual(polish.theme_palette("neon"),
                         polish.theme_palette("light"))


class SettingsSanitizeTest(unittest.TestCase):
    def test_new_install_gets_welcome(self):
        settings = polish.sanitize_settings(None, MODES, existed=False)
        self.assertFalse(settings["welcome_seen"])

    def test_upgrading_user_skips_welcome(self):
        settings = polish.sanitize_settings(
            {"mode": "bijoy_ansi"}, MODES, existed=True)
        self.assertTrue(settings["welcome_seen"])
        self.assertEqual(settings["mode"], "bijoy_ansi")

    def test_dark_theme_and_opacity_persist(self):
        settings = polish.sanitize_settings(
            {"theme": "dark", "topbar_opacity": 0.8,
             "welcome_seen": True}, MODES, existed=True)
        self.assertEqual(settings["theme"], "dark")
        self.assertEqual(settings["topbar_opacity"], 0.8)
        self.assertTrue(settings["welcome_seen"])

    def test_bad_values_are_clamped_or_dropped(self):
        settings = polish.sanitize_settings(
            {"theme": "neon", "topbar_opacity": 0.1, "mode": "bogus",
             "topbar_x": "left", "unknown_key": 1, "topbar": 0},
            MODES, existed=True)
        self.assertEqual(settings["theme"], "light")
        self.assertEqual(settings["topbar_opacity"], 0.55)
        self.assertEqual(settings["mode"], "bijoy_unicode")
        self.assertIsNone(settings["topbar_x"])
        self.assertNotIn("unknown_key", settings)
        self.assertFalse(settings["topbar"])

    def test_per_app_default_on(self):
        settings = polish.sanitize_settings(None, MODES, existed=False)
        self.assertTrue(settings["per_app_mode"])
        self.assertEqual(settings["per_app_modes"], {})


class ExportImportTest(unittest.TestCase):
    def test_roundtrip(self):
        settings = polish.sanitize_settings(
            {"theme": "dark", "mode": "bijoy_ansi",
             "per_app_modes": {"winword.exe": "bijoy_ansi"},
             "welcome_seen": True}, MODES, existed=True)
        words = {"পারফিউম": {"c": 7, "t": 123.0}}
        payload = polish.export_payload(settings, words, "1.8.0")
        imported, imported_words = polish.parse_import(
            json.dumps(payload, ensure_ascii=False), MODES)
        self.assertEqual(imported["theme"], "dark")
        self.assertEqual(imported["mode"], "bijoy_ansi")
        self.assertEqual(imported["per_app_modes"],
                         {"winword.exe": "bijoy_ansi"})
        self.assertEqual(imported_words["পারফিউম"]["c"], 7)

    def test_rejects_foreign_files(self):
        for text in ("not json", "{}", '{"kind": "other"}',
                     '{"kind": "kolom-settings"}'):
            with self.assertRaises(ValueError):
                polish.parse_import(text, MODES)

    def test_merge_user_words_keeps_higher_count(self):
        current = {"আমার": {"c": 3, "t": 10.0}}
        polish.merge_user_words(current, {
            "আমার": {"c": 9, "t": 5.0},
            "তোমার": {"c": 1, "t": 20.0}})
        self.assertEqual(current["আমার"], {"c": 9, "t": 10.0})
        self.assertEqual(current["তোমার"]["c"], 1)


class SnapTest(unittest.TestCase):
    WORK = (0, 0, 1920, 1040)

    def test_snaps_to_top_left(self):
        self.assertEqual(
            polish.snap_position(14, 20, 300, 34, self.WORK), (8, 8))

    def test_snaps_to_bottom_right(self):
        self.assertEqual(
            polish.snap_position(1600, 990, 300, 34, self.WORK),
            (1920 - 8 - 300, 1040 - 8 - 34))

    def test_middle_stays_put(self):
        self.assertEqual(
            polish.snap_position(700, 400, 300, 34, self.WORK),
            (700, 400))

    def test_clamped_inside_work_area(self):
        x, y = polish.snap_position(-500, 5000, 300, 34, self.WORK)
        self.assertEqual((x, y), (0, 1040 - 34))


class PerAppMemoryTest(unittest.TestCase):
    def test_remember_and_recall(self):
        memory = polish.PerAppMemory()
        self.assertTrue(memory.remember(
            r"C:\Program Files\WINWORD.EXE", "bijoy_ansi", MODES))
        self.assertEqual(
            memory.mode_for("winword.exe", MODES), "bijoy_ansi")
        self.assertIsNone(memory.mode_for("chrome.exe", MODES))

    def test_ignored_exes_never_remembered(self):
        memory = polish.PerAppMemory()
        for exe in ("KolomKeyboard.exe", "explorer.exe", ""):
            self.assertFalse(memory.remember(exe, "english", MODES))
            self.assertIsNone(memory.mode_for(exe, MODES))

    def test_disabled_optional_mode_not_applied(self):
        memory = polish.PerAppMemory({"notepad.exe": "probhat"})
        enabled = ("english", "bijoy_unicode", "bijoy_ansi")
        self.assertIsNone(memory.mode_for("notepad.exe", enabled))
        self.assertEqual(
            memory.mode_for("notepad.exe", MODES), "probhat")

    def test_sanitize_drops_junk(self):
        cleaned = polish.sanitize_per_app_modes(
            {"WINWORD.EXE": "bijoy_ansi", "explorer.exe": "english",
             "x.exe": "bogus", 5: "english"}, MODES)
        self.assertEqual(cleaned, {"winword.exe": "bijoy_ansi"})

    def test_forget(self):
        memory = polish.PerAppMemory({"chrome.exe": "bijoy_unicode"})
        self.assertTrue(memory.forget("chrome.exe"))
        self.assertFalse(memory.forget("chrome.exe"))


class CrashWatchdogTest(unittest.TestCase):
    def test_restarts_when_enabled(self):
        self.assertTrue(polish.restart_decision([], now=1000))

    def test_never_during_update_or_when_disabled(self):
        self.assertFalse(polish.restart_decision(
            [], now=1000, updating=True))
        self.assertFalse(polish.restart_decision(
            [], now=1000, enabled=False))

    def test_crash_loop_stops(self):
        history = [900, 950, 990]
        self.assertFalse(polish.restart_decision(history, now=1000))
        # Old restarts outside the window no longer count.
        self.assertTrue(polish.restart_decision(
            [0, 10, 20], now=100000))


class LearnedWordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "user_words.json")
        self.words = UserWords(self.path)
        for _ in range(3):
            self.words.learn("পারফিউম")
        self.words.learn("অর্ডার")

    def tearDown(self):
        self.tmp.cleanup()

    def test_sorted_and_star_lookup(self):
        self.assertEqual(self.words.sorted_words()[0], ("পারফিউম", 3))
        self.assertTrue(self.words.is_learned("পারফিউম"))
        self.assertFalse(self.words.is_learned("কুরিয়ার"))

    def test_delete_persists_and_engine_sees_it(self):
        engine = SuggestionEngine(["পারফিউম", "পার্সেল"],
                                  user_counts=self.words.counts)
        self.assertTrue(self.words.delete("পারফিউম"))
        self.assertFalse(self.words.is_learned("পারফিউম"))
        # Same dict object: the engine ranking drops it at once.
        self.assertNotIn("পারফিউম", engine.user_counts)
        reloaded = UserWords.load(self.path)
        self.assertFalse(reloaded.is_learned("পারফিউম"))
        self.assertTrue(reloaded.is_learned("অর্ডার"))

    def test_clear(self):
        self.assertEqual(self.words.clear(), 2)
        self.assertEqual(self.words.sorted_words(), [])
        self.assertEqual(UserWords.load(self.path).counts, {})


if __name__ == "__main__":
    unittest.main()

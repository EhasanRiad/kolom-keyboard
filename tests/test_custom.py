"""v2.1.0 tests: আমার নিজের সাজেশন (custom snippets).

Settings CRUD logic lives in custom.CustomSuggestions (pure Python);
the popup behaviour is controller-level: custom mode replaces the
dictionary rows with saved-suggestion names, arrows only highlight,
Tab/click inserts the full saved text exactly (Shift+Enter line
breaks, no trailing space), Enter still sends.

Run anywhere:  python -m unittest discover -s tests
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller import KeyboardController
from custom import (CustomSuggestions, clean_entry, export_payload,
                    migrate_entries, parse_entries, parse_import,
                    seed_path, _text_hash)
from suggestions import SuggestionEngine

VK_TAB, VK_ESCAPE, VK_SPACE, VK_BACK = 0x09, 0x1B, 0x20, 0x08
VK_RETURN, VK_UP, VK_DOWN = 0x0D, 0x26, 0x28

ENTRIES = [
    {"name": "দাম", "text": "আসসালামু আলাইকুম।\nদাম ৫৫০ টাকা।\nঅর্ডার করুন।"},
    {"name": "দামি পণ্য", "text": "প্রিমিয়াম পণ্যের বিবরণ।"},
    {"name": "ঠিকানা", "text": "দোকান ১২, ঢাকা।"},
    {"name": "price list", "text": "Price: 550 BDT"},
]


def type_keys(ctl, keys):
    decision = None
    for ch in keys:
        vk = ord(ch.upper()) if ch.isalpha() else ord(ch)
        decision = ctl.handle_key(vk, shift=ch.isupper())
    return decision


def make_ctl(custom=True, mode="bijoy_unicode", entries=ENTRIES):
    store = CustomSuggestions(entries=[dict(e) for e in entries])
    return KeyboardController(
        mode,
        suggester=SuggestionEngine(["দামি", "দাম্ভিক", "পারফিউম"]),
        custom_enabled=custom, custom_store=store)


def jobs_text(jobs):
    """Flatten decision jobs to (backspaces, inserted, shift_enters)."""
    back = shift_enters = 0
    text = []
    stack = list(jobs)
    while stack:
        kind, payload = stack.pop(0)
        if kind == "sequence":
            stack = list(payload) + stack
        elif kind == "backspace":
            back += payload
        elif kind == "text":
            text.append(payload)
        elif kind == "shift_enter":
            shift_enters += 1
            text.append("\n")
        elif kind == "paste":
            back += payload[0]
            text.append(payload[1])
        elif kind == "key":
            text.append({VK_RETURN: "\n", VK_TAB: "\t"}.get(payload, ""))
    return back, "".join(text), shift_enters


class StoreTest(unittest.TestCase):
    def test_crud_and_duplicate_guard(self):
        store = CustomSuggestions()
        i = store.add(" দাম ", "লাইন ১\r\nলাইন ২\n")
        self.assertEqual(store.entries[i],
                         {"name": "দাম", "text": "লাইন ১\nলাইন ২"})
        with self.assertRaises(ValueError):
            store.add("দাম", "অন্য লেখা")
        with self.assertRaises(ValueError):
            store.add("", "লেখা")
        with self.assertRaises(ValueError):
            store.add("নাম", "  ")
        store.update(i, "মূল্য", "নতুন লেখা")
        self.assertEqual(store.entries[i]["name"], "মূল্য")
        self.assertTrue(store.delete(i))
        self.assertFalse(store.delete(i))
        self.assertEqual(store.entries, [])

    def test_search_name_and_text(self):
        store = CustomSuggestions(entries=ENTRIES)
        self.assertEqual([e["name"] for _i, e in store.search("দাম")],
                         ["দাম", "দামি পণ্য"])
        self.assertEqual([e["name"] for _i, e in store.search("ঢাকা")],
                         ["ঠিকানা"])
        self.assertEqual(len(store.search("")), len(ENTRIES))
        self.assertEqual(store.search("নেই"), [])

    def test_match_ranking_prefix_word_substring_raw(self):
        store = CustomSuggestions(entries=[
            {"name": "আমার দাম", "text": "x"},
            {"name": "দাম", "text": "x"},
            {"name": "সুদাম", "text": "x"},
            {"name": "price list", "text": "x"},
            {"name": "অন্য", "text": "x"},
        ])
        names = [e["name"] for e in store.match("দা", "lf", limit=3)]
        self.assertEqual(names, ["দাম", "আমার দাম", "সুদাম"])
        # English name answers to the raw keystrokes.
        self.assertEqual(
            [e["name"] for e in store.match("pr", "pr")], ["price list"])
        self.assertEqual(store.match("", ""), [])
        self.assertEqual(store.match("ঝ", "x"), [])

    def test_persistence_seed_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            user = os.path.join(tmp, "custom_suggestions.json")
            seed = os.path.join(tmp, "seed.json")
            with open(seed, "w", encoding="utf-8") as fh:
                json.dump(export_payload(ENTRIES), fh, ensure_ascii=False)
            store = CustomSuggestions.load(user, seed=seed)
            self.assertEqual(len(store.entries), len(ENTRIES))
            self.assertTrue(os.path.exists(user))   # seeded user file
            store.delete(0)
            again = CustomSuggestions.load(user, seed=seed)
            self.assertEqual(len(again.entries), len(ENTRIES) - 1)
            # Corrupt user file: loads empty, not overwritten on load.
            with open(user, "w", encoding="utf-8") as fh:
                fh.write("{broken")
            broken = CustomSuggestions.load(user, seed=seed)
            self.assertEqual(broken.entries, [])
            with open(user, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "{broken")

    def test_seed_migration_replaces_old_preserves_user(self):
        old = [{"name": "সালাম", "text": "পুরোনো চাপা লেখা"},
               {"name": "অ্যাডমিন পুরোনো", "text": "অ্যাডমিন লেখা"}]
        old_hashes = {e["name"]: _text_hash(e["text"]) for e in old}
        new_seed = [{"name": "সালাম", "text": "নতুন\nফরম্যাটসহ"},
                    {"name": "প্রাইস", "text": "দাম\nName -"}]
        # Untouched old seed only -> exactly the new seed.
        self.assertEqual(migrate_entries(old, new_seed, old_hashes),
                         new_seed)
        # User-added + user-edited entries survive; edited wins.
        existing = old + [{"name": "আমার নিজের", "text": "নিজের লেখা"},
                          {"name": "প্রাইস", "text": "আমার বদলানো দাম"}]
        # প্রাইস edited is not in old seed, সালাম untouched replaced.
        result = migrate_entries(existing, new_seed, old_hashes)
        self.assertEqual([e["name"] for e in result],
                         ["সালাম", "প্রাইস", "আমার নিজের"])
        self.assertEqual(result[0]["text"], "নতুন\nফরম্যাটসহ")
        self.assertEqual(result[1]["text"], "আমার বদলানো দাম")
        self.assertEqual(result[2]["text"], "নিজের লেখা")

    def test_load_migrates_v210_user_file_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            user = os.path.join(tmp, "custom_suggestions.json")
            seed = os.path.join(tmp, "seed.json")
            with open(seed, "w", encoding="utf-8") as fh:
                json.dump(export_payload(ENTRIES), fh, ensure_ascii=False)
            # v2.1.0 user file: no seed_version, old collapsed entries
            # (names from the real old seed, untouched texts unknown
            # here, so use a user-added entry to prove preservation
            # and check the new seed lands + version is stamped).
            with open(user, "w", encoding="utf-8") as fh:
                json.dump({"app": "Kolom Keyboard", "kind": "x",
                           "version": "", "entries": [
                               {"name": "আমার নিজের",
                                "text": "নিজের লেখা"}]},
                          fh, ensure_ascii=False)
            store = CustomSuggestions.load(user, seed=seed)
            names = [e["name"] for e in store.entries]
            self.assertIn("দাম", names)          # new seed arrived
            self.assertIn("আমার নিজের", names)   # user entry kept
            with open(user, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["seed_version"], 2)
            # Second load: no re-migration, deletes stick.
            store.delete(0)
            again = CustomSuggestions.load(user, seed=seed)
            self.assertEqual(len(again.entries), len(store.entries))

    def test_import_export_shapes_and_merge(self):
        store = CustomSuggestions(entries=ENTRIES)
        payload = export_payload(store.entries, "2.1.0")
        self.assertEqual(parse_import(json.dumps(payload)), ENTRIES)
        self.assertEqual(parse_import(json.dumps(ENTRIES)), ENTRIES)
        self.assertEqual(
            parse_import(json.dumps({"দাম": "লেখা"}, ensure_ascii=False)),
            [{"name": "দাম", "text": "লেখা"}])
        with self.assertRaises(ValueError):
            parse_import("not json")
        with self.assertRaises(ValueError):
            parse_import('{"entries": []}')
        added, updated = store.import_entries([
            {"name": "দাম", "text": "নতুন দাম"},
            {"name": "নতুন", "text": "নতুন লেখা"},
        ])
        self.assertEqual((added, updated), (1, 1))
        self.assertEqual(store.entries[0]["text"], "নতুন দাম")
        self.assertEqual(store.entries[-1]["name"], "নতুন")

    def test_parse_entries_skips_junk_and_dedupes(self):
        rows = [{"name": "ক", "text": "১"}, {"name": "", "text": "x"},
                "junk", {"name": "ক", "text": "২"},
                {"name": "খ"}, {"name": "গ", "text": "৩"}]
        self.assertEqual(parse_entries(rows),
                         [{"name": "ক", "text": "২"},
                          {"name": "গ", "text": "৩"}])
        self.assertEqual(clean_entry(" ক ", "\nলেখা\n\n"),
                         {"name": "ক", "text": "লেখা"})

    def test_bundled_seed_is_valid_examples(self):
        with open(seed_path(), encoding="utf-8") as fh:
            entries = parse_entries(json.load(fh))
        self.assertEqual(len(entries), 142)  # Mine only, exact format
        names = [e["name"] for e in entries]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("সালাম", names)
        self.assertEqual(names[-1], "অর্ডার করতে নিচের তথ্যগুলি দিন")
        self.assertNotIn("অভিযোগ ফ্রম", names)   # Admin, excluded
        self.assertNotIn("শপের ঠিকানা", names)   # Admin, excluded
        self.assertGreaterEqual(
            sum("\n" in e["text"] for e in entries), 80)
        price = next(e for e in entries if e["name"] == "প্রাইস")
        self.assertIn("\nName - \nMobile", price["text"])  # exact line breaks


class CustomPopupTest(unittest.TestCase):
    def test_rows_custom_on_dictionary_off(self):
        ctl = make_ctl(custom=True)
        d = type_keys(ctl, "lf")          # দা
        self.assertEqual(d["suggestions"],
                         ["lf", "দা", "দাম", "দামি পণ্য"])
        self.assertEqual(d["suggestion_highlight"], 1)
        self.assertNotIn("দাম্ভিক", d["suggestions"])   # no dictionary

    def test_rows_custom_off_unchanged(self):
        ctl = make_ctl(custom=False)
        d = type_keys(ctl, "lf")
        self.assertEqual(d["suggestions"][:2], ["lf", "দা"])
        self.assertIn("দামি", d["suggestions"])          # dictionary
        self.assertNotIn("দাম", d["suggestions"][2:])    # no custom
        self.assertEqual(ctl.current_custom, [])

    def test_no_match_still_rows_1_2(self):
        ctl = make_ctl(custom=True)
        d = type_keys(ctl, "rfv")         # পার, no custom match
        self.assertEqual(d["suggestions"], ["rfv", "পার"])

    def test_max_five_rows(self):
        entries = [{"name": f"দাম {i}", "text": "x"} for i in range(10)]
        ctl = make_ctl(custom=True, entries=entries)
        d = type_keys(ctl, "lf")
        self.assertEqual(len(d["suggestions"]), 5)

    def test_arrow_highlight_only_no_live_replace(self):
        ctl = make_ctl(custom=True)
        type_keys(ctl, "lfm")             # দাম
        d = ctl.handle_key(VK_DOWN)       # -> custom row দাম
        self.assertEqual(d["suggestion_highlight"], 2)
        self.assertEqual(d["jobs"], [])
        self.assertEqual(ctl.engine.emitted, "দাম")   # text untouched
        d = ctl.handle_key(VK_DOWN)       # -> দামি পণ্য
        self.assertEqual(d["jobs"], [])
        self.assertEqual(ctl.engine.emitted, "দাম")
        d = ctl.handle_key(VK_UP)
        d = ctl.handle_key(VK_UP)         # back to typed word
        self.assertEqual(d["suggestion_highlight"], 1)
        self.assertEqual(ctl.engine.emitted, "দাম")

    def test_tab_inserts_full_multiline_exactly(self):
        ctl = make_ctl(custom=True)
        type_keys(ctl, "lfm")             # দাম
        ctl.handle_key(VK_DOWN)           # highlight custom দাম
        d = ctl.handle_key(VK_TAB)
        back, text, shift_enters = jobs_text(d["jobs"])
        self.assertEqual(back, len("দাম"))
        self.assertEqual(text, ENTRIES[0]["text"])   # exact, no space
        self.assertEqual(shift_enters, 0)            # one paste job
        self.assertEqual([k for k, _p in d["jobs"]], ["paste"])
        self.assertEqual(d["suggestions"], [])
        self.assertIsNone(d["committed"])            # name not learned
        self.assertFalse(ctl.engine.active)          # tracking dropped

    def test_click_inserts_and_single_line_no_space(self):
        ctl = make_ctl(custom=True)
        type_keys(ctl, "lf")
        d = ctl.accept_suggestion(3)      # দামি পণ্য
        _back, text, _se = jobs_text(d["jobs"])
        self.assertEqual(text, "প্রিমিয়াম পণ্যের বিবরণ।")

    def test_enter_sends_typed_word_not_custom(self):
        ctl = make_ctl(custom=True)
        type_keys(ctl, "lfm")
        ctl.handle_key(VK_DOWN)           # custom highlighted
        d = ctl.handle_key(VK_RETURN)
        _back, text, shift_enters = jobs_text(d["jobs"])
        self.assertEqual(text, "\n")      # send, no big text inserted
        self.assertEqual(shift_enters, 0)
        self.assertEqual(d["committed"], "দাম")

    def test_esc_and_typing_after_highlight(self):
        ctl = make_ctl(custom=True)
        type_keys(ctl, "lf")
        ctl.handle_key(VK_DOWN)
        d = ctl.handle_key(VK_ESCAPE)
        self.assertEqual(d["suggestions"], [])
        self.assertEqual(ctl.engine.emitted, "দা")
        ctl2 = make_ctl(custom=True)
        type_keys(ctl2, "lf")
        ctl2.handle_key(VK_DOWN)
        d = type_keys(ctl2, "m")          # typing continues দাম
        self.assertEqual(ctl2.engine.emitted, "দাম")
        self.assertEqual(d["suggestions"][:2], ["lfm", "দাম"])

    def test_row1_english_still_live_and_accept(self):
        ctl = make_ctl(custom=True)
        type_keys(ctl, "lfm")
        d = ctl.handle_key(VK_UP)         # row 1 English preview
        self.assertEqual(ctl.engine.emitted, "lfm")
        d = ctl.handle_key(VK_DOWN)       # typed word back
        self.assertEqual(ctl.engine.emitted, "দাম")
        ctl.handle_key(VK_UP)
        d = ctl.handle_key(VK_DOWN)
        d = ctl.handle_key(VK_DOWN)       # custom after preview cycle
        self.assertEqual(ctl.engine.emitted, "দাম")
        d = ctl.handle_key(VK_TAB)
        _back, text, _se = jobs_text(d["jobs"])
        self.assertEqual(text, ENTRIES[0]["text"])

    def test_toggle_off_restores_dictionary(self):
        ctl = make_ctl(custom=True)
        type_keys(ctl, "lf")
        ctl.set_custom_enabled(False)
        d = type_keys(ctl, "m")
        self.assertNotIn("দাম", d["suggestions"][2:])
        ctl.set_custom_enabled(True)
        ctl.reset_buffer()
        d = type_keys(ctl, "lf")
        self.assertIn("দাম", d["suggestions"])

    def test_digit_and_sequence_rows_can_match_custom(self):
        entries = [{"name": "১২৩ অফার", "text": "অফার লেখা"},
                   {"name": "#অফার", "text": "হ্যাশ লেখা"}]
        ctl = make_ctl(custom=True, entries=entries)
        d = type_keys(ctl, "123")
        self.assertEqual(d["suggestions"], ["123", "১২৩", "১২৩ অফার"])
        ctl.reset_buffer()
        d = ctl.handle_key(ord("3"), shift=True)   # # key
        self.assertEqual(d["suggestions"], ["#", "#", "#অফার"])
        d = ctl.accept_suggestion(2)
        _back, text, _se = jobs_text(d["jobs"])
        self.assertEqual(text, "হ্যাশ লেখা")

    def test_ansi_display_names_exact_insert_exact(self):
        ctl = make_ctl(custom=True, mode="bijoy_ansi")
        d = type_keys(ctl, "lfm")
        self.assertEqual(d["suggestions"][2], "দাম")  # not ANSI glyphs
        d = ctl.accept_suggestion(2)
        _back, text, _se = jobs_text(d["jobs"])
        self.assertEqual(text, ENTRIES[0]["text"])


class SettingsAndWiringTest(unittest.TestCase):
    def test_settings_key_sanitised(self):
        import polish
        from engine import MODES
        s = polish.sanitize_settings(
            {"custom_suggestions_enabled": True}, MODES)
        self.assertTrue(s["custom_suggestions_enabled"])
        s = polish.sanitize_settings({}, MODES)
        self.assertFalse(s["custom_suggestions_enabled"])
        payload = polish.export_payload(s, {}, "2.1.0")
        self.assertIn("custom_suggestions_enabled", payload["settings"])

    def test_version_and_workflow_seed_bundled(self):
        from version import APP_VERSION
<<<<<<< HEAD
        self.assertEqual(APP_VERSION, "2.1.8")
=======
        self.assertEqual(APP_VERSION, "2.2.0")
>>>>>>> 1726847 (picture)
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(
                root, ".github", "workflows", "build-windows.yml"),
                encoding="utf-8") as fh:
            workflow = fh.read()
        self.assertIn('custom_seed.json;.', workflow)
        self.assertIn("workflow_dispatch", workflow)
        self.assertNotIn("push:", workflow.split("permissions:")[0])

    def test_import_tool_converts_tsv_and_json(self):
        import subprocess
        root = os.path.join(os.path.dirname(__file__), "..")
        with tempfile.TemporaryDirectory() as tmp:
            tsv = os.path.join(tmp, "in.tsv")
            out = os.path.join(tmp, "seed.json")
            with open(tsv, "w", encoding="utf-8") as fh:
                fh.write("দাম\tলাইন ১\\nলাইন ২\nঠিকানা\tঢাকা\n")
            r = subprocess.run(
                [sys.executable,
                 os.path.join(root, "tools", "import_custom.py"),
                 tsv, out], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as fh:
                entries = parse_entries(json.load(fh))
            self.assertEqual(entries[0],
                             {"name": "দাম", "text": "লাইন ১\nলাইন ২"})
            self.assertEqual(len(entries), 2)


if __name__ == "__main__":
    unittest.main()

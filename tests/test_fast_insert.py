"""v2.1.1: fast custom-message insertion (clipboard paste)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fast_insert import (KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, VK_RETURN,
                         VK_SHIFT, VK_TAB, build_batch_events,
                         insert_text_fast, normalize)


class FakeClipboard:
    def __init__(self, text="আগের কপি", fail=False):
        self.text = text
        self.fail = fail
        self.sets = []

    def get_text(self):
        if self.fail:
            raise OSError("clipboard busy")
        return self.text

    def set_text(self, text):
        if self.fail:
            raise OSError("clipboard busy")
        self.text = text
        self.sets.append(text)


class FakeTimer:
    instances = []

    def __init__(self, delay, fn):
        self.delay, self.fn, self.daemon = delay, fn, False
        FakeTimer.instances.append(self)

    def start(self):
        pass


class FastInsertTest(unittest.TestCase):
    def setUp(self):
        FakeTimer.instances = []

    def test_clipboard_paste_and_restore(self):
        clip = FakeClipboard()
        pasted, batches, logs = [], [], []
        path = insert_text_fast(
            "লাইন ১\r\nলাইন ২", clipboard=clip,
            send_paste=lambda: pasted.append(clip.text),
            send_batch=batches.append,
            timer_factory=FakeTimer, log=logs.append)
        self.assertEqual(path, "clipboard")
        self.assertEqual(pasted, ["লাইন ১\nলাইন ২"])   # CRLF normalized
        self.assertEqual(batches, [])
        self.assertIn("clipboard", logs[0])
        FakeTimer.instances[0].fn()                      # restore fires
        self.assertEqual(clip.text, "আগের কপি")

    def test_restore_skipped_if_user_copied_something_else(self):
        clip = FakeClipboard()
        insert_text_fast("মেসেজ", clipboard=clip,
                         send_paste=lambda: None,
                         send_batch=lambda e: None,
                         timer_factory=FakeTimer)
        clip.text = "নতুন কপি"
        FakeTimer.instances[0].fn()
        self.assertEqual(clip.text, "নতুন কপি")

    def test_empty_previous_clipboard_restores_empty(self):
        clip = FakeClipboard(text=None)
        insert_text_fast("মেসেজ", clipboard=clip,
                         send_paste=lambda: None,
                         send_batch=lambda e: None,
                         timer_factory=FakeTimer)
        FakeTimer.instances[0].fn()
        self.assertEqual(clip.text, "")

    def test_clipboard_failure_falls_back_to_one_batch(self):
        batches = []
        path = insert_text_fast(
            "ক\nখ", clipboard=FakeClipboard(fail=True),
            send_paste=lambda: self.fail("must not paste"),
            send_batch=batches.append, timer_factory=FakeTimer)
        self.assertEqual(path, "batch")
        self.assertEqual(len(batches), 1)                # single SendInput
        self.assertEqual(batches[0], build_batch_events("ক\nখ"))

    def test_batch_events_newline_is_shift_enter(self):
        events = build_batch_events("a\nb\t😀")
        self.assertIn((VK_SHIFT, 0, 0), events)
        self.assertIn((VK_RETURN, 0, 0), events)
        self.assertIn((VK_TAB, 0, 0), events)
        # no bare Return (would send in chat)
        for i, (vk, _s, flags) in enumerate(events):
            if vk == VK_RETURN and not flags & KEYEVENTF_KEYUP:
                self.assertEqual(events[i - 1], (VK_SHIFT, 0, 0))
        # emoji as surrogate pair, unicode down/up each
        scans = [s for _v, s, f in events if f & KEYEVENTF_UNICODE]
        self.assertIn(0xD83D, scans)
        self.assertIn(0xDE00, scans)

    def test_normalize(self):
        self.assertEqual(normalize("a\r\nb\rc"), "a\nb\nc")


if __name__ == "__main__":
    unittest.main()

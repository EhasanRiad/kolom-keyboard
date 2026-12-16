import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except Exception:       # pragma: no cover
    HAVE_QT = False

import caret
import winutil


class NativeHelpersTest(unittest.TestCase):
    def test_off_windows_are_safe_noops(self):
        if winutil.IS_WIN:
            self.skipTest("Windows")
        self.assertIsNone(caret.locate())
        self.assertIsNone(winutil.monitor_info(10, 10))
        self.assertIsNone(winutil.cursor_pos())
        self.assertFalse(winutil.move_window(1, 0, 0))


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class PopupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def test_popup_height_follows_row_count(self):
        import qt_ui
        pop = qt_ui.SuggestionPopup()
        pop.set_content(["rfv", "পার", "পারে"], 1)
        h3 = pop.height()
        pop.set_content(["rfv", "পার", "পারে", "পারি", "পারফিউম"], 1)
        self.assertEqual(pop.height() - h3, 2 * pop.ROW_H)

    def test_active_row_is_clamped(self):
        import qt_ui
        pop = qt_ui.SuggestionPopup()
        pop.set_content(["a", "b"], 9)
        self.assertEqual(pop.active, 1)


if __name__ == "__main__":
    unittest.main()

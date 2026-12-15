import json, os, tempfile, time, unittest
from suggestions import UserWords


class DeferredSaveTest(unittest.TestCase):
    def test_deferred_save_is_debounced_and_flushes(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "u.json")
            uw = UserWords(path)
            uw.deferred_save = True
            self.assertTrue(uw.learn("আমার"))
            self.assertFalse(os.path.exists(path))   # not written yet
            uw.flush()
            with open(path, encoding="utf-8") as fh:
                self.assertIn("আমার", json.load(fh))

    def test_default_saves_immediately(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "u.json")
            uw = UserWords(path)
            uw.learn("আমার")
            self.assertTrue(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()

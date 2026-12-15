import os
import tempfile
import unittest

import updater


class UpdaterTests(unittest.TestCase):
    def test_version_compare(self):
        self.assertTrue(updater.is_newer("1.5.0", "1.4.1"))
        self.assertTrue(updater.is_newer("v1.10.0", "1.9.9"))
        self.assertFalse(updater.is_newer("1.4.1", "1.4.1"))
        self.assertFalse(updater.is_newer("1.3.9", "1.4.0"))

    def test_repo_configured(self):
        self.assertFalse(updater.repo_configured(""))
        self.assertFalse(updater.repo_configured("YOUR_USERNAME/YOUR_REPO"))
        self.assertTrue(updater.repo_configured("ehasan/kolom-keyboard"))

    def test_pick_release(self):
        data = {"tag_name": "v1.5.0", "body": "notes", "html_url": "u",
                "assets": [
                    {"name": "other.zip"},
                    {"name": updater.ASSET_NAME, "size": 5,
                     "browser_download_url": "https://github.com/x/y/a.exe",
                     "digest": "sha256:ABCDEF"}]}
        info = updater.pick_release(data)
        self.assertEqual(info["version"], "1.5.0")
        self.assertEqual(info["sha256"], "abcdef")
        self.assertEqual(info["url"], "https://github.com/x/y/a.exe")

    def test_pick_release_without_asset(self):
        with self.assertRaises(updater.UpdateError):
            updater.pick_release({"tag_name": "v2", "assets": []})

    def test_download_rejects_foreign_host(self):
        with self.assertRaises(updater.UpdateError):
            updater.download({"url": "http://evil.example/a.exe",
                              "size": 0, "sha256": ""})

    def test_sha256(self):
        with tempfile.NamedTemporaryFile(delete=False) as fh:
            fh.write(b"abc")
        try:
            self.assertEqual(
                updater.sha256_of(fh.name),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        finally:
            os.remove(fh.name)


if __name__ == "__main__":
    unittest.main()

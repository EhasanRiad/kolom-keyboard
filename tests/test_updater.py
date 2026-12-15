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


class UpdateHelperTests(unittest.TestCase):
    """v1.6.1: detached helper installs only after the app has exited."""

    def _script(self, base):
        return updater.build_helper_script(
            os.path.join(base, "kolom-update-x", updater.ASSET_NAME),
            os.path.join(base, "Programs", "KolomKeyboard",
                         "KolomKeyboard.exe"),
            base_dir=base)

    def test_helper_waits_for_process_then_installs_and_relaunches(self):
        with tempfile.TemporaryDirectory() as base:
            script = self._script(base)
        # Waits (polling, ~60s) for every KolomKeyboard.exe to exit.
        self.assertIn("Get-Process -Name 'KolomKeyboard'", script)
        self.assertIn("AddSeconds(60)", script)
        self.assertIn("Start-Sleep -Milliseconds 500", script)
        # Silent install with Inno log, no close-applications forcing:
        # that silently aborted when the exe was locked (v1.5.0 failure).
        self.assertIn("/VERYSILENT", script)
        self.assertIn("/SUPPRESSMSGBOXES", script)
        self.assertIn("/NORESTART", script)
        self.assertIn("/LOG=", script)
        self.assertIn("update-install.log", script)
        self.assertNotIn("CLOSEAPPLICATIONS", script)
        # Installer exit code logged; app relaunched by the helper itself.
        self.assertIn("installer exit code $exitCode", script)
        self.assertIn("KolomKeyboard.exe", script)
        self.assertIn("'--background'", script)
        # Cleanup of downloaded installer and the helper script itself.
        self.assertIn("Remove-Item -LiteralPath $installer", script)
        self.assertIn("Remove-Item -LiteralPath $PSCommandPath", script)
        # Install happens after the wait loop in the script.
        self.assertLess(script.index("AddSeconds(60)"),
                        script.index("/VERYSILENT"))

    def test_helper_quotes_paths_with_spaces_and_apostrophes(self):
        script = updater.build_helper_script(
            r"C:\Temp\kolom-update-x\KolomKeyboard-Setup.exe",
            r"C:\Users\O'Brien User\KolomKeyboard.exe",
            base_dir=r"C:\Users\O'Brien User\AppData\Roaming\KolomKeyboard")
        self.assertIn(r"'C:\Users\O''Brien User\KolomKeyboard.exe'", script)

    def test_write_and_launch_helper_detached(self):
        calls = []

        def fake_popen(cmd, **kwargs):
            calls.append((cmd, kwargs))

        with tempfile.TemporaryDirectory() as base:
            os.environ["_PYI_TEST_MARKER"] = "1"
            try:
                helper = updater.launch_installer(
                    os.path.join(base, updater.ASSET_NAME),
                    app_exe=os.path.join(base, "KolomKeyboard.exe"),
                    base_dir=base, popen=fake_popen, platform="win32")
            finally:
                del os.environ["_PYI_TEST_MARKER"]
            self.assertTrue(os.path.exists(helper))
            with open(helper, "rb") as fh:
                self.assertTrue(fh.read().startswith(b"\xef\xbb\xbf"))
            with open(os.path.join(base, "update.log"),
                      encoding="utf-8") as fh:
                self.assertIn("helper spawned", fh.read())
        cmd, kwargs = calls[0]
        self.assertEqual(cmd[0], "powershell.exe")
        self.assertIn("-File", cmd)
        self.assertIn(helper, cmd)
        self.assertNotIn("_PYI_TEST_MARKER", kwargs["env"])
        self.assertTrue(kwargs["creationflags"] & 0x00000008)  # detached
        # The installer itself must not be launched directly any more.
        self.assertNotIn(updater.ASSET_NAME, cmd)

    def test_log_update_appends_timestamped_lines(self):
        with tempfile.TemporaryDirectory() as base:
            updater.log_update("download done", base_dir=base)
            updater.log_update("helper spawned", base_dir=base)
            with open(os.path.join(base, "update.log"),
                      encoding="utf-8") as fh:
                lines = fh.read().strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith("download done"))
        self.assertRegex(lines[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ")

    def test_hard_exit_always_exits_even_if_cleanup_fails(self):
        exits = []
        updater.hard_exit(cleanup=lambda: (_ for _ in ()).throw(
            RuntimeError("boom")), exit_func=exits.append)
        self.assertEqual(exits, [0])

    def test_hard_exit_runs_cleanup_first(self):
        order = []
        updater.hard_exit(cleanup=lambda: order.append("cleanup"),
                          exit_func=lambda code: order.append(code))
        self.assertEqual(order, ["cleanup", 0])


class SingleInstanceRetryTests(unittest.TestCase):
    """Relaunched app must wait for the old instance to finish exiting."""

    def test_mutex_retry_succeeds_when_old_instance_exits(self):
        import app
        attempts = iter([False, False, False, True])
        now = [0.0]
        result = app._wait_for_single_instance(
            lambda: next(attempts), timeout=15.0, interval=0.25,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            clock=lambda: now[0])
        self.assertTrue(result)
        self.assertLess(now[0], 15.0)

    def test_mutex_retry_gives_up_after_timeout(self):
        import app
        now = [0.0]
        calls = [0]

        def acquire():
            calls[0] += 1
            return False

        result = app._wait_for_single_instance(
            acquire, timeout=15.0, interval=0.25,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            clock=lambda: now[0])
        self.assertFalse(result)
        self.assertGreaterEqual(now[0], 15.0)
        self.assertGreater(calls[0], 10)

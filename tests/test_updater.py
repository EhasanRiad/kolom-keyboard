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
    """v1.6.5: self-helper (exe copy), handshake-verified spawn.

    The v1.6.3 PowerShell helper never ran on Ehasan's PC (its first
    log line never appeared) yet the app hard-exited anyway.  Now the
    helper is a copy of the app exe and the app only exits after the
    helper's handshake marker appears.
    """

    def test_parse_helper_args(self):
        parsed = updater.parse_helper_args(
            ["--update-helper", "inst.exe", "app.exe", "u.log",
             "i.log", "marker"])
        self.assertEqual(parsed["installer"], "inst.exe")
        self.assertEqual(parsed["app_exe"], "app.exe")
        self.assertEqual(parsed["log_path"], "u.log")
        self.assertEqual(parsed["install_log"], "i.log")
        self.assertEqual(parsed["marker"], "marker")
        self.assertIsNone(updater.parse_helper_args(["--background"]))
        with self.assertRaises(updater.UpdateError):
            updater.parse_helper_args(["--update-helper", "only-one"])

    def test_installer_command_silent_and_bat(self):
        cmd = updater.installer_command(r"C:\Temp\KolomKeyboard-Setup.exe",
                                        r"C:\Logs\update-install.log")
        self.assertEqual(cmd[0], r"C:\Temp\KolomKeyboard-Setup.exe")
        for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"):
            self.assertIn(flag, cmd)
        # v1.6.7: /LOG path carries NO embedded quotes.  The quoted
        # form made Inno exit 1 instantly on Ehasan's PC (v1.6.5 ->
        # v1.6.6, three attempts) without installing anything.
        self.assertIn(r"/LOG=C:\Logs\update-install.log", cmd)
        for arg in cmd:
            self.assertNotIn('"', arg)
        self.assertNotIn("/CLOSEAPPLICATIONS", " ".join(cmd))
        # Retry form: silent, no /LOG at all.
        retry = updater.installer_command(
            r"C:\Temp\KolomKeyboard-Setup.exe")
        self.assertIn("/VERYSILENT", retry)
        self.assertFalse(any(a.startswith("/LOG") for a in retry))
        # Visible fallback: no silent flags whatsoever.
        visible = updater.installer_command(
            r"C:\Temp\KolomKeyboard-Setup.exe", silent=False)
        self.assertEqual(visible, [r"C:\Temp\KolomKeyboard-Setup.exe"])
        bat = updater.installer_command("fake.bat", "i.log")
        self.assertEqual(bat[:3], ["cmd.exe", "/c", "fake.bat"])
        self.assertIn("/LOG=i.log", bat)

    def test_wait_for_app_exit_polls_until_gone(self):
        calls = {"n": 0}

        def lister():
            calls["n"] += 1
            if calls["n"] < 3:
                return [(111, "KolomKeyboard.exe"),
                        (222, "KolomKeyboardHelper.exe"),
                        (os.getpid(), "KolomKeyboard.exe")]
            return [(222, "KolomKeyboardHelper.exe")]

        with tempfile.TemporaryDirectory() as base:
            log = os.path.join(base, "update.log")
            ok = updater.wait_for_app_exit(
                wait_seconds=60, lister=lister, sleep=lambda s: None,
                log_path=log)
            self.assertTrue(ok)
            with open(log, encoding="utf-8") as fh:
                self.assertIn("KolomKeyboard.exe exited", fh.read())

    def test_wait_for_app_exit_timeout_logs_warning(self):
        ticks = iter([0, 0, 100, 100])
        with tempfile.TemporaryDirectory() as base:
            log = os.path.join(base, "update.log")
            ok = updater.wait_for_app_exit(
                wait_seconds=60,
                lister=lambda: [(111, "KolomKeyboard.exe")],
                sleep=lambda s: None, clock=lambda: next(ticks),
                log_path=log)
            self.assertFalse(ok)
            with open(log, encoding="utf-8") as fh:
                self.assertIn("still running after 60s", fh.read())

    def test_run_helper_installs_relaunches_and_logs(self):
        with tempfile.TemporaryDirectory() as base:
            inst_dir = os.path.join(base, "kolom-update-abc")
            os.makedirs(inst_dir)
            installer = os.path.join(inst_dir, updater.ASSET_NAME)
            with open(installer, "wb") as fh:
                fh.write(b"x")
            app_exe = os.path.join(base, "KolomKeyboard.exe")
            with open(app_exe, "wb") as fh:
                fh.write(b"x")
            log = os.path.join(base, "update.log")
            marker = os.path.join(base, "started.marker")
            ran, relaunched = [], []

            class Result:
                returncode = 0

            code = updater.run_update_helper(
                installer, app_exe, log,
                os.path.join(base, "update-install.log"), marker=marker,
                lister=lambda: [], runner=lambda cmd: ran.append(cmd)
                or Result(),
                popen=lambda cmd, **kw: relaunched.append(cmd),
                sleep=lambda s: None, platform="win32",
                self_exe=os.path.join(base, "KolomKeyboardHelper.exe"))
            self.assertEqual(code, 0)
            self.assertTrue(os.path.isfile(marker))
            self.assertEqual(ran[0][0], installer)
            self.assertIn("/VERYSILENT", ran[0])
            # Relaunch + self-delete cmd both spawned.
            self.assertIn([app_exe, "--background"], relaunched)
            self.assertFalse(os.path.exists(installer))
            with open(log, encoding="utf-8") as fh:
                text = fh.read()
            for line in ("helper started", "KolomKeyboard.exe exited",
                         "installer exit code 0", "relaunching",
                         "helper finished"):
                self.assertIn(line, text)

    def _run_helper_with_exit_codes(self, exit_codes):
        """Run helper with a fake installer returning exit_codes in
        order; returns (code, installer_cmds, relaunched, log_text)."""
        with tempfile.TemporaryDirectory() as base:
            inst_dir = os.path.join(base, "kolom-update-xyz")
            os.makedirs(inst_dir)
            installer = os.path.join(inst_dir, updater.ASSET_NAME)
            with open(installer, "wb") as fh:
                fh.write(b"x")
            app_exe = os.path.join(base, "KolomKeyboard.exe")
            with open(app_exe, "wb") as fh:
                fh.write(b"x")
            log = os.path.join(base, "update.log")
            cmds, relaunched, events = [], [], []
            codes = iter(exit_codes)

            class Result:
                def __init__(self, returncode):
                    self.returncode = returncode

            def runner(cmd):
                cmds.append(cmd)
                events.append("installer")
                return Result(next(codes))

            def popen(cmd, **kw):
                relaunched.append(cmd)
                events.append("popen")

            code = updater.run_update_helper(
                installer, app_exe, log,
                os.path.join(base, "update-install.log"),
                lister=lambda: [], runner=runner, popen=popen,
                sleep=lambda s: None, platform="win32",
                self_exe=os.path.join(base, "KolomKeyboardHelper.exe"))
            with open(log, encoding="utf-8") as fh:
                text = fh.read()
            return code, cmds, relaunched, events, text, installer, app_exe

    def test_helper_retries_silent_without_log(self):
        # First silent attempt fails (exit 1, as on Ehasan's PC),
        # retry without /LOG succeeds: no visible installer needed.
        code, cmds, relaunched, events, text, installer, app_exe = \
            self._run_helper_with_exit_codes([1, 0])
        self.assertEqual(code, 0)
        self.assertEqual(len(cmds), 2)
        self.assertTrue(any(a.startswith("/LOG=") for a in cmds[0]))
        for arg in cmds[0]:
            self.assertNotIn('"', arg)
        self.assertIn("/VERYSILENT", cmds[1])
        self.assertFalse(any(a.startswith("/LOG") for a in cmds[1]))
        self.assertIn("retrying without /LOG", text)
        self.assertIn("installer exit code 1", text)
        self.assertIn("installer exit code 0", text)
        self.assertIn([app_exe, "--background"], relaunched)

    def test_helper_falls_back_to_visible_installer(self):
        # Both silent attempts fail -> installer launched visibly with
        # no silent flags, waited on, and only then the app relaunched.
        code, cmds, relaunched, events, text, installer, app_exe = \
            self._run_helper_with_exit_codes([1, 1, 0])
        self.assertEqual(code, 0)
        self.assertEqual(len(cmds), 3)
        self.assertEqual(cmds[2], [installer])
        self.assertIn("launching installer visibly", text)
        # Relaunch happens strictly after the visible installer ran.
        self.assertEqual(events[:3], ["installer"] * 3)
        self.assertIn([app_exe, "--background"], relaunched)

    def test_helper_all_attempts_fail_relaunches_old_app(self):
        code, cmds, relaunched, events, text, installer, app_exe = \
            self._run_helper_with_exit_codes([1, 2, 3])
        self.assertEqual(code, 1)
        self.assertEqual(len(cmds), 3)
        self.assertIn("installer exit code 3", text)
        self.assertIn([app_exe, "--background"], relaunched)
        self.assertIn("helper finished", text)

    def test_launch_installer_handshake_success(self):
        calls = []

        def fake_popen(cmd, **kwargs):
            calls.append((cmd, kwargs))
            marker = cmd[-1]
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("123")

        with tempfile.TemporaryDirectory() as base:
            fake_exe = os.path.join(base, "KolomKeyboard.exe")
            with open(fake_exe, "wb") as fh:
                fh.write(b"MZ fake")
            os.environ["_PYI_TEST_MARKER"] = "1"
            try:
                helper = updater.launch_installer(
                    os.path.join(base, updater.ASSET_NAME),
                    app_exe=fake_exe, base_dir=base, popen=fake_popen,
                    platform="win32", frozen=True, executable=fake_exe)
            finally:
                del os.environ["_PYI_TEST_MARKER"]
            # Helper is a COPY with the helper name, not the installed exe.
            self.assertEqual(os.path.basename(helper),
                             "KolomKeyboardHelper.exe")
            self.assertNotEqual(helper, fake_exe)
            self.assertTrue(os.path.isfile(helper))
            with open(os.path.join(base, "update.log"),
                      encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("helper spawned", text)
            self.assertIn("helper handshake ok", text)
        cmd, kwargs = calls[0]
        self.assertEqual(cmd[0], helper)
        self.assertIn("--update-helper", cmd)
        self.assertNotIn("powershell.exe", cmd)
        self.assertNotIn("_PYI_TEST_MARKER", kwargs["env"])
        self.assertTrue(kwargs["creationflags"] & 0x00000008)  # detached
        self.assertEqual(kwargs["cwd"], os.path.dirname(helper))

    def test_launch_installer_handshake_timeout_keeps_app(self):
        ticks = iter([0, 0, 10, 10, 10])
        with tempfile.TemporaryDirectory() as base:
            fake_exe = os.path.join(base, "KolomKeyboard.exe")
            with open(fake_exe, "wb") as fh:
                fh.write(b"MZ fake")
            with self.assertRaises(updater.UpdateError) as ctx:
                updater.launch_installer(
                    os.path.join(base, updater.ASSET_NAME),
                    app_exe=fake_exe, base_dir=base,
                    popen=lambda cmd, **kw: None,  # helper never starts
                    platform="win32", frozen=True, executable=fake_exe,
                    handshake_timeout=5, sleep=lambda s: None,
                    clock=lambda: next(ticks))
            self.assertIn("হেল্পার চালু হয়নি", str(ctx.exception))
            with open(os.path.join(base, "update.log"),
                      encoding="utf-8") as fh:
                self.assertIn("handshake FAILED", fh.read())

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


# ---------------------------------------------------------------------------
# v1.6.3: certifi SSL, retry, atom fallback, classified errors
# ---------------------------------------------------------------------------
import io
import json
import socket
import ssl
import urllib.error
from unittest import mock

import netutil


class _FakeResp:
    def __init__(self, body, headers=None):
        self._body = body if isinstance(body, bytes) else body.encode()
        self.headers = headers or {}

    def read(self, n=-1):
        if n is None or n < 0:
            chunk, self._body = self._body, b""
            return chunk
        chunk, self._body = self._body[:n], self._body[n:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><title>কলম Keyboard v1.6.3</title>
    <link rel="alternate" type="text/html"
      href="https://github.com/EhasanRiad/kolom-keyboard/releases/tag/v1.6.3"/>
  </entry>
  <entry><title>old</title>
    <link href="https://github.com/EhasanRiad/kolom-keyboard/releases/tag/v1.6.2"/>
  </entry>
</feed>"""


def _api_body(version="1.6.3"):
    return json.dumps({
        "tag_name": f"v{version}", "body": "notes",
        "html_url": "https://github.com/x/y/releases/tag/v" + version,
        "assets": [{"name": updater.ASSET_NAME, "size": 123,
                    "browser_download_url":
                        "https://github.com/x/y/releases/download/"
                        f"v{version}/KolomKeyboard-Setup.exe",
                    "digest": "sha256:AB12"}]})


def _http_error(code, headers=None):
    return urllib.error.HTTPError(
        "https://api.github.com/x", code, "err", headers or {}, None)


class FetchLatestTests(unittest.TestCase):
    def test_api_success(self):
        with tempfile.TemporaryDirectory() as base:
            info = updater.fetch_latest(
                "EhasanRiad/kolom-keyboard", base_dir=base,
                opener=lambda req, timeout: _FakeResp(_api_body()),
                sleep=lambda s: None)
        self.assertEqual(info["version"], "1.6.3")
        self.assertEqual(info["source"], "api")
        self.assertEqual(info["sha256"], "ab12")

    def test_retry_then_success(self):
        calls = []

        def opener(req, timeout):
            calls.append(req.full_url)
            if len(calls) < 3:
                raise urllib.error.URLError(socket.timeout("timed out"))
            return _FakeResp(_api_body())

        with tempfile.TemporaryDirectory() as base:
            info = updater.fetch_latest(
                "EhasanRiad/kolom-keyboard", base_dir=base,
                opener=opener, sleep=lambda s: None)
            with open(os.path.join(base, "update.log"),
                      encoding="utf-8") as fh:
                log = fh.read()
        self.assertEqual(info["version"], "1.6.3")
        self.assertEqual(len(calls), 3)
        self.assertIn("attempt 1/3 failed", log)
        self.assertIn("timed out", log)

    def test_rate_limit_falls_back_to_atom(self):
        def opener(req, timeout):
            if "api.github.com" in req.full_url:
                raise _http_error(403, {"X-RateLimit-Remaining": "0"})
            return _FakeResp(_ATOM)

        with tempfile.TemporaryDirectory() as base:
            info = updater.fetch_latest(
                "EhasanRiad/kolom-keyboard", base_dir=base,
                opener=opener, sleep=lambda s: None)
        self.assertEqual(info["version"], "1.6.3")
        self.assertEqual(info["source"], "atom")
        self.assertEqual(info["sha256"], "")
        self.assertTrue(info["url"].endswith(
            "/releases/download/v1.6.3/KolomKeyboard-Setup.exe"))

    def test_ssl_failure_falls_back_to_atom(self):
        def opener(req, timeout):
            if "api.github.com" in req.full_url:
                raise urllib.error.URLError(
                    ssl.SSLCertVerificationError(
                        "CERTIFICATE_VERIFY_FAILED"))
            return _FakeResp(_ATOM)

        with tempfile.TemporaryDirectory() as base:
            info = updater.fetch_latest(
                "EhasanRiad/kolom-keyboard", base_dir=base,
                opener=opener, sleep=lambda s: None)
        self.assertEqual(info["source"], "atom")

    def test_all_fail_message_classified_and_logged(self):
        def opener(req, timeout):
            raise urllib.error.URLError(
                socket.gaierror("getaddrinfo failed"))

        with tempfile.TemporaryDirectory() as base:
            with self.assertRaises(updater.UpdateError) as ctx:
                updater.fetch_latest(
                    "EhasanRiad/kolom-keyboard", base_dir=base,
                    opener=opener, sleep=lambda s: None)
            msg = str(ctx.exception)
            with open(os.path.join(base, "update.log"),
                      encoding="utf-8") as fh:
                log = fh.read()
        self.assertIn("DNS", msg)
        self.assertIn("update.log", msg)
        self.assertNotEqual(msg.strip(), "ইন্টারনেটে আপডেট চেক করা যায়নি।")
        self.assertIn("getaddrinfo failed", log)

    def test_parse_atom(self):
        info = updater.parse_releases_atom(
            _ATOM, "EhasanRiad/kolom-keyboard")
        self.assertEqual(info["tag"], "v1.6.3")
        self.assertEqual(info["size"], 0)


class ClassifyErrorTests(unittest.TestCase):
    def test_rate_limit(self):
        msg = netutil.classify_error(
            _http_error(403, {"X-RateLimit-Remaining": "0"}))
        self.assertIn("rate limit", msg)
        self.assertIn("403", msg)

    def test_http_404_and_500(self):
        self.assertIn("404", netutil.classify_error(_http_error(404)))
        self.assertIn("500", netutil.classify_error(_http_error(500)))

    def test_ssl_timeout_dns(self):
        self.assertIn("SSL", netutil.classify_error(urllib.error.URLError(
            ssl.SSLCertVerificationError("CERTIFICATE_VERIFY_FAILED"))))
        self.assertIn("timeout", netutil.classify_error(
            urllib.error.URLError(socket.timeout("timed out"))))
        self.assertIn("DNS", netutil.classify_error(
            urllib.error.URLError(socket.gaierror("getaddrinfo failed"))))


class CertifiContextTests(unittest.TestCase):
    def test_context_uses_certifi_cafile(self):
        fake_certifi = mock.Mock()
        fake_certifi.where.return_value = "/fake/cacert.pem"
        sentinel = object()
        with mock.patch.dict("sys.modules", {"certifi": fake_certifi}), \
                mock.patch.object(netutil.ssl, "create_default_context",
                                  return_value=sentinel) as create:
            netutil._context = None
            try:
                self.assertIs(netutil.ssl_context(), sentinel)
                create.assert_called_once_with(cafile="/fake/cacert.pem")
            finally:
                netutil._context = None

    def test_open_url_passes_context(self):
        sentinel = object()
        with mock.patch.object(netutil, "ssl_context",
                               return_value=sentinel), \
                mock.patch.object(netutil.urllib.request, "urlopen",
                                  return_value="resp") as urlopen:
            self.assertEqual(netutil.open_url("https://x", timeout=5),
                             "resp")
            urlopen.assert_called_once_with(
                "https://x", timeout=5, context=sentinel)


class DownloadErrorTests(unittest.TestCase):
    def test_download_failure_classified(self):
        def opener(req, timeout):
            raise urllib.error.URLError(socket.timeout("timed out"))

        with tempfile.TemporaryDirectory() as base:
            with self.assertRaises(updater.UpdateError) as ctx:
                updater.download(
                    {"url": "https://github.com/x/y/KolomKeyboard-Setup.exe",
                     "size": 0, "sha256": ""},
                    opener=opener, base_dir=base)
        self.assertIn("timeout", str(ctx.exception))
        self.assertIn("update.log", str(ctx.exception))


class SelfTestTests(unittest.TestCase):
    def test_self_test_report_and_exit_code(self):
        import selftest
        fake = mock.Mock()
        fake.__version__ = "9.9"
        fake.where.return_value = __file__  # existing non-empty file
        with tempfile.TemporaryDirectory() as base:
            out = os.path.join(base, "kolom-selftest.txt")
            code, report = selftest.run_self_test(
                out_path=out, import_module=lambda name: fake)
            with open(out, encoding="utf-8") as fh:
                written = fh.read()
        self.assertEqual(code, 0, report)
        self.assertIn("SELF-TEST PASSED", report)
        self.assertEqual(written, report)

    def test_self_test_failure_exit_1(self):
        import selftest

        def boom(name):
            raise ImportError(f"no {name}")

        with tempfile.TemporaryDirectory() as base:
            code, report = selftest.run_self_test(
                out_path=os.path.join(base, "x.txt"),
                import_module=boom)
        self.assertEqual(code, 1)
        self.assertIn("FAIL import numpy", report)

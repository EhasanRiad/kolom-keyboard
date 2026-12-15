"""Kolom Keyboard self-updater (platform-neutral, testable).

Checks the latest GitHub Release of GITHUB_REPO and downloads
KolomKeyboard-Setup.exe.  Installation is deliberately delegated to a
detached self-helper (a copy of this exe in %TEMP%): it waits until every
KolomKeyboard.exe process has exited, only then runs the silent
installer, and finally relaunches the installed app itself.  Launching
Inno Setup while the PyInstaller onefile app (parent + child) was still
alive could leave the old exe locked; with /SUPPRESSMSGBOXES that
failure was silent and the old version remained installed.

Settings and learned words in %APPDATA% are untouched by an upgrade.
"""

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

import netutil

ASSET_NAME = "KolomKeyboard-Setup.exe"
ALLOWED_DOWNLOAD_HOST = "https://github.com/"
MIN_INSTALLER_BYTES = 1_000_000
APP_EXE_NAME = "KolomKeyboard.exe"
HELPER_WAIT_SECONDS = 60


class UpdateError(Exception):
    """Readable (Bengali) message for the UI."""


def app_data_dir():
    """Per-user Kolom Keyboard data folder (APPDATA/KolomKeyboard)."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "KolomKeyboard")


def update_log_path(base_dir=None):
    return os.path.join(base_dir or app_data_dir(), "update.log")


def installer_log_path(base_dir=None):
    return os.path.join(base_dir or app_data_dir(), "update-install.log")


def log_update(message, base_dir=None):
    """Append a timestamped line to update.log; never raise.

    Update failures used to be invisible.  This log (plus Inno's own
    update-install.log) is the first place to look if an update does
    not land.
    """
    try:
        folder = base_dir or app_data_dir()
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(update_log_path(folder), "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except Exception:
        pass


def log_update_error(label, exc, base_dir=None):
    """Log full traceback of an update failure; return log path."""
    try:
        folder = base_dir or app_data_dir()
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(update_log_path(folder), "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {label}: {netutil.short_exception(exc)}\n")
            fh.write("".join(traceback.format_exception(
                type(exc), exc, exc.__traceback__)))
        return update_log_path(folder)
    except Exception:
        return ""


def installed_app_exe():
    """Path of the installed KolomKeyboard.exe to relaunch after update."""
    if getattr(sys, "frozen", False):
        return sys.executable
    local = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(local, "Programs", "KolomKeyboard", APP_EXE_NAME)


def parse_version(text):
    nums = [int(n) for n in re.findall(r"\d+", str(text).split("-")[0])]
    return tuple((nums + [0, 0, 0])[:3])


def is_newer(remote, local):
    return parse_version(remote) > parse_version(local)


def repo_configured(repo):
    return bool(repo) and "/" in repo and "YOUR_" not in repo.upper()


def pick_release(data):
    """Reduce a GitHub 'latest release' JSON to what the app needs."""
    tag = str(data.get("tag_name", "")).strip()
    if not tag:
        raise UpdateError("রিলিজের তথ্য পাওয়া যায়নি।")
    asset = next((a for a in data.get("assets", [])
                  if a.get("name") == ASSET_NAME), None)
    if asset is None:
        raise UpdateError(f"রিলিজে {ASSET_NAME} পাওয়া যায়নি।")
    digest = str(asset.get("digest") or "")
    sha = digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else ""
    return {
        "version": tag.lstrip("vV"),
        "tag": tag,
        "url": asset.get("browser_download_url", ""),
        "size": int(asset.get("size") or 0),
        "sha256": sha,
        "notes": str(data.get("body") or "").strip(),
        "page": data.get("html_url", ""),
    }


def parse_releases_atom(xml_text, repo):
    """Latest tag from https://github.com/{repo}/releases.atom.

    Fallback when api.github.com is unreachable / rate-limited: the
    atom feed needs no API quota.  Asset URL follows GitHub's stable
    release-download pattern; sha256 is unknown on this path, so the
    download is verified by minimum size only.
    """
    root = ET.fromstring(xml_text)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("a:entry", ns):
        for link in entry.findall("a:link", ns):
            href = link.get("href") or ""
            match = re.search(r"/releases/tag/([^/?#]+)", href)
            if match:
                tag = match.group(1)
                title = entry.findtext("a:title", default="", namespaces=ns)
                return {
                    "version": tag.lstrip("vV"),
                    "tag": tag,
                    "url": (f"https://github.com/{repo}/releases/download/"
                            f"{tag}/{ASSET_NAME}"),
                    "size": 0,
                    "sha256": "",
                    "notes": (title or "").strip(),
                    "page": href,
                    "source": "atom",
                }
    raise UpdateError("রিলিজ ফিডে কোনো সংস্করণ পাওয়া যায়নি।")


def _fetch_once(url, headers, timeout, opener):
    req = urllib.request.Request(url, headers=headers)
    open_fn = opener or netutil.open_url
    with open_fn(req, timeout=timeout) as resp:
        return resp.read()


def fetch_latest(repo, timeout=10, opener=None, sleep=None, retries=3,
                 base_dir=None):
    """Latest release info: GitHub API (retried), then atom fallback.

    Every failure is logged with its traceback to update.log and the
    raised UpdateError carries the classified Bengali reason (rate
    limit / SSL / timeout / DNS / HTTP code) -- never a bare generic
    sentence again.
    """
    if not repo_configured(repo):
        raise UpdateError("আপডেটের রিপোজিটরি সেট করা নেই "
                          "(version.py-তে GITHUB_REPO দিন)।")
    sleep = sleep or time.sleep
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    api_headers = {"User-Agent": "KolomKeyboard-Updater",
                   "Accept": "application/vnd.github+json"}
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            raw = _fetch_once(api_url, api_headers, timeout, opener)
            info = pick_release(json.loads(raw.decode("utf-8")))
            info["source"] = "api"
            log_update(f"fetch_latest ok via API: v{info['version']} "
                       f"(attempt {attempt})", base_dir=base_dir)
            return info
        except UpdateError:
            raise
        except Exception as exc:
            last_exc = exc
            log_update_error(
                f"fetch_latest API attempt {attempt}/{retries} failed",
                exc, base_dir=base_dir)
            # Rate-limit / not-found will not heal in 1s; go to fallback.
            if isinstance(exc, urllib.error.HTTPError) \
                    and exc.code in (403, 404):
                break
            if attempt < retries:
                sleep(0.5 * (2 ** (attempt - 1)))
    # Fallback: releases.atom (no API quota needed).
    atom_url = f"https://github.com/{repo}/releases.atom"
    atom_exc = None
    for attempt in range(1, 3):
        try:
            raw = _fetch_once(atom_url,
                              {"User-Agent": "KolomKeyboard-Updater"},
                              timeout, opener)
            info = parse_releases_atom(raw.decode("utf-8", "replace"), repo)
            log_update(f"fetch_latest ok via atom fallback: "
                       f"v{info['version']}", base_dir=base_dir)
            return info
        except Exception as exc:
            atom_exc = exc
            log_update_error(
                f"fetch_latest atom attempt {attempt}/2 failed",
                exc, base_dir=base_dir)
            if attempt < 2:
                sleep(0.5)
    log_path = update_log_path(base_dir)
    raise UpdateError(
        "আপডেট চেক করা যায়নি।\n\n"
        f"GitHub API: {netutil.classify_error(last_exc)}\n"
        f"বিকল্প ফিড: {netutil.classify_error(atom_exc)}\n\n"
        f"বিস্তারিত লগ: {log_path}\n"
        "সমস্যা থাকলে এই update.log ফাইলটি ডেভেলপারকে পাঠান।")


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(info, progress=None, timeout=60, opener=None, base_dir=None):
    """Download the installer to %TEMP%; returns its path."""
    url = info["url"]
    if not url.startswith(ALLOWED_DOWNLOAD_HOST):
        raise UpdateError("ডাউনলোড লিংক নিরাপদ নয়, আপডেট বাতিল।")
    folder = tempfile.mkdtemp(prefix="kolom-update-")
    dest = os.path.join(folder, ASSET_NAME)
    req = urllib.request.Request(
        url, headers={"User-Agent": "KolomKeyboard-Updater"})
    open_fn = opener or netutil.open_url
    try:
        with open_fn(req, timeout=timeout) as resp, \
                open(dest, "wb") as out:
            total = int(resp.headers.get("Content-Length")
                        or info.get("size") or 0)
            done = 0
            while True:
                block = resp.read(1 << 16)
                if not block:
                    break
                out.write(block)
                done += len(block)
                if progress and total:
                    progress(min(100, int(done * 100 / total)))
    except Exception as exc:
        log_path = log_update_error("installer download failed", exc,
                                    base_dir=base_dir)
        raise UpdateError(
            "আপডেট ডাউনলোড করা যায়নি।\n\n"
            f"{netutil.classify_error(exc)}\n\n"
            f"বিস্তারিত লগ: {log_path}") from exc
    if os.path.getsize(dest) < MIN_INSTALLER_BYTES:
        log_update(f"download too small: {os.path.getsize(dest)} bytes "
                   f"from {url}", base_dir=base_dir)
        raise UpdateError(
            "ডাউনলোড করা ফাইলটি ঠিক নেই "
            f"({os.path.getsize(dest)} byte)। আবার চেষ্টা করুন।")
    if info.get("sha256") and sha256_of(dest) != info["sha256"]:
        os.remove(dest)
        raise UpdateError("ফাইল যাচাই মেলেনি (checksum), আপডেট বাতিল।")
    log_update(f"download done: {dest} ({os.path.getsize(dest)} bytes, "
               "checksum verified)" if info.get("sha256") else
               f"download done: {dest} ({os.path.getsize(dest)} bytes, "
               "size check only)", base_dir=base_dir)
    return dest


HELPER_EXE_NAME = "KolomKeyboardHelper.exe"
HELPER_ARG = "--update-helper"
HANDSHAKE_TIMEOUT_SECONDS = 5.0


def _log_to(log_path, message):
    """Append a timestamped line to an explicit log path; never raise."""
    try:
        folder = os.path.dirname(os.path.abspath(log_path))
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except Exception:
        pass


def list_processes():
    """[(pid, exe_name), ...] for running processes; never raises.

    Windows: Toolhelp32 snapshot via ctypes (no psutil dependency).
    Fallback: tasklist CSV.  POSIX: /proc (dev/tests only).
    """
    if sys.platform == "win32":
        try:
            return _list_processes_toolhelp()
        except Exception:
            pass
        try:
            out = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=10).stdout
            procs = []
            for line in out.splitlines():
                parts = [p.strip().strip('"') for p in line.split('","')]
                if len(parts) >= 2 and parts[1].isdigit():
                    procs.append((int(parts[1]), parts[0]))
            return procs
        except Exception:
            return []
    procs = []
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/comm", encoding="utf-8") as fh:
                    procs.append((int(name), fh.read().strip()))
            except Exception:
                continue
    except Exception:
        pass
    return procs


def _list_processes_toolhelp():
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD,
                                                  wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        raise OSError("CreateToolhelp32Snapshot failed")
    procs = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            procs.append((int(entry.th32ProcessID), entry.szExeFile))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return procs


def app_processes_running(lister=None, exclude_pid=None):
    """PIDs of KolomKeyboard.exe processes (never the helper itself)."""
    exclude_pid = os.getpid() if exclude_pid is None else exclude_pid
    running = []
    for pid, name in (lister or list_processes)():
        base = os.path.basename(str(name)).lower()
        if base == APP_EXE_NAME.lower() and pid != exclude_pid:
            running.append(pid)
    return running


def wait_for_app_exit(wait_seconds=HELPER_WAIT_SECONDS, lister=None,
                      sleep=None, clock=None, log_path=None):
    """Poll until KolomKeyboard.exe is gone; True if it exited in time."""
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    deadline = clock() + wait_seconds
    while True:
        if not app_processes_running(lister=lister):
            if log_path:
                _log_to(log_path,
                        "KolomKeyboard.exe exited; starting installer")
            return True
        if clock() >= deadline:
            if log_path:
                _log_to(log_path,
                        f"warning: KolomKeyboard.exe still running after "
                        f"{int(wait_seconds)}s; trying installer anyway")
            return False
        sleep(0.5)


def installer_command(installer_path, install_log=None, silent=True):
    """Installer command; .bat/.cmd accepted (CI fake installer).

    silent=True: Inno silent install, with /LOG=<path> when install_log
    is given.  The path must NOT carry embedded quotes: subprocess
    passes list items as single arguments already, and Inno then sees
    literal '"' characters in the log filename, cannot create it and
    exits 1 instantly without installing (the v1.6.5 -> v1.6.6
    failure on Ehasan's PC, three identical attempts in update.log).
    silent=False: plain visible installer, no flags at all, so the
    user can complete the install by hand.
    """
    if silent:
        args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
        if install_log:
            args.append(f"/LOG={install_log}")
    else:
        args = []
    if os.path.splitext(installer_path)[1].lower() in (".bat", ".cmd"):
        return ["cmd.exe", "/c", installer_path] + args
    return [installer_path] + args


def parse_helper_args(argv):
    """--update-helper <installer> <app_exe> <log> <install_log> [marker]"""
    args = list(argv)
    if HELPER_ARG not in args:
        return None
    rest = args[args.index(HELPER_ARG) + 1:]
    if len(rest) < 4:
        raise UpdateError(
            "update helper: expected installer, app exe, log, install log")
    return {
        "installer": rest[0],
        "app_exe": rest[1],
        "log_path": rest[2],
        "install_log": rest[3],
        "marker": rest[4] if len(rest) > 4 else "",
    }


def run_update_helper(installer, app_exe, log_path, install_log,
                      marker="", lister=None, runner=None, popen=None,
                      sleep=None, clock=None,
                      wait_seconds=HELPER_WAIT_SECONDS, self_exe=None,
                      platform=None):
    """Helper mode: wait for app exit, silent-install, relaunch.

    Runs from a COPY of the app exe in %TEMP% (KolomKeyboardHelper.exe)
    so the installed exe is never locked by the helper itself.  The
    marker file + first log line are written immediately: the parent
    app waits for that handshake before hard-exiting, so a helper that
    never starts (the v1.6.3 PowerShell failure) can no longer strand
    the user on the old version with the app closed.
    """
    platform = platform or sys.platform
    _log_to(log_path, "helper started; waiting for KolomKeyboard.exe "
                      "to exit")
    if marker:
        try:
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write(str(os.getpid()))
        except Exception:
            pass
    wait_for_app_exit(wait_seconds=wait_seconds, lister=lister,
                      sleep=sleep, clock=clock, log_path=log_path)
    if install_log:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(install_log)),
                        exist_ok=True)
        except Exception:
            pass
    # Resilience ladder, each attempt logged: silent with /LOG, then
    # silent without /LOG (in case the log path is the problem), then
    # the installer VISIBLY with no silent flags so the user can finish
    # by hand.  Every attempt is waited on (subprocess.run), so the old
    # app is only relaunched after the visible installer has closed --
    # never while it is still open.
    attempts = [
        ("silent", installer_command(installer, install_log)),
        ("silent without /LOG", installer_command(installer)),
        ("visible", installer_command(installer, silent=False)),
    ]
    exit_code = -1
    for index, (label, cmd) in enumerate(attempts):
        if index == 1:
            _log_to(log_path, "silent installer failed; "
                              "retrying without /LOG")
        elif index == 2:
            _log_to(log_path, "silent installer retry failed; "
                              "launching installer visibly so the "
                              "user can complete it manually")
        try:
            _log_to(log_path, f"running installer ({label}): {cmd[0]}")
            result = (runner or subprocess.run)(cmd)
            exit_code = int(getattr(result, "returncode", 0))
        except Exception as exc:
            exit_code = -1
            _log_to(log_path, f"installer ({label}) failed to "
                              f"start: {exc}")
        _log_to(log_path, f"installer exit code {exit_code}")
        if exit_code == 0:
            break
    (sleep or time.sleep)(1)
    if app_processes_running(lister=lister):
        _log_to(log_path, "app already relaunched (installer [Run])")
    elif app_exe and os.path.isfile(app_exe):
        _log_to(log_path, f"relaunching {app_exe} --background")
        try:
            flags = 0x00000008 | 0x00000200 | 0x08000000 \
                if platform == "win32" else 0
            (popen or subprocess.Popen)(
                [app_exe, "--background"], creationflags=flags,
                close_fds=True,
                cwd=os.path.dirname(os.path.abspath(app_exe)))
        except Exception as exc:
            _log_to(log_path, f"relaunch failed: {exc}")
    else:
        _log_to(log_path, f"installed app not found at {app_exe}")
    # Clean the downloaded installer (+ its kolom-update-* folder).
    try:
        os.remove(installer)
    except Exception:
        pass
    folder = os.path.dirname(os.path.abspath(installer))
    if os.path.basename(folder).startswith("kolom-update-"):
        try:
            os.rmdir(folder)
        except Exception:
            pass
    _log_to(log_path, "helper finished")
    _schedule_self_delete(self_exe, platform=platform, popen=popen)
    return 0 if exit_code == 0 else 1


def _schedule_self_delete(self_exe=None, platform=None, popen=None):
    """Best-effort delete of the helper exe copy after we exit."""
    platform = platform or sys.platform
    self_exe = self_exe or (sys.executable if getattr(sys, "frozen", False)
                            else "")
    if platform != "win32" or not self_exe:
        return
    if os.path.basename(self_exe).lower() != HELPER_EXE_NAME.lower():
        return
    try:
        (popen or subprocess.Popen)(
            ["cmd.exe", "/c",
             f'ping 127.0.0.1 -n 3 >nul & del /f /q "{self_exe}"'],
            creationflags=0x00000008 | 0x08000000, close_fds=True)
    except Exception:
        pass


def _helper_command(installer, app_exe, log_path, install_log, marker,
                    frozen=None, executable=None):
    """(command, helper_path, cwd) for spawning the self-helper.

    Frozen: copy our own exe to a unique temp folder as
    KolomKeyboardHelper.exe (copying does not lock the installed exe;
    running the copy does not lock it either).  Dev: python main.py.
    """
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    executable = executable or sys.executable
    folder = tempfile.mkdtemp(prefix="kolom-update-helper-")
    args = [HELPER_ARG, installer, app_exe, log_path, install_log, marker]
    if frozen:
        helper = os.path.join(folder, HELPER_EXE_NAME)
        import shutil
        shutil.copyfile(executable, helper)
        return [helper] + args, helper, folder
    main_py = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "main.py")
    return [executable, main_py] + args, main_py, folder


def launch_installer(path, app_exe=None, base_dir=None, popen=None,
                     platform=None, frozen=None, executable=None,
                     handshake_timeout=HANDSHAKE_TIMEOUT_SECONDS,
                     sleep=None, clock=None):
    """Spawn the self-helper and VERIFY it started; return helper path.

    Raises UpdateError (Bengali) if the helper does not signal its
    handshake marker within the timeout -- the caller must then NOT
    exit, so the user keeps the working old version.  Only after this
    returns may the caller hard-exit.
    """
    app_exe = app_exe or installed_app_exe()
    base = base_dir or app_data_dir()
    os.makedirs(base, exist_ok=True)
    log_path = update_log_path(base)
    install_log = installer_log_path(base)
    marker = os.path.join(
        tempfile.gettempdir(),
        f"kolom-helper-started-{os.getpid()}-{int(time.time())}.marker")
    try:
        os.remove(marker)
    except Exception:
        pass
    cmd, helper, cwd = _helper_command(
        path, app_exe, log_path, install_log, marker,
        frozen=frozen, executable=executable)
    # A PyInstaller onefile child must not inherit our bootstrap
    # variables, or it would think it is a sub-process of this app.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("_PYI") and k != "_MEIPASS2"}
    flags = 0
    if (platform or sys.platform) == "win32":
        # DETACHED_PROCESS | NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        flags = 0x00000008 | 0x00000200 | 0x08000000
    (popen or subprocess.Popen)(
        cmd, env=env, creationflags=flags, close_fds=True, cwd=cwd)
    log_update(f"helper spawned: {helper} (installer={path}, "
               f"app={app_exe})", base_dir=base)
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    deadline = clock() + handshake_timeout
    while clock() < deadline:
        if os.path.isfile(marker):
            log_update("helper handshake ok; app may exit", base_dir=base)
            try:
                os.remove(marker)
            except Exception:
                pass
            return helper
        sleep(0.1)
    log_update(f"helper handshake FAILED after {handshake_timeout}s; "
               "app stays running", base_dir=base)
    raise UpdateError(
        "আপডেট হেল্পার চালু হয়নি, তাই অ্যাপ বন্ধ করা হয়নি — "
        "আপনার বর্তমান সংস্করণই চলছে। GitHub Release থেকে "
        "KolomKeyboard-Setup.exe হাতে ইনস্টল করুন। "
        f"(বিস্তারিত: {log_path})")


def hard_exit(cleanup=None, exit_func=None):
    """Best-effort cleanup, then os._exit(0) no matter what.

    A normal Tk quit can leave the PyInstaller onefile parent/child (or
    hook/tray threads) alive long enough to keep KolomKeyboard.exe
    locked.  For self-update the process must be fully gone before the
    helper starts Inno Setup, so cleanup errors are swallowed and the
    hard exit always happens.
    """
    try:
        if cleanup is not None:
            cleanup()
    except Exception:
        pass
    (exit_func or os._exit)(0)

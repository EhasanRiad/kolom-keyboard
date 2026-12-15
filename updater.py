"""Kolom Keyboard self-updater (platform-neutral, testable).

Checks the latest GitHub Release of GITHUB_REPO and downloads
KolomKeyboard-Setup.exe.  Installation is deliberately delegated to a
detached PowerShell helper: the helper waits until every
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
import urllib.request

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


def fetch_latest(repo, timeout=10):
    if not repo_configured(repo):
        raise UpdateError("আপডেটের রিপোজিটরি সেট করা নেই "
                          "(version.py-তে GITHUB_REPO দিন)।")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={"User-Agent": "KolomKeyboard-Updater",
                 "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return pick_release(json.loads(resp.read().decode("utf-8")))
    except UpdateError:
        raise
    except Exception:
        raise UpdateError("ইন্টারনেটে আপডেট চেক করা যায়নি।")


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(info, progress=None, timeout=30):
    """Download the installer to %TEMP%; returns its path."""
    url = info["url"]
    if not url.startswith(ALLOWED_DOWNLOAD_HOST):
        raise UpdateError("ডাউনলোড লিংক নিরাপদ নয়, আপডেট বাতিল।")
    folder = tempfile.mkdtemp(prefix="kolom-update-")
    dest = os.path.join(folder, ASSET_NAME)
    req = urllib.request.Request(
        url, headers={"User-Agent": "KolomKeyboard-Updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, \
                open(dest, "wb") as out:
            total = int(resp.headers.get("Content-Length") or info["size"] or 0)
            done = 0
            while True:
                block = resp.read(1 << 16)
                if not block:
                    break
                out.write(block)
                done += len(block)
                if progress and total:
                    progress(min(100, int(done * 100 / total)))
    except Exception:
        raise UpdateError("আপডেট ডাউনলোড করা যায়নি।")
    if os.path.getsize(dest) < MIN_INSTALLER_BYTES:
        raise UpdateError("ডাউনলোড করা ফাইলটি ঠিক নেই।")
    if info.get("sha256") and sha256_of(dest) != info["sha256"]:
        os.remove(dest)
        raise UpdateError("ফাইল যাচাই মেলেনি (checksum), আপডেট বাতিল।")
    log_update(f"download done: {dest} ({os.path.getsize(dest)} bytes, "
               "checksum verified)" if info.get("sha256") else
               f"download done: {dest} ({os.path.getsize(dest)} bytes)")
    return dest


def _ps_quote(value):
    """Quote a string as a PowerShell single-quoted literal."""
    return "'" + str(value).replace("'", "''") + "'"


def build_helper_script(installer_path, app_exe_path, base_dir=None,
                        wait_seconds=HELPER_WAIT_SECONDS):
    """PowerShell helper that installs the update after the app exits.

    The script waits for every KolomKeyboard.exe process to disappear
    (the PyInstaller onefile parent and child both hold the exe), runs
    the installer silently with an Inno log, relaunches the installed
    app itself, and cleans up the downloaded installer and itself.
    It intentionally does not ask Inno to close applications: waiting
    for a clean exit is what makes replacing the exe reliable.
    """
    base = base_dir or app_data_dir()
    lines = [
        "$ErrorActionPreference = 'Continue'",
        f"$installer = {_ps_quote(installer_path)}",
        f"$appExe = {_ps_quote(app_exe_path)}",
        f"$log = {_ps_quote(update_log_path(base))}",
        f"$installLog = {_ps_quote(installer_log_path(base))}",
        "function Log($message) {",
        "    try {",
        "        $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'",
        '        Add-Content -LiteralPath $log -Encoding UTF8 '
        '-Value "$stamp $message"',
        "    } catch { }",
        "}",
        "Log 'helper started; waiting for KolomKeyboard.exe to exit'",
        f"$deadline = (Get-Date).AddSeconds({int(wait_seconds)})",
        "while ((Get-Date) -lt $deadline) {",
        "    $procs = @(Get-Process -Name 'KolomKeyboard' "
        "-ErrorAction SilentlyContinue)",
        "    if ($procs.Count -eq 0) { break }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "$procs = @(Get-Process -Name 'KolomKeyboard' "
        "-ErrorAction SilentlyContinue)",
        "if ($procs.Count -gt 0) {",
        f"    Log 'warning: KolomKeyboard.exe still running after "
        f"{int(wait_seconds)}s; trying installer anyway'",
        "} else {",
        "    Log 'KolomKeyboard.exe exited; starting installer'",
        "}",
        "$exitCode = -1",
        "try {",
        "    $logArg = '/LOG=\"' + $installLog + '\"'",
        "    $installerArgs = @('/VERYSILENT', '/SUPPRESSMSGBOXES', "
        "'/NORESTART', $logArg)",
        "    $proc = Start-Process -FilePath $installer "
        "-ArgumentList $installerArgs -Wait -PassThru",
        "    $exitCode = $proc.ExitCode",
        "} catch {",
        "    Log ('installer failed to start: ' + $_.Exception.Message)",
        "}",
        'Log "installer exit code $exitCode"',
        "Start-Sleep -Seconds 1",
        "$running = @(Get-Process -Name 'KolomKeyboard' "
        "-ErrorAction SilentlyContinue)",
        "if ($running.Count -gt 0) {",
        "    Log 'app already relaunched (installer [Run] section)'",
        "} elseif (Test-Path -LiteralPath $appExe) {",
        '    Log "relaunching $appExe --background"',
        "    try {",
        "        Start-Process -FilePath $appExe "
        "-ArgumentList '--background'",
        "    } catch {",
        "        Log ('relaunch failed: ' + $_.Exception.Message)",
        "    }",
        "} else {",
        '    Log "installed app not found at $appExe"',
        "}",
        "try { Remove-Item -LiteralPath $installer -Force "
        "-ErrorAction SilentlyContinue } catch { }",
        "try {",
        "    $folder = Split-Path -Parent $installer",
        "    if ($folder -and (Split-Path -Leaf $folder) "
        "-like 'kolom-update-*') {",
        "        Remove-Item -LiteralPath $folder -Recurse -Force "
        "-ErrorAction SilentlyContinue",
        "    }",
        "} catch { }",
        "Log 'helper finished'",
        "try { Remove-Item -LiteralPath $PSCommandPath -Force "
        "-ErrorAction SilentlyContinue } catch { }",
        "",
    ]
    return "\r\n".join(lines)


def write_helper_script(installer_path, app_exe_path, base_dir=None,
                        wait_seconds=HELPER_WAIT_SECONDS):
    """Write the update helper into the app-data folder; return its path."""
    base = base_dir or app_data_dir()
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, "update-helper.ps1")
    script = build_helper_script(installer_path, app_exe_path,
                                 base_dir=base, wait_seconds=wait_seconds)
    # utf-8-sig: Windows PowerShell 5.1 needs the BOM to read non-ASCII
    # paths (e.g. a Bengali Windows username) correctly.
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(script)
    return path


def launch_installer(path, app_exe=None, base_dir=None, popen=None,
                     platform=None):
    """Spawn the detached update helper; return the helper script path.

    The installer itself is NOT started here.  The caller must hard-exit
    immediately afterwards so the helper can see KolomKeyboard.exe gone
    and replace it safely.
    """
    app_exe = app_exe or installed_app_exe()
    helper = write_helper_script(path, app_exe, base_dir=base_dir)
    # A PyInstaller onefile child must not inherit our bootstrap
    # variables, or the relaunched app would think it is a sub-process.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("_PYI") and k != "_MEIPASS2"}
    flags = 0
    if (platform or sys.platform) == "win32":
        # DETACHED_PROCESS | NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        flags = 0x00000008 | 0x00000200 | 0x08000000
    (popen or subprocess.Popen)(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-WindowStyle", "Hidden", "-File", helper],
        env=env, creationflags=flags, close_fds=True)
    log_update(f"helper spawned: {helper} (installer={path}, "
               f"app={app_exe})", base_dir=base_dir)
    return helper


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

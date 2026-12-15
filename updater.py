"""Kolom Keyboard self-updater (platform-neutral, testable).

Checks the latest GitHub Release of GITHUB_REPO, downloads
KolomKeyboard-Setup.exe and runs it silently over the existing
install (same Inno Setup AppId => in-place upgrade, settings and
learned words in %APPDATA% are untouched).
"""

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


class UpdateError(Exception):
    """Readable (Bengali) message for the UI."""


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
    return dest


def launch_installer(path):
    """Run the installer silently, detached from us. The caller must
    quit the app right after so the exe is not locked."""
    # A PyInstaller onefile child must not inherit our bootstrap
    # variables, or the relaunched app would think it is a sub-process.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("_PYI") and k != "_MEIPASS2"}
    flags = 0
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen(
        [path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
         "/CLOSEAPPLICATIONS"],
        env=env, creationflags=flags, close_fds=True)

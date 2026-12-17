"""ছবি থেকে ফোন নাম্বার (v2.1.4).

User copies a customer screenshot (right-click Copy image /
Win+Shift+S); Kolom watches the clipboard, OCRs the image OFFLINE
with the Windows built-in OCR engine (Windows.Media.Ocr via
PowerShell/WinRT, no internet, no bundled model), and if a
Bangladeshi mobile number is found the UI shows one floating
button "📞 01... কপি" — one click copies it.  No number, no
button.  Order IDs are deliberately ignored.

Pure logic (phone extraction, clipboard-change decision) is
platform-free and unit-tested; WinRT/PowerShell runs lazily and
fails soft (log + no button) when OCR is unavailable.
"""

import hashlib
import os
import re
import subprocess
import sys
import tempfile

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# 01[3-9] + 8 digits, optional +880 / 880 prefix, spaces or
# dashes between digit groups.  Digit boundaries on both sides
# so an order id like BS12263794751517 never matches inside.
_PHONE_RE = re.compile(
    r"(?<!\d)(\+?880[\s\-]?1[3-9](?:[\s\-]?\d){8}"
    r"|01[3-9](?:[\s\-]?\d){8})(?!\d)")

_LABEL_HINTS = ("phone", "mobile", "ফোন", "মোবাইল", "নাম্বার",
                "নম্বর", "contact")


def normalize_digits(text):
    return (text or "").translate(_BN_DIGITS)


def _clean(candidate):
    digits = re.sub(r"\D", "", candidate)
    if digits.startswith("880") and len(digits) == 13:
        digits = "0" + digits[3:]
    if re.fullmatch(r"01[3-9]\d{8}", digits):
        return digits
    return None


def extract_phone(text):
    """First BD mobile in OCR text, or None.

    A number on a line labelled Phone/Mobile/ফোন wins over an
    earlier unlabelled one (shop hotlines in a footer must not
    beat the customer's own number)."""
    if not text:
        return None
    normalized = normalize_digits(text)
    labelled, plain = [], []
    for line in normalized.splitlines():
        low = line.lower()
        bucket = labelled if any(h in low for h in _LABEL_HINTS) \
            else plain
        for match in _PHONE_RE.finditer(line):
            phone = _clean(match.group(1))
            if phone and phone not in bucket:
                bucket.append(phone)
    # OCR sometimes splits a number across lines / merges lines;
    # fall back to a whole-text scan.
    if not labelled and not plain:
        for match in _PHONE_RE.finditer(normalized.replace("\n", " ")):
            phone = _clean(match.group(1))
            if phone:
                plain.append(phone)
                break
    found = labelled or plain
    return found[0] if found else None


def image_fingerprint(png_bytes):
    return hashlib.sha256(png_bytes or b"").hexdigest()


class ClipboardImageGate:
    """Decide whether a clipboard change is a NEW user image.

    Own writes (fast-paste text, copied phone number) are text,
    never images, and are ignored.  The same image copied twice
    in a row is processed once; copying something else in
    between re-arms it."""

    def __init__(self):
        self._last = None

    def accept(self, png_bytes):
        if not png_bytes:
            return False
        fp = image_fingerprint(png_bytes)
        if fp == self._last:
            return False
        self._last = fp
        return True

    def note_non_image(self):
        """Clipboard now holds text/other: next image is new."""
        self._last = None


# ---------------------------------------------------------------------------
# Windows.Media.Ocr via PowerShell (offline, built into Windows 10/11)
# ---------------------------------------------------------------------------
_PS_OCR = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
function Await($op, $type) {
    $m = [System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod } |
        Select-Object -First 1
    $task = $m.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
    return $task.Result
}
$path = $args[0]
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = $null
foreach ($tag in @('en-US', 'en')) {
    try {
        $lang = [Windows.Globalization.Language]::new($tag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
            if ($engine) { break }
        }
    } catch { }
}
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) { throw 'OCR engine unavailable (no language pack)' }
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
foreach ($line in $result.Lines) { Write-Output $line.Text }
"""


def ocr_image_file(path, runner=None, timeout=20):
    """OCR one image file with Windows.Media.Ocr.  Returns text
    ('' when OCR is unavailable / fails — caller shows nothing)."""
    if sys.platform != "win32" and runner is None:
        return ""
    runner = runner or subprocess.run
    try:
        proc = runner(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", _PS_OCR, path],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return ""
    if getattr(proc, "returncode", 1) != 0:
        return ""
    return proc.stdout or ""


def ocr_png_bytes(png_bytes, ocr_file=None):
    """OCR PNG bytes via a temp file.  Returns text or ''."""
    ocr_file = ocr_file or ocr_image_file
    fd, path = tempfile.mkstemp(suffix=".png", prefix="kolom-ocr-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(png_bytes)
        return ocr_file(path) or ""
    except Exception:
        return ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def phone_from_png(png_bytes, ocr_file=None):
    """PNG bytes -> BD phone number or None (never raises)."""
    try:
        return extract_phone(ocr_png_bytes(png_bytes, ocr_file=ocr_file))
    except Exception:
        return None

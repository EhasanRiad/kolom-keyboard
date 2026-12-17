"""ছবি থেকে ফোন নাম্বার (v2.1.6; অর্ডার আইডি v2.1.7).

User copies a customer screenshot (right-click Copy image /
Win+Shift+S); Kolom watches the clipboard, OCRs the image OFFLINE
with the Tesseract OCR engine BUNDLED with the app (v2.1.5:
Windows.Media.Ocr read nothing on PCs without an OCR language
pack, so it is now only the fallback; no internet either way),
and if a
Bangladeshi mobile number is found it is AUTOMATICALLY copied
to the clipboard (v2.1.6: no second click) and the UI shows a
small popup "✓ নাম্বার কপি হয়েছে" with the number.  No number,
no popup, clipboard untouched.  v2.1.7: an order ID found in
the same screenshot (BS12263794751517, "Order ID: ...") is
shown under the number; clicking it copies the order ID.

Pure logic (phone extraction, clipboard-change decision) is
platform-free and unit-tested; WinRT/PowerShell runs lazily and
fails soft (log + no popup) when OCR is unavailable.
"""

import datetime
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


# Order ID (v2.1.7): Believers IDs look like BS12263794751517.
# A labelled ID ("Order Number: X", "Order ID: X", "অর্ডার আইডি: X")
# wins; a bare BS+digits token is the fallback.  The label pattern
# requires a digit in the ID so "Order ID: Phone" style OCR noise
# and plain words never match.
_BS_ORDER_RE = re.compile(r"(?<![A-Za-z0-9])BS\d{8,}(?!\d)")
_LABELLED_ORDER_RE = re.compile(
    r"(?:order\s*(?:number|no\.?|id|#)?|অর্ডার\s*(?:নাম্বার|নম্বর|আইডি)?)"
    r"\s*[:#\-]?\s*([A-Za-z]{1,4}[-]?\d[\w\-]{4,})",
    re.IGNORECASE)


def extract_order_id(text):
    """Order ID from OCR/copied text, or None."""
    if not text:
        return None
    normalized = normalize_digits(text)
    for match in _LABELLED_ORDER_RE.finditer(normalized):
        candidate = match.group(1).strip("-")
        # A phone number after an "order" label is not an order ID,
        # and neither is a bare date/amount.
        if _clean(candidate) or re.fullmatch(r"\d[\d\-]*", candidate):
            continue
        if any(ch.isalpha() for ch in candidate):
            return candidate.upper() if candidate[:2].upper() == "BS" \
                else candidate
    match = _BS_ORDER_RE.search(normalized)
    return match.group(0) if match else None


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


def format_phone(phone):
    """01823881186 -> "01823 881186" for display (copy stays raw)."""
    phone = phone or ""
    return f"{phone[:5]} {phone[5:]}" if len(phone) == 11 else phone


def popup_lines(phone, order_id=None, source="image"):
    """(title, number, order_line, subtitle) for the popup.

    Image copy (v2.1.6): number auto-copied, Ctrl+V hint.
    Text copy (v2.1.7): clipboard is NOT overwritten (the user
    copied that text on purpose); the status script is searching
    in the background instead.  order_line is None when the
    screenshot/text carried no order ID."""
    order_line = f"অর্ডার আইডি: {order_id}  ⧉" if order_id else None
    if source == "text":
        return ("নাম্বার পেয়েছি — স্ট্যাটাস খোঁজা হচ্ছে",
                format_phone(phone), order_line,
                "আপনার কপি করা লেখা বদলানো হয়নি")
    return ("✓ নাম্বার কপি হয়েছে", format_phone(phone), order_line,
            "Ctrl+V দিয়ে যেখানে খুশি বসান")


class AutoCopyCoordinator:
    """v2.1.6 auto-copy decisions, platform-free.

    The UI copies the found number itself; that write must not
    retrigger OCR (loop guard), a newer image copied while OCR
    is busy must not be lost (latest pending wins), and the
    same number found again still re-copies + re-shows."""

    def __init__(self):
        self._own_text = None
        self._busy = False
        self._pending = None

    # OCR busy / pending image -----------------------------------
    def begin(self, png_bytes):
        """True: start OCR now.  False: queued as pending."""
        if self._busy:
            self._pending = png_bytes
            return False
        self._busy = True
        return True

    def finish(self):
        """OCR done -> pending image to process next, or None."""
        self._busy = False
        pending, self._pending = self._pending, None
        if pending:
            self._busy = True
        return pending

    @property
    def busy(self):
        return self._busy

    # own clipboard write guard ----------------------------------
    def note_own_write(self, phone):
        self._own_text = phone

    def is_own_write(self, text):
        return bool(text) and text == self._own_text

    def clear_own_write(self):
        self._own_text = None


# ---------------------------------------------------------------------------
# Bundled Tesseract (v2.1.5) — works on every PC, no language pack needed.
# CI stages tesseract.exe + DLLs + tessdata/eng.traineddata into
# tesseract-bundle/ and PyInstaller ships it as "tesseract/" in the exe.
# ---------------------------------------------------------------------------

def _candidate_tesseract_dirs():
    dirs = []
    env = os.environ.get("KOLOM_TESSERACT_DIR")
    if env:
        dirs.append(env)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(os.path.join(meipass, "tesseract"))
    if getattr(sys, "frozen", False):
        dirs.append(os.path.join(os.path.dirname(sys.executable),
                                 "tesseract"))
    here = os.path.dirname(os.path.abspath(__file__))
    dirs.append(os.path.join(here, "tesseract-bundle"))
    dirs.append(os.path.join(here, "tesseract"))
    for base in (os.environ.get("ProgramFiles"),
                 os.environ.get("ProgramFiles(x86)")):
        if base:
            dirs.append(os.path.join(base, "Tesseract-OCR"))
    return dirs


def find_tesseract():
    """(exe_path, tessdata_dir) for bundled/system Tesseract, or None."""
    for d in _candidate_tesseract_dirs():
        exe = os.path.join(d, "tesseract.exe")
        tessdata = os.path.join(d, "tessdata")
        if os.path.isfile(exe) and os.path.isfile(
                os.path.join(tessdata, "eng.traineddata")):
            return exe, tessdata
    return None


def log_ocr(engine, text, phone=None):
    """Append one diagnostic line to
    %APPDATA%\\KolomKeyboard\\phone_ocr.log (never raises)."""
    try:
        base = os.environ.get("APPDATA") or tempfile.gettempdir()
        folder = os.path.join(base, "KolomKeyboard")
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        snippet = " ".join((text or "").split())[:200]
        with open(os.path.join(folder, "phone_ocr.log"), "a",
                  encoding="utf-8") as fh:
            fh.write(f"{stamp} engine={engine} phone={phone or '-'} "
                     f"text={snippet!r}\n")
    except Exception:
        pass


def _run_tesseract(exe, tessdata, path, runner, timeout,
                   whitelist=None):
    cmd = [exe, path, "stdout", "--tessdata-dir", tessdata,
           "-l", "eng", "--psm", "6"]
    if whitelist:
        cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
    try:
        proc = runner(cmd, capture_output=True, text=True,
                      encoding="utf-8", errors="replace",
                      timeout=timeout,
                      creationflags=getattr(subprocess,
                                            "CREATE_NO_WINDOW", 0))
    except Exception:
        return ""
    if getattr(proc, "returncode", 1) != 0:
        return ""
    return proc.stdout or ""


def _image_variants(path):
    """[original, inverted] temp paths (caller deletes extras).

    Order screenshots are white text on a dark box, which
    Tesseract reads badly; the inverted copy is black-on-white.
    Upscaling small images helps too.  PIL missing -> original
    only."""
    variants = [path]
    try:
        from PIL import Image, ImageOps
        img = Image.open(path).convert("RGB")
        if max(img.size) < 1600:
            scale = 1600 / max(img.size)
            img = img.resize((int(img.width * scale),
                              int(img.height * scale)))
        for make in (lambda im: im, ImageOps.invert):
            fd, tmp = tempfile.mkstemp(suffix=".png",
                                       prefix="kolom-ocr-var-")
            os.close(fd)
            make(img).save(tmp)
            variants.append(tmp)
    except Exception:
        pass
    return variants


def ocr_with_tesseract(path, runner=None, timeout=20):
    """Bundled Tesseract OCR.  Plain pass first (keeps the Phone:
    label) on original + inverted variants; if no phone is in
    them, a digits-only whitelist pass — screenshots are noisy
    and digits are all we need."""
    found = find_tesseract()
    if not found:
        return ""
    exe, tessdata = found
    runner = runner or subprocess.run
    variants = _image_variants(path)
    best = ""
    phone_text = ""
    try:
        # Plain pass on every variant: return at once when one
        # variant carries BOTH phone and order ID (v2.1.7);
        # phone-only keeps looking at the other variants for the
        # order ID, but never falls to the digits pass (it cannot
        # read the BS letters anyway).
        for variant in variants:
            text = _run_tesseract(exe, tessdata, variant,
                                  runner, timeout)
            if text and extract_phone(text):
                if extract_order_id(text):
                    return text
                phone_text = phone_text or text
            elif text and not best:
                best = text
        if phone_text:
            return phone_text
        for variant in variants:
            text = _run_tesseract(exe, tessdata, variant,
                                  runner, timeout,
                                  whitelist="0123456789+-")
            if text and extract_phone(text):
                return text
            if text and not best:
                best = text
        return best
    finally:
        for variant in variants[1:]:
            try:
                os.unlink(variant)
            except OSError:
                pass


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


def _ocr_windows(path, runner, timeout):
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


def ocr_image_file(path, runner=None, timeout=20):
    """OCR one image file: bundled Tesseract first, Windows.Media.Ocr
    fallback.  Returns text ('' when both fail — caller shows
    nothing).  Every attempt is logged to phone_ocr.log."""
    if sys.platform != "win32" and runner is None \
            and not find_tesseract():
        return ""
    runner = runner or subprocess.run
    text = ocr_with_tesseract(path, runner=runner, timeout=timeout)
    if text:
        log_ocr("tesseract", text, extract_phone(text))
        if extract_phone(text):
            return text
    if sys.platform == "win32" or runner is not subprocess.run:
        win = _ocr_windows(path, runner, timeout)
        if win:
            log_ocr("windows", win, extract_phone(win))
            if extract_phone(win):
                return win
            return text or win
    if not text:
        log_ocr("none", "")
    return text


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
    return details_from_png(png_bytes, ocr_file=ocr_file)[0]


def details_from_png(png_bytes, ocr_file=None):
    """PNG bytes -> (phone, order_id), either may be None.

    Never raises.  Order ID is only reported alongside a phone:
    a screenshot with an order ID but no number stays silent,
    exactly like v2.1.6."""
    try:
        text = ocr_png_bytes(png_bytes, ocr_file=ocr_file)
    except Exception:
        return None, None
    phone = extract_phone(text)
    if not phone:
        return None, None
    return phone, extract_order_id(text)

"""Bangla voice typing (v1.6.0) -- fully offline streaming ASR.

Engine: sherpa-onnx + Vosk Bengali Zipformer transducer model
(Apache-2.0, from k2-fsa/sherpa-onnx GitHub releases).  The model
(~83 MB) is NOT bundled in the installer; on first voice use the app
asks consent, downloads it to %APPDATA%/KolomKeyboard/models/ and
verifies the pinned SHA-256 below before extracting.  After that,
dictation never touches the network: audio stays on the PC.

Everything import-heavy (sherpa_onnx / sounddevice / numpy) is lazy,
so if those wheels fail to load on some PC the keyboard keeps working
with voice disabled and a Bengali notice instead of crashing.
"""

import datetime
import hashlib
import inspect
import os
import platform
import queue
import re
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import urllib.request

import netutil

MODEL_NAME = "sherpa-onnx-streaming-zipformer-bn-vosk-2026-02-09"
MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
             f"asr-models/{MODEL_NAME}.tar.bz2")
# Pinned after downloading the archive ourselves (2026-12-15):
# 87,289,525 bytes, encoder/decoder/joiner/tokens + test_wavs inside.
MODEL_SHA256 = "1bc89d81ee33ba7ddef8454736aeeb55e3cc1593274272485c6da342202b4b18"
MODEL_SIZE_BYTES = 87289525
MODEL_FILES = ("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")
SAMPLE_RATE = 16000
AUTO_STOP_SILENCE = 120.0   # seconds of silence -> stop listening
SPEECH_LEVEL_THRESHOLD = 0.03   # mic level (0..1) that counts as speech
MAX_QUEUED_CHUNKS = 50     # ~5s of 0.1s chunks; older audio is dropped
SILENCE_NOTICE_BN = ("নীরবতায় ভয়েস বন্ধ হয়েছে — "
                     "আবার বলতে Ctrl+Alt+V চাপুন।")
_TICK = object()            # queue sentinel; never compare ndarray == str


class VoiceError(Exception):
    """User-facing (Bengali) voice failure."""


# ---------------------------------------------------------------------------
# Model location / download / verification
# ---------------------------------------------------------------------------

def app_data_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "KolomKeyboard")


def models_root(base=None):
    return os.path.join(base or app_data_dir(), "models")


def model_dir(base=None):
    return os.path.join(models_root(base), MODEL_NAME)


def model_ready(base=None):
    folder = model_dir(base)
    return all(os.path.isfile(os.path.join(folder, name))
               and os.path.getsize(os.path.join(folder, name)) > 0
               for name in MODEL_FILES)


def model_file_problems(folder):
    """Human-readable list of missing/empty model files (empty = OK)."""
    problems = []
    for name in MODEL_FILES:
        path = os.path.join(folder, name) if folder else name
        try:
            size = os.path.getsize(path)
        except OSError:
            problems.append(f"{name}: পাওয়া যায়নি")
        else:
            if size <= 0:
                problems.append(f"{name}: ফাঁকা ফাইল (0 byte)")
    return problems


def validate_model_files(folder):
    problems = model_file_problems(folder)
    if problems:
        raise VoiceError(
            "ভয়েস মডেলের ফাইল ঠিক নেই: " + "; ".join(problems) +
            "। সেটিংস থেকে মডেল মুছে আবার ডাউনলোড করুন।")
    return folder


# ---------------------------------------------------------------------------
# Diagnostics: every voice failure leaves a traceback in voice.log
# ---------------------------------------------------------------------------

def voice_log_path(base=None):
    return os.path.join(base or app_data_dir(), "voice.log")


def _short_exception(exc, limit=320):
    if exc is None:
        return ""
    text = f"{type(exc).__name__}: {exc}".strip()
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _module_version(module):
    return str(getattr(module, "__version__", "unknown"))


def _dependency_context():
    lines = []
    for name in ("numpy", "sherpa_onnx", "sounddevice", "certifi"):
        try:
            module = __import__(name)
            lines.append(
                f"{name}: version={_module_version(module)} "
                f"file={getattr(module, '__file__', '?')}")
        except Exception as exc:  # diagnostics must never raise
            lines.append(f"{name}: IMPORT FAILED {_short_exception(exc)}")
    return lines


def _input_device_context():
    try:
        import sounddevice as sd
    except Exception as exc:
        return [f"default input device: unavailable ({_short_exception(exc)})"]
    lines = []
    try:
        lines.append(f"default input device: sounddevice default.device={sd.default.device!r}")
    except Exception as exc:
        lines.append(f"default input device: {_short_exception(exc)}")
    try:
        devices = list(sd.query_devices())
        inputs = [(i, d) for i, d in enumerate(devices)
                  if _device_value(d, "max_input_channels", 0)]
        lines.append(f"input devices: {len(inputs)}")
        for index, device in inputs[:12]:
            lines.append(
                f"  [{index}] {_device_value(device, 'name', '?')} "
                f"channels={_device_value(device, 'max_input_channels', '?')} "
                f"default_samplerate="
                f"{_device_value(device, 'default_samplerate', '?')}")
    except Exception as exc:
        lines.append(f"query_devices failed: {_short_exception(exc)}")
    return lines


def collect_voice_context(folder=None):
    folder = folder or model_dir()
    lines = [
        f"python: {sys.version.replace(chr(10), ' ')}",
        f"platform: {platform.platform()}",
        f"executable: {sys.executable}",
        f"model folder: {folder}",
        f"model folder is_ascii: {is_ascii_path(folder)}",
    ]
    for name in MODEL_FILES:
        path = os.path.join(folder, name)
        try:
            lines.append(f"  {name}: {os.path.getsize(path)} bytes")
        except OSError as exc:
            lines.append(f"  {name}: missing ({_short_exception(exc)})")
    lines.extend(_dependency_context())
    lines.extend(_input_device_context())
    return lines


def log_voice_error(label, exc=None, folder=None, base=None):
    """Append traceback + environment context to voice.log.

    Returns the log path, or '' if even logging failed.  Never raises:
    diagnostics must not replace the original voice error.
    """
    path = voice_log_path(base)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"\n[{stamp}] {label}\n")
            for line in collect_voice_context(folder):
                fh.write(line + "\n")
            if exc is not None:
                fh.write("traceback:\n")
                fh.write("".join(traceback.format_exception(
                    type(exc), exc, exc.__traceback__)))
                cause = exc.__cause__ or exc.__context__
                if cause is not None and cause is not exc:
                    fh.write("cause traceback:\n")
                    fh.write("".join(traceback.format_exception(
                        type(cause), cause, cause.__traceback__)))
        return path
    except Exception:
        return ""


def log_voice_event(label, detail="", base=None):
    """Append one heartbeat line to voice.log.  Never raises.

    Session start / final-segment / stop-reason lines make the next
    "voice stopped after a while" report diagnosable from the log
    alone.  Segment text itself is never logged (privacy) -- only
    counts and lengths.
    """
    path = voice_log_path(base)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        stamp = datetime.datetime.now().astimezone().isoformat(
            timespec="seconds")
        line = f"[{stamp}] {label}"
        if detail:
            line += f" {detail}"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return path
    except Exception:
        return ""


def format_voice_error(summary, exc=None, log_path=""):
    """Bengali popup text that always carries the real reason."""
    detail = _short_exception(exc.__cause__ if exc is not None and
                              exc.__cause__ is not None else exc)
    parts = [summary]
    if detail and detail not in summary:
        parts.append(f"কারণ: {detail}")
    if log_path:
        parts.append(f"বিস্তারিত লগ: {log_path}\n"
                     "সমস্যা থাকলে এই voice.log ফাইলটি ডেভেলপারকে পাঠান।")
    return "\n\n".join(parts)


def is_ascii_path(path):
    try:
        str(path).encode("ascii")
        return True
    except (UnicodeEncodeError, ValueError):
        return False


def _ascii_model_roots():
    roots = []
    for env_name in ("ProgramData", "TEMP", "TMP"):
        value = os.environ.get(env_name)
        if value:
            roots.append(value)
    roots.append(tempfile.gettempdir())
    if sys.platform == "win32":
        roots.append("C:\\KolomKeyboardCache")
    # Preserve order, drop duplicates.
    return list(dict.fromkeys(roots))


def ensure_ascii_model_dir(folder, roots=None):
    """Return a model folder whose path is ASCII-only.

    ONNX Runtime on Windows can fail to open model files when the user
    profile path contains non-ASCII characters.  In that case copy the
    (already verified) model files to an ASCII-safe cache and load
    from there.  ``roots`` is injectable for tests.
    """
    validate_model_files(folder)
    if is_ascii_path(folder):
        return folder
    last_error = None
    for root in (roots if roots is not None else _ascii_model_roots()):
        if not root or not is_ascii_path(root):
            continue
        dest = os.path.join(root, "KolomKeyboard", "models", MODEL_NAME)
        if not is_ascii_path(dest):
            continue
        try:
            os.makedirs(dest, exist_ok=True)
            for name in MODEL_FILES:
                source = os.path.join(folder, name)
                target = os.path.join(dest, name)
                if (os.path.isfile(target)
                        and os.path.getsize(target) == os.path.getsize(source)):
                    continue
                partial = target + ".part"
                shutil.copyfile(source, partial)
                os.replace(partial, target)
            validate_model_files(dest)
            return dest
        except Exception as exc:  # try the next cache root
            last_error = exc
    raise VoiceError(
        "মডেলের পথে বাংলা/অন্য অক্ষর থাকায় ASCII পথে কপি করা যায়নি।"
    ) from last_error


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive(path, expected=MODEL_SHA256):
    return os.path.isfile(path) and sha256_of(path) == expected


def safe_extract_tar_bz2(archive, dest):
    """Extract a .tar.bz2 into dest, refusing path traversal, absolute
    paths and links.  Returns the list of extracted relative paths."""
    dest = os.path.abspath(dest)
    os.makedirs(dest, exist_ok=True)
    extracted = []
    with tarfile.open(archive, "r:bz2") as tar:
        for member in tar.getmembers():
            name = member.name.replace("\\", "/")
            if member.issym() or member.islnk():
                raise VoiceError("মডেল ফাইলটি নিরাপদ নয় (লিংক পাওয়া গেছে)।")
            target = os.path.abspath(os.path.join(dest, name))
            if target != dest and not target.startswith(dest + os.sep):
                raise VoiceError("মডেল ফাইলটি নিরাপদ নয় (পথ বাইরে যাচ্ছে)।")
            if member.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            if not member.isfile():
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                continue
            with source, open(target, "wb") as out:
                shutil.copyfileobj(source, out)
            extracted.append(os.path.relpath(target, dest))
    return extracted


def download_model(base=None, progress=None, url=MODEL_URL,
                   expected_sha=MODEL_SHA256, opener=None):
    """Download + verify + extract the voice model.

    progress(percent:int) is called while downloading (0..100).
    Raises VoiceError (Bengali) on any failure; a hash mismatch
    deletes the archive and installs nothing."""
    root = models_root(base)
    os.makedirs(root, exist_ok=True)
    archive = os.path.join(root, MODEL_NAME + ".tar.bz2.part")
    final_archive = os.path.join(root, MODEL_NAME + ".tar.bz2")
    def _default_open(u):
        req = urllib.request.Request(
            u, headers={"User-Agent": "KolomKeyboard-VoiceModel"})
        return netutil.open_url(req, timeout=60)
    open_url = opener or _default_open
    try:
        with open_url(url) as response, open(archive, "wb") as out:
            total = 0
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except Exception:
                total = 0
            done = 0
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress is not None:
                    percent = int(done * 100 / total) if total else 0
                    progress(max(0, min(100, percent)))
    except VoiceError:
        raise
    except Exception as exc:
        _remove_quietly(archive)
        raise VoiceError(
            "মডেল ডাউনলোড হয়নি।\n\n"
            + netutil.classify_error(exc)
            + "\nআবার চেষ্টা করুন।") from exc
    if not verify_archive(archive, expected_sha):
        _remove_quietly(archive)
        raise VoiceError("ডাউনলোড করা মডেলের যাচাই মেলেনি (SHA-256)। "
                         "ফাইলটি মুছে ফেলা হয়েছে; আবার চেষ্টা করুন।")
    os.replace(archive, final_archive)
    staging = os.path.join(root, ".extracting")
    shutil.rmtree(staging, ignore_errors=True)
    try:
        safe_extract_tar_bz2(final_archive, staging)
        extracted_dir = os.path.join(staging, MODEL_NAME)
        if not all(os.path.isfile(os.path.join(extracted_dir, name))
                   for name in MODEL_FILES):
            raise VoiceError("মডেলের ভেতরে দরকারি ফাইল পাওয়া যায়নি।")
        target = model_dir(base)
        shutil.rmtree(target, ignore_errors=True)
        os.replace(extracted_dir, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        _remove_quietly(final_archive)
    if progress is not None:
        progress(100)
    return model_dir(base)


def delete_model(base=None):
    shutil.rmtree(model_dir(base), ignore_errors=True)
    _remove_quietly(os.path.join(models_root(base),
                                 MODEL_NAME + ".tar.bz2"))


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Voice commands + segment spacing (pure, unit-tested)
# ---------------------------------------------------------------------------

# Spoken command phrase -> punctuation.  Longest phrases first so
# "প্রশ্নবোধক চিহ্ন" wins over any shorter overlap.
VOICE_COMMANDS = (
    ("নতুন অনুচ্ছেদ", "\n\n"),
    ("প্রশ্নবোধক চিহ্ন", "?"),
    ("প্রশ্ন চিহ্ন", "?"),
    ("নতুন লাইন", "\n"),
    ("দাঁড়ি", "।"),
    ("কমা", ","),
)
def _canon(text):
    """Spelling-tolerant key: the ASR spells the same spoken word many
    ways (দাঁড়ি / দাড়ি / দাড়ী, চিহ্ন / চিন্হ), so compare with the
    chandrabindu, nukta, hasanta, ZWJ/ZWNJ and long/short vowel
    differences removed."""
    import unicodedata
    out = unicodedata.normalize("NFC", text or "")
    for ch in ("\u200c", "\u200d", "\u0981", "\u09bc", "\u09cd"):
        out = out.replace(ch, "")
    return out.replace("\u09c0", "\u09bf").replace("\u09c2", "\u09c1")


# Extra spoken variants the recognizer really produces (matched with
# _canon, spaces ignored).  "প্রশ্ন" alone is NOT a command: it is a
# normal word ("question").
_EXTRA_PHRASES = (
    ("দাঁড়ি", "।"), ("দাড়ি", "।"), ("দাড়ী", "।"), ("দাঁড়ী", "।"),
    ("দারি", "।"), ("পূর্ণচ্ছেদ", "।"), ("পূর্ণছেদ", "।"),
    ("প্রশ্নচিহ্ন", "?"), ("প্রশ্ন চিন্হ", "?"), ("প্রশ্ন চিন্ন", "?"),
    ("প্রশ্নবোধক", "?"), ("কোয়েশ্চেন মার্ক", "?"), ("কোশ্চেন মার্ক", "?"),
    ("কোমা", ","),
    ("নিউ লাইন", "\n"), ("নতুন প্যারাগ্রাফ", "\n\n"),
    ("নিউ প্যারাগ্রাফ", "\n\n"),
)
_PHRASE_MAP = {}
for _phrase, _symbol in tuple(VOICE_COMMANDS) + _EXTRA_PHRASES:
    _PHRASE_MAP[_canon(_phrase).replace(" ", "")] = _symbol
_QUESTION_WORD = _canon("প্রশ্ন")
_CHIHNO = _canon("চিহ্ন")


def _looks_like_chihno(token):
    """Mis-heard 'চিহ্ন' right after 'প্রশ্ন' (চিনহ, চিহ্ণ, চিন্ন ...)."""
    import difflib
    key = _canon(token)
    return len(key) >= 3 and key.startswith("চি") \
        and difflib.SequenceMatcher(None, key, _CHIHNO).ratio() >= 0.6


def apply_voice_commands(text):
    """Replace spoken command words with punctuation, tidying the
    spaces around them: 'আমি ভালো আছি দাঁড়ি' -> 'আমি ভালো আছি।'"""
    tokens = (text or "").split(" ")
    out, i = [], 0
    while i < len(tokens):
        if not tokens[i]:
            i += 1
            continue
        for n in (3, 2, 1):
            chunk = tokens[i:i + n]
            if len(chunk) < n or not all(chunk):
                continue
            symbol = _PHRASE_MAP.get(_canon("".join(chunk)))
            if symbol is not None:
                out.append(symbol)
                i += n
                break
        else:
            if i + 1 < len(tokens) and _canon(tokens[i]) == _QUESTION_WORD \
                    and tokens[i + 1] and _looks_like_chihno(tokens[i + 1]):
                out.append("?")
                i += 2
            else:
                out.append(tokens[i])
                i += 1
    text = " ".join(out)
    text = re.sub(r"[ \t]+([।,?])", r"\1", text)      # no space before punct
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)       # clean around newlines
    text = re.sub(r" {2,}", " ", text)
    return text.strip(" \t")   # keep a pure "\n" (নতুন লাইন) segment


class SegmentFormatter:
    """Turns final ASR segments into text to insert at the caret,
    keeping spacing sensible across segments and punctuation commands.

    'আমার' -> 'আমার'; next 'নাম' -> ' নাম'; then 'দাঁড়ি' -> '।';
    then 'সে' -> ' সে'; 'নতুন লাইন' -> '\\n'; 'পরের' -> 'পরের'.
    """

    def __init__(self):
        self._pending_space = False

    def reset(self):
        self._pending_space = False

    def format(self, raw_segment):
        text = apply_voice_commands(raw_segment)
        if not text:
            return ""
        if text[0] in "।,?\n":
            insert = text
        else:
            insert = (" " if self._pending_space else "") + text
        # After a newline no leading space; after anything else the
        # next word segment needs one space before it.
        self._pending_space = not insert.endswith("\n")
        return insert


def encode_for_mode(text, mode):
    """Voice text is Bangla Unicode; Bijoy ANSI mode gets it in
    SutonnyMJ encoding like typed text.  English mode still inserts
    Bangla (voice is always Bangla)."""
    if mode == "bijoy_ansi":
        from converter import unicode_to_bijoy
        return unicode_to_bijoy(text)
    return text


# ---------------------------------------------------------------------------
# Availability + streaming recognizer
# ---------------------------------------------------------------------------

def _load_voice_deps():
    import numpy
    import sherpa_onnx
    import sounddevice
    return numpy, sherpa_onnx, sounddevice


def voice_available(folder=None, log_failure=False):
    """(True, '') if sherpa/sounddevice/numpy import, else
    (False, Bengali reason with the real import error).  Never raises."""
    try:
        _load_voice_deps()
    except Exception as exc:
        log_path = (log_voice_error("voice dependencies unavailable", exc,
                                    folder=folder)
                    if log_failure else "")
        return False, format_voice_error(
            "ভয়েস টাইপিং এই PC-তে চালু করা যায়নি "
            "(দরকারি অংশ লোড হয়নি)। কিবোর্ডের বাকি সব "
            "আগের মতোই চলবে।", exc, log_path)
    return True, ""


def create_recognizer(folder, sherpa_module=None):
    """Load the streaming recognizer, defensively across sherpa API
    versions.  Raises VoiceError (Bengali) chained to the real error."""
    if sherpa_module is None:
        import sherpa_onnx as sherpa_module
    load_folder = ensure_ascii_model_dir(folder)
    kwargs = dict(
        encoder=os.path.join(load_folder, "encoder.onnx"),
        decoder=os.path.join(load_folder, "decoder.onnx"),
        joiner=os.path.join(load_folder, "joiner.onnx"),
        tokens=os.path.join(load_folder, "tokens.txt"),
        num_threads=2, sample_rate=SAMPLE_RATE, feature_dim=80,
        enable_endpoint_detection=True,
        # Tuned on the model's test wav: 2.4/1.0 fired ~2.2s after
        # speech ended; 1.4/0.7 lands the segment in about a second.
        rule1_min_trailing_silence=1.4,
        rule2_min_trailing_silence=0.7,
        rule3_min_utterance_length=20)
    optional = {"provider": "cpu", "decoding_method": "greedy_search"}
    factory = sherpa_module.OnlineRecognizer.from_transducer
    try:
        params = inspect.signature(factory).parameters
    except (TypeError, ValueError):
        params = None
    if params is not None:
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD
                             for p in params.values())
        for key, value in optional.items():
            if accepts_kwargs or key in params:
                kwargs[key] = value
        try:
            return factory(**kwargs)
        except TypeError as exc:
            # A **kwargs pybind wrapper can still reject newer options.
            if not any(key in kwargs for key in optional) or (
                    "unexpected" not in str(exc)
                    and "got an" not in str(exc)):
                raise VoiceError("ভয়েস মডেল লোড করা যায়নি।") from exc
            base_kwargs = {k: v for k, v in kwargs.items()
                           if k not in optional}
            try:
                return factory(**base_kwargs)
            except Exception as fallback_exc:
                raise VoiceError(
                    "ভয়েস মডেল লোড করা যায়নি।") from fallback_exc
        except Exception as exc:
            raise VoiceError("ভয়েস মডেল লোড করা যায়নি।") from exc
    # Signature unavailable (some pybind builds): try modern kwargs,
    # fall back only on an argument-shape TypeError.
    try:
        return factory(**{**kwargs, **optional})
    except TypeError as exc:
        if "unexpected" not in str(exc) and "got an" not in str(exc):
            raise VoiceError("ভয়েস মডেল লোড করা যায়নি।") from exc
        try:
            return factory(**kwargs)
        except Exception as fallback_exc:
            raise VoiceError("ভয়েস মডেল লোড করা যায়নি।") from fallback_exc
    except Exception as exc:
        raise VoiceError("ভয়েস মডেল লোড করা যায়নি।") from exc


# ---------------------------------------------------------------------------
# Microphone: device choice, format fallback, downmix + resample
# ---------------------------------------------------------------------------

def _device_value(device, key, default=None):
    if isinstance(device, dict):
        return device.get(key, default)
    return getattr(device, key, default)


def _input_devices(sd):
    try:
        devices = list(sd.query_devices())
    except Exception:
        return []
    return [(index, device) for index, device in enumerate(devices)
            if int(_device_value(device, "max_input_channels", 0) or 0) > 0]


def _default_input_index(sd):
    try:
        default = sd.default.device
    except Exception:
        return None
    if isinstance(default, (list, tuple)):
        default = default[0] if default else None
    try:
        index = int(default)
    except (TypeError, ValueError):
        return None
    return index if index >= 0 else None


def choose_input_device(sd):
    """(index, info) for the default input, else first input device."""
    inputs = _input_devices(sd)
    default_index = _default_input_index(sd)
    for index, device in inputs:
        if index == default_index:
            return index, device
    if inputs:
        return inputs[0]
    return None, None


def convert_audio_chunk(indata, source_rate, np_module=None):
    """Downmix any channel count to mono and linearly resample to
    16 kHz float32.  Pure math, unit-tested."""
    if np_module is None:
        import numpy as np_module
    samples = np_module.asarray(indata, dtype=np_module.float32)
    if samples.ndim == 2:
        samples = (samples.mean(axis=1) if samples.shape[1]
                   else samples.reshape(-1))
    elif samples.ndim > 2:
        samples = samples.reshape(samples.shape[0], -1).mean(axis=1)
    else:
        samples = samples.reshape(-1)
    samples = samples.astype(np_module.float32, copy=False)
    source_rate = int(source_rate or SAMPLE_RATE)
    if source_rate == SAMPLE_RATE or len(samples) == 0:
        return samples.copy()
    out_len = max(1, int(round(len(samples) * SAMPLE_RATE / source_rate)))
    positions = np_module.linspace(0, len(samples) - 1, out_len)
    return np_module.interp(
        positions, np_module.arange(len(samples)), samples
    ).astype(np_module.float32)


def open_microphone(sd, on_samples, np_module=None, on_status=None):
    """Open/start an input stream, retrying device-native formats.

    ``on_samples`` receives 16 kHz mono float32 chunks.  Returns
    (stream, info-dict).  Raises VoiceError with the distinct mic
    message chained to the last PortAudio error.
    """
    if np_module is None:
        import numpy as np_module
    inputs = _input_devices(sd)
    chosen_index, _chosen = choose_input_device(sd)
    ordered = sorted(inputs, key=lambda item: item[0] != chosen_index)
    if not ordered:
        ordered = [(None, {})]

    attempts = []
    for index, device in ordered:
        native_rate = int(_device_value(
            device, "default_samplerate", SAMPLE_RATE) or SAMPLE_RATE)
        native_channels = max(1, int(_device_value(
            device, "max_input_channels", 1) or 1))
        for rate, channels in ((SAMPLE_RATE, 1),
                               (native_rate, native_channels),
                               (native_rate, 1)):
            attempt = (index, int(rate), int(channels))
            if attempt not in attempts:
                attempts.append(attempt)

    last_error = None
    for index, rate, channels in attempts:
        def callback(indata, frames, time_info, status,
                     _rate=rate):
            # PortAudio status flags (overflow etc.) are non-fatal;
            # converted audio is still usable -- but report them so a
            # degrading mic stream is visible in voice.log instead of
            # silently producing gaps.  Never raise inside the
            # PortAudio callback: that can kill the stream quietly.
            try:
                if status and on_status is not None:
                    on_status(str(status))
                on_samples(convert_audio_chunk(indata, _rate, np_module))
            except Exception as exc:
                if on_status is not None:
                    on_status(f"callback error: {_short_exception(exc)}")

        kwargs = dict(samplerate=rate, channels=channels,
                      dtype="float32",
                      blocksize=max(256, int(rate * 0.1)),
                      callback=callback)
        if index is not None:
            kwargs["device"] = index
        stream = None
        try:
            stream = sd.InputStream(**kwargs)
            stream.start()
            return stream, {"device": index, "samplerate": rate,
                            "channels": channels}
        except Exception as exc:
            last_error = exc
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
    raise VoiceError(
        "মাইক্রোফোন চালু করা যায়নি। Windows Settings → Privacy → "
        "Microphone-এ অনুমতি আছে কিনা, আর মাইক লাগানো আছে "
        "কিনা দেখুন।") from last_error


def run_voice_self_test(folder=None, deps_loader=None,
                        recognizer_factory=None, mic_opener=None,
                        base=None):
    """Step-by-step voice diagnostics for Settings.

    Returns [(label, ok, detail), ...] in Bengali.  Every failure is
    also written to voice.log with its traceback.  Injectable fakes
    keep this unit-testable without a mic/model.
    """
    folder = folder or model_dir(base)
    results = []
    deps = None

    def record(label, ok, detail=""):
        results.append((label, bool(ok), detail))
        return ok

    try:
        deps = (deps_loader or _load_voice_deps)()
        np_module, sherpa_module, sd_module = deps
        record("দরকারি অংশ (sherpa/sounddevice/numpy)", True,
               f"sherpa {_module_version(sherpa_module)}, "
               f"sounddevice {_module_version(sd_module)}, "
               f"numpy {_module_version(np_module)}")
    except Exception as exc:
        log_voice_error("voice self-test: dependencies", exc,
                        folder=folder, base=base)
        record("দরকারি অংশ (sherpa/sounddevice/numpy)", False,
               _short_exception(exc))
        np_module = sherpa_module = sd_module = None

    problems = model_file_problems(folder)
    if problems:
        exc = VoiceError("; ".join(problems))
        log_voice_error("voice self-test: model files", exc,
                        folder=folder, base=base)
        record("মডেল ফাইল", False, "; ".join(problems))
    else:
        sizes = ", ".join(
            f"{name} {os.path.getsize(os.path.join(folder, name))} B"
            for name in MODEL_FILES)
        record("মডেল ফাইল", True, sizes)

    try:
        if deps is None:
            raise VoiceError("দরকারি অংশ লোড হয়নি বলে মডেল পরীক্ষা হয়নি।")
        if problems:
            raise VoiceError("মডেল ফাইল ঠিক নেই বলে লোড পরীক্ষা হয়নি।")
        factory = recognizer_factory or (
            lambda path: create_recognizer(path, sherpa_module))
        recognizer = factory(folder)
        if hasattr(recognizer, "create_stream"):
            recognizer.create_stream()
        record("মডেল লোড (recognizer)", True, "সফলভাবে লোড হয়েছে")
    except Exception as exc:
        log_voice_error("voice self-test: recognizer", exc,
                        folder=folder, base=base)
        record("মডেল লোড (recognizer)", False, _short_exception(
            exc.__cause__ or exc))

    stream = None
    try:
        if deps is None:
            raise VoiceError("দরকারি অংশ লোড হয়নি বলে মাইক পরীক্ষা হয়নি।")
        opener = mic_opener or (
            lambda callback: open_microphone(sd_module, callback, np_module))
        opened = opener(lambda samples: None)
        stream, info = opened if isinstance(opened, tuple) else (opened, {})
        record("মাইক্রোফোন খোলা", True,
               f"device={info.get('device')}, "
               f"{info.get('samplerate')} Hz, "
               f"{info.get('channels')} channel")
    except Exception as exc:
        log_voice_error("voice self-test: microphone", exc,
                        folder=folder, base=base)
        record("মাইক্রোফোন খোলা", False, _short_exception(
            exc.__cause__ or exc))
    finally:
        if stream is not None:
            for method in ("stop", "close"):
                try:
                    getattr(stream, method)()
                except Exception:
                    pass
    return results


def format_self_test_results(results, log_path=""):
    lines = []
    for label, ok, detail in results:
        lines.append(f"{'✓' if ok else '✗'} {label}"
                     + (f" — {detail}" if detail else ""))
    if log_path and any(not ok for _label, ok, _detail in results):
        lines.append(f"বিস্তারিত লগ: {log_path}")
    return "\n".join(lines)


class VoiceEngine:
    """Streaming dictation: mic -> sherpa-onnx -> partial/final text.

    Callbacks (called from worker threads; the app marshals them to
    the UI thread): on_partial(text), on_final(text),
    on_error(bengali_message), on_notice(bengali_message) for
    non-error stops the user should know about (silence auto-stop),
    on_stopped(reason) where reason is
    'user' | 'cancel' | 'silence' | 'error'.
    """

    def __init__(self, on_partial=None, on_final=None, on_error=None,
                 on_stopped=None, on_notice=None, log_base=None):
        self.on_partial = on_partial or (lambda text: None)
        self.on_final = on_final or (lambda text: None)
        self.on_error = on_error or (lambda msg: None)
        self.on_stopped = on_stopped or (lambda reason: None)
        self.on_notice = on_notice or (lambda msg: None)
        self._log_base = log_base
        self._dropped_chunks = 0
        self._drop_logged = False
        self._mic_status_seen = set()
        self.state = "idle"          # idle | recording | stopping
        self.level = 0.0             # 0..1 mic level for the UI meter
        self.partial = ""
        self._chunks = queue.Queue()
        self._stop_reason = None
        self._thread = None
        self._started_at = 0.0

    @property
    def recording(self):
        return self.state == "recording"

    def toggle(self, folder):
        """Start if idle, stop if recording.  Returns new state."""
        if self.recording:
            self.stop()
        elif self.state == "idle":
            self.start(folder)
        return self.state

    def start(self, folder):
        if self.state != "idle":
            return False
        ok, reason = voice_available(folder=folder, log_failure=True)
        if not ok:
            self.on_error(reason)
            return False
        try:
            validate_model_files(folder)
        except VoiceError as exc:
            log_path = log_voice_error("voice start: model files", exc,
                                       folder=folder, base=self._log_base)
            self.on_error(format_voice_error(str(exc), exc, log_path))
            return False
        self.state = "recording"
        self.partial = ""
        self.level = 0.0
        self._stop_reason = None
        self._started_at = time.time()
        self._chunks = queue.Queue()
        self._thread = threading.Thread(
            target=self._run, args=(folder,), daemon=True,
            name="kolom-voice")
        self._thread.start()
        return True

    def _enqueue_chunk(self, samples):
        """Queue one mic chunk, dropping the oldest when decode lags.

        An unbounded queue turns a slow decode into ever-growing
        latency that looks exactly like "voice stopped working".
        Capping at ~5s keeps dictation near-live; drops are counted
        and logged once per session.
        """
        while self._chunks.qsize() >= MAX_QUEUED_CHUNKS:
            try:
                self._chunks.get_nowait()
            except queue.Empty:
                break
            self._dropped_chunks += 1
            if not self._drop_logged:
                self._drop_logged = True
                log_voice_event(
                    "voice queue full: dropping oldest audio chunks",
                    f"(cap {MAX_QUEUED_CHUNKS})", base=self._log_base)
        self._chunks.put(samples)

    def _on_mic_status(self, status):
        if status not in self._mic_status_seen:
            self._mic_status_seen.add(status)
            log_voice_event("voice mic status:", status,
                            base=self._log_base)

    def stop(self):
        """Finish the current segment, insert it, then stop."""
        if self.recording:
            self.state = "stopping"
            self._stop_reason = "user"
            self._chunks.put(None)

    def cancel(self):
        """Discard the current partial and stop (Esc)."""
        if self.recording:
            self.state = "stopping"
            self._stop_reason = "cancel"
            self._chunks.put(None)

    # -- worker ---------------------------------------------------------------
    def _run(self, folder):
        reason = "user"
        try:
            reason = self._dictate(folder)
        except VoiceError as exc:
            reason = "error"
            log_path = log_voice_error("voice dictation failed", exc,
                                       folder=folder, base=self._log_base)
            self.on_error(format_voice_error(str(exc), exc, log_path))
        except Exception as exc:
            # Never swallow this again: the old generic popup hid the
            # real recognizer/decode failure from both user and dev.
            reason = "error"
            log_path = log_voice_error("voice dictation failed", exc,
                                       folder=folder, base=self._log_base)
            self.on_error(format_voice_error(
                "ভয়েস টাইপিং চালু করা যায়নি।", exc, log_path))
        finally:
            self.state = "idle"
            self.level = 0.0
            self.partial = ""
            final_reason = self._stop_reason or reason
            log_voice_event(
                "voice session stopped", f"reason={final_reason} "
                f"dropped_chunks={self._dropped_chunks}",
                base=self._log_base)
            if final_reason == "silence":
                # Never stop silently: tell the user why and how to
                # resume, then close the pill via on_stopped.
                self.on_notice(SILENCE_NOTICE_BN)
            self.on_stopped(final_reason)

    def _dictate(self, folder):
        np, sherpa_onnx, sd = _load_voice_deps()

        recognizer = create_recognizer(folder, sherpa_onnx)
        stream = recognizer.create_stream()
        self._dropped_chunks = 0
        self._drop_logged = False
        self._mic_status_seen = set()
        segments = 0
        log_voice_event("voice session started", base=self._log_base)

        def emit_final(text):
            nonlocal segments
            segments += 1
            log_voice_event("voice final segment",
                            f"#{segments} chars={len(text)}",
                            base=self._log_base)
            self.on_final(text)

        def on_samples(samples):
            if len(samples):
                rms = float(np.sqrt(np.mean(np.square(samples))))
                self.level = max(0.0, min(1.0, rms * 6.0))
            self._enqueue_chunk(samples)

        mic, _mic_info = open_microphone(
            sd, on_samples, np, on_status=self._on_mic_status)

        last_speech = time.time()
        last_partial = ""
        try:
            while True:
                try:
                    chunk = self._chunks.get(timeout=0.25)
                except queue.Empty:
                    chunk = _TICK
                if chunk is None:            # stop / cancel requested
                    break
                if chunk is _TICK:
                    if time.time() - last_speech > AUTO_STOP_SILENCE:
                        self._stop_reason = "silence"
                        break
                    continue
                if self.level > SPEECH_LEVEL_THRESHOLD:
                    last_speech = time.time()
                elif time.time() - last_speech > AUTO_STOP_SILENCE:
                    # Mic chunks keep flowing during silence, so the
                    # _TICK branch alone would never fire; check here
                    # too or auto-stop is dead code.
                    self._stop_reason = "silence"
                    break
                stream.accept_waveform(SAMPLE_RATE, chunk)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
                text = _result_text(recognizer, stream)
                if text.strip():
                    # Any live result counts as speech, not only a
                    # changed partial: a steady partial on a quiet mic
                    # must not false-trigger the silence stop.
                    last_speech = time.time()
                if text != last_partial:
                    last_partial = text
                    self.partial = text
                    self.on_partial(text)
                if recognizer.is_endpoint(stream):
                    if text.strip():
                        emit_final(text.strip())
                    # Fresh stream per segment: reset() on some
                    # sherpa streaming models degrades/stops emitting
                    # after a few endpoints ("works a while, then
                    # stops").  Recreate, with reset as fallback.
                    try:
                        stream = recognizer.create_stream()
                    except Exception:
                        recognizer.reset(stream)
                    last_partial = ""
                    self.partial = ""
                    self.on_partial("")
                    last_speech = time.time()
        finally:
            try:
                mic.stop()
                mic.close()
            except Exception:
                pass

        if self._stop_reason != "cancel":
            # Flush: a little trailing silence so the last words land.
            stream.accept_waveform(
                SAMPLE_RATE, np.zeros(SAMPLE_RATE // 2, dtype=np.float32))
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            text = _result_text(recognizer, stream).strip()
            if text:
                emit_final(text)
        return self._stop_reason or "user"

def _result_text(recognizer, stream):
    result = recognizer.get_result(stream)
    if isinstance(result, str):
        return result
    return getattr(result, "text", "") or ""

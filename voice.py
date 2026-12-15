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

import hashlib
import os
import queue
import re
import shutil
import tarfile
import threading
import time
import urllib.request

MODEL_NAME = "sherpa-onnx-streaming-zipformer-bn-vosk-2026-02-09"
MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
             f"asr-models/{MODEL_NAME}.tar.bz2")
# Pinned after downloading the archive ourselves (2026-12-15):
# 87,289,525 bytes, encoder/decoder/joiner/tokens + test_wavs inside.
MODEL_SHA256 = "1bc89d81ee33ba7ddef8454736aeeb55e3cc1593274272485c6da342202b4b18"
MODEL_SIZE_BYTES = 87289525
MODEL_FILES = ("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")
SAMPLE_RATE = 16000
AUTO_STOP_SILENCE = 30.0    # seconds of silence -> stop listening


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
    open_url = opener or (lambda u: urllib.request.urlopen(u, timeout=60))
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
        raise VoiceError("মডেল ডাউনলোড হয়নি। ইন্টারনেট সংযোগ দেখে "
                         "আবার চেষ্টা করুন।") from exc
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
_COMMAND_RE = re.compile(
    r"(?<!\S)(" + "|".join(re.escape(p) for p, _ in VOICE_COMMANDS) + r")(?!\S)")
_COMMAND_MAP = dict(VOICE_COMMANDS)


def apply_voice_commands(text):
    """Replace spoken command words with punctuation, tidying the
    spaces around them: 'আমি ভালো আছি দাঁড়ি' -> 'আমি ভালো আছি।'"""
    text = _COMMAND_RE.sub(lambda m: _COMMAND_MAP[m.group(1)], text or "")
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

def voice_available():
    """(True, '') if sherpa/sounddevice/numpy import, else
    (False, Bengali reason).  Never raises."""
    try:
        import numpy  # noqa: F401
        import sherpa_onnx  # noqa: F401
        import sounddevice  # noqa: F401
    except Exception:
        return False, ("ভয়েস টাইপিং এই PC-তে চালু করা যায়নি "
                       "(দরকারি অংশ লোড হয়নি)। কিবোর্ডের বাকি সব "
                       "আগের মতোই চলবে।")
    return True, ""


class VoiceEngine:
    """Streaming dictation: mic -> sherpa-onnx -> partial/final text.

    Callbacks (called from worker threads; the app marshals them to
    the UI thread): on_partial(text), on_final(text),
    on_error(bengali_message), on_stopped(reason) where reason is
    'user' | 'cancel' | 'silence' | 'error'.
    """

    def __init__(self, on_partial=None, on_final=None, on_error=None,
                 on_stopped=None):
        self.on_partial = on_partial or (lambda text: None)
        self.on_final = on_final or (lambda text: None)
        self.on_error = on_error or (lambda msg: None)
        self.on_stopped = on_stopped or (lambda reason: None)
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
        ok, reason = voice_available()
        if not ok:
            self.on_error(reason)
            return False
        if not all(os.path.isfile(os.path.join(folder, name))
                   for name in MODEL_FILES):
            self.on_error("ভয়েস মডেল পাওয়া যায়নি। সেটিংস থেকে "
                          "আবার ডাউনলোড করুন।")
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
            self.on_error(str(exc))
        except Exception:
            reason = "error"
            self.on_error("ভয়েস টাইপিংয়ে সমস্যা হয়েছে। মাইক্রোফোন "
                          "ঠিকমতো লাগানো আছে কিনা দেখুন।")
        finally:
            self.state = "idle"
            self.level = 0.0
            self.partial = ""
            self.on_stopped(self._stop_reason or reason)

    def _dictate(self, folder):
        import numpy as np
        import sherpa_onnx
        import sounddevice as sd

        recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            encoder=os.path.join(folder, "encoder.onnx"),
            decoder=os.path.join(folder, "decoder.onnx"),
            joiner=os.path.join(folder, "joiner.onnx"),
            tokens=os.path.join(folder, "tokens.txt"),
            num_threads=2, sample_rate=SAMPLE_RATE, feature_dim=80,
            enable_endpoint_detection=True,
            # Tuned on the model's test wav: 2.4/1.0 fired ~2.2s after
            # speech ended; 1.4/0.7 lands the segment in about a second.
            rule1_min_trailing_silence=1.4,
            rule2_min_trailing_silence=0.7,
            rule3_min_utterance_length=20)
        stream = recognizer.create_stream()

        def audio_callback(indata, frames, time_info, status):
            samples = indata[:, 0].copy()
            if len(samples):
                rms = float(np.sqrt(np.mean(np.square(samples))))
                self.level = max(0.0, min(1.0, rms * 6.0))
            self._chunks.put(samples)

        try:
            mic = sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                 dtype="float32", blocksize=1600,
                                 callback=audio_callback)
            mic.start()
        except Exception as exc:
            raise VoiceError(
                "মাইক্রোফোন চালু করা যায়নি। Windows Settings → Privacy → "
                "Microphone-এ অনুমতি আছে কিনা, আর মাইক লাগানো আছে "
                "কিনা দেখুন।") from exc

        last_speech = time.time()
        last_partial = ""
        try:
            while True:
                try:
                    chunk = self._chunks.get(timeout=0.25)
                except queue.Empty:
                    chunk = "tick"
                if chunk is None:            # stop / cancel requested
                    break
                if chunk == "tick":
                    if time.time() - last_speech > AUTO_STOP_SILENCE:
                        self._stop_reason = "silence"
                        break
                    continue
                if self.level > 0.08:
                    last_speech = time.time()
                stream.accept_waveform(SAMPLE_RATE, chunk)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
                text = _result_text(recognizer, stream)
                if text != last_partial:
                    last_partial = text
                    self.partial = text
                    if text:
                        last_speech = time.time()
                    self.on_partial(text)
                if recognizer.is_endpoint(stream):
                    if text.strip():
                        self.on_final(text.strip())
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
                self.on_final(text)
        return self._stop_reason or "user"


def _result_text(recognizer, stream):
    result = recognizer.get_result(stream)
    if isinstance(result, str):
        return result
    return getattr(result, "text", "") or ""

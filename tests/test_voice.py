"""Voice typing unit tests (v1.6.0) -- fakes only, no mic/model."""
import hashlib
import io
import os
import sys
import tarfile
import tempfile
import time
import types
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:  # CI runs tests before deps in some setups
    np = None

import voice
from controller import KeyboardController, VK_ESCAPE
from converter import unicode_to_bijoy


class VoiceCommandTests(unittest.TestCase):
    def test_dari(self):
        self.assertEqual(voice.apply_voice_commands("আমি ভালো আছি দাঁড়ি"),
                         "আমি ভালো আছি।")

    def test_comma_and_question(self):
        self.assertEqual(voice.apply_voice_commands("হ্যালো কমা কেমন আছো"),
                         "হ্যালো, কেমন আছো")
        self.assertEqual(voice.apply_voice_commands("কেমন আছো প্রশ্ন চিহ্ন"),
                         "কেমন আছো?")
        self.assertEqual(
            voice.apply_voice_commands("কেমন আছো প্রশ্নবোধক চিহ্ন"),
            "কেমন আছো?")

    def test_newline_and_paragraph(self):
        self.assertEqual(voice.apply_voice_commands("প্রথম নতুন লাইন দ্বিতীয়"),
                         "প্রথম\nদ্বিতীয়")
        self.assertEqual(
            voice.apply_voice_commands("প্রথম নতুন অনুচ্ছেদ দ্বিতীয়"),
            "প্রথম\n\nদ্বিতীয়")

    def test_dari_spelling_variants(self):
        for spoken in ("দাড়ি", "দাঁড়ি", "দাড়ী", "দাঁড়ী", "দারি"):
            self.assertEqual(
                voice.apply_voice_commands(f"আমি ভালো আছি {spoken}"),
                "আমি ভালো আছি।", spoken)

    def test_question_mark_variants(self):
        for spoken in ("প্রশ্নচিহ্ন", "প্রশ্ন চিহ্ন", "প্রশ্ন চিন্হ",
                       "প্রশ্ন চিন্ন", "প্রশ্ন চিহ্ণ", "প্রশ্নবোধক"):
            self.assertEqual(
                voice.apply_voice_commands(f"কেমন আছো {spoken}"),
                "কেমন আছো?", spoken)

    def test_plain_word_proshno_is_not_a_command(self):
        self.assertEqual(voice.apply_voice_commands("আমার একটি প্রশ্ন আছে"),
                         "আমার একটি প্রশ্ন আছে")

    def test_command_word_inside_word_untouched(self):
        # কমা inside a longer word must not become punctuation.
        self.assertEqual(voice.apply_voice_commands("কমাল"), "কমাল")


class SegmentFormatterTests(unittest.TestCase):
    def test_spacing_across_segments(self):
        fmt = voice.SegmentFormatter()
        self.assertEqual(fmt.format("আমার"), "আমার")
        self.assertEqual(fmt.format("নাম"), " নাম")
        self.assertEqual(fmt.format("ইহসান দাঁড়ি"), " ইহসান।")
        self.assertEqual(fmt.format("সে"), " সে")

    def test_punctuation_only_segment(self):
        fmt = voice.SegmentFormatter()
        self.assertEqual(fmt.format("আমি ভালো আছি"), "আমি ভালো আছি")
        self.assertEqual(fmt.format("দাঁড়ি"), "।")
        self.assertEqual(fmt.format("ধন্যবাদ"), " ধন্যবাদ")

    def test_newline_segment(self):
        fmt = voice.SegmentFormatter()
        self.assertEqual(fmt.format("প্রথম লাইন"), "প্রথম লাইন")
        self.assertEqual(fmt.format("নতুন লাইন"), "\n")
        self.assertEqual(fmt.format("দ্বিতীয়"), "দ্বিতীয়")

    def test_empty_segment(self):
        fmt = voice.SegmentFormatter()
        self.assertEqual(fmt.format(""), "")
        self.assertEqual(fmt.format("আমার"), "আমার")


class EncodeForModeTests(unittest.TestCase):
    def test_unicode_modes_passthrough(self):
        for mode in ("bijoy_unicode", "probhat", "phonetic", "english"):
            self.assertEqual(voice.encode_for_mode("আমার নাম।", mode),
                             "আমার নাম।")

    def test_ansi_mode_converts(self):
        self.assertEqual(voice.encode_for_mode("আমার নাম।", "bijoy_ansi"),
                         unicode_to_bijoy("আমার নাম।"))
        self.assertEqual(voice.encode_for_mode("আমার", "bijoy_ansi"),
                         "Avgvi")


class ModelFileTests(unittest.TestCase):
    def _make_archive(self, folder, extra=None):
        archive = os.path.join(folder, "model.tar.bz2")
        with tarfile.open(archive, "w:bz2") as tar:
            for name in voice.MODEL_FILES:
                data = b"fake-" + name.encode()
                info = tarfile.TarInfo(f"{voice.MODEL_NAME}/{name}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            for name, data in (extra or {}).items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        with open(archive, "rb") as fh:
            payload = fh.read()
        return payload, hashlib.sha256(payload).hexdigest()

    def test_model_paths_and_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(voice.model_ready(tmp))
            folder = voice.model_dir(tmp)
            os.makedirs(folder)
            for name in voice.MODEL_FILES:
                with open(os.path.join(folder, name), "wb") as fh:
                    fh.write(b"x")
            self.assertTrue(voice.model_ready(tmp))
            voice.delete_model(tmp)
            self.assertFalse(voice.model_ready(tmp))

    def test_verify_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.bin")
            with open(path, "wb") as fh:
                fh.write(b"hello")
            good = hashlib.sha256(b"hello").hexdigest()
            self.assertTrue(voice.verify_archive(path, good))
            self.assertFalse(voice.verify_archive(path, "0" * 64))
            self.assertFalse(voice.verify_archive(path + ".nope", good))

    def test_download_with_fake_opener(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload, digest = self._make_archive(tmp)
            seen = []

            class FakeResponse(io.BytesIO):
                headers = {"Content-Length": str(len(payload))}

            result = voice.download_model(
                base=tmp, expected_sha=digest,
                opener=lambda url: FakeResponse(payload),
                progress=seen.append)
            self.assertEqual(result, voice.model_dir(tmp))
            self.assertTrue(voice.model_ready(tmp))
            self.assertEqual(seen[-1], 100)
            # Archive is cleaned up after extraction.
            self.assertFalse(os.path.exists(os.path.join(
                voice.models_root(tmp), voice.MODEL_NAME + ".tar.bz2")))

    def test_download_hash_mismatch_installs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload, _digest = self._make_archive(tmp)

            class FakeResponse(io.BytesIO):
                headers = {"Content-Length": str(len(payload))}

            with self.assertRaises(voice.VoiceError):
                voice.download_model(
                    base=tmp, expected_sha="0" * 64,
                    opener=lambda url: FakeResponse(payload))
            self.assertFalse(voice.model_ready(tmp))

    def test_safe_extract_refuses_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = os.path.join(tmp, "evil.tar.bz2")
            with tarfile.open(archive, "w:bz2") as tar:
                data = b"evil"
                info = tarfile.TarInfo("../evil.txt")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            with self.assertRaises(voice.VoiceError):
                voice.safe_extract_tar_bz2(archive, os.path.join(tmp, "out"))
            self.assertFalse(os.path.exists(os.path.join(tmp, "evil.txt")))

    def test_pinned_model_constants(self):
        self.assertTrue(voice.MODEL_URL.startswith("https://github.com/"))
        self.assertEqual(len(voice.MODEL_SHA256), 64)
        int(voice.MODEL_SHA256, 16)   # hex
        self.assertGreater(voice.MODEL_SIZE_BYTES, 80 * 1024 * 1024)


class VoiceStateTests(unittest.TestCase):
    def test_engine_idle_and_missing_model(self):
        errors = []
        engine = voice.VoiceEngine(on_error=errors.append)
        self.assertEqual(engine.state, "idle")
        self.assertFalse(engine.recording)
        # Missing model folder: error notice, stays idle, no crash.
        # (On machines without sherpa/sounddevice the deps error fires
        # first -- either way it must not start.)
        self.assertFalse(engine.start("/nonexistent/model"))
        self.assertEqual(engine.state, "idle")
        self.assertTrue(errors)

    def test_stop_cancel_when_idle_are_noops(self):
        engine = voice.VoiceEngine()
        engine.stop()
        engine.cancel()
        self.assertEqual(engine.state, "idle")

    def test_availability_never_raises(self):
        ok, reason = voice.voice_available()
        self.assertIsInstance(ok, bool)
        if not ok:
            self.assertTrue(reason)


class ControllerVoiceKeyTests(unittest.TestCase):
    def test_ctrl_alt_v_toggles_in_every_mode(self):
        for mode in ("english", "bijoy_unicode", "bijoy_ansi"):
            controller = KeyboardController(mode)
            decision = controller.handle_key(ord("V"), ctrl=True, alt=True)
            self.assertTrue(decision["suppress"])
            self.assertTrue(decision["voice_toggle"])
            self.assertFalse(decision["voice_cancel"])

    def test_esc_cancels_only_while_recording(self):
        controller = KeyboardController("bijoy_unicode")
        decision = controller.handle_key(VK_ESCAPE)
        self.assertFalse(decision["voice_cancel"])
        controller.voice_recording = True
        decision = controller.handle_key(VK_ESCAPE)
        self.assertTrue(decision["suppress"])
        self.assertTrue(decision["voice_cancel"])


def _write_model_files(folder):
    os.makedirs(folder, exist_ok=True)
    for name in voice.MODEL_FILES:
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(b"fake-" + name.encode())
    return folder


class VoiceDiagnosticsTests(unittest.TestCase):
    def test_log_writes_traceback_and_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))
            try:
                raise RuntimeError("recognizer exploded")
            except RuntimeError as exc:
                path = voice.log_voice_error(
                    "voice dictation failed", exc, folder=folder, base=tmp)
            self.assertEqual(path, os.path.join(tmp, "voice.log"))
            with open(path, encoding="utf-8") as fh:
                log = fh.read()
            self.assertIn("RuntimeError: recognizer exploded", log)
            self.assertIn("traceback:", log)
            self.assertIn("model folder:", log)
            self.assertIn("encoder.onnx:", log)
            self.assertIn("default input device", log)

    def test_popup_includes_detail_and_log_path(self):
        exc = voice.VoiceError("ভয়েস মডেল লোড করা যায়নি।")
        exc.__cause__ = RuntimeError("onnx load failed")
        message = voice.format_voice_error(
            str(exc), exc, r"C:\Users\test\AppData\KolomKeyboard\voice.log")
        self.assertIn("ভয়েস মডেল লোড করা যায়নি", message)
        self.assertIn("RuntimeError: onnx load failed", message)
        self.assertIn("voice.log", message)

    def test_engine_run_never_generic_only(self):
        errors = []
        engine = voice.VoiceEngine(on_error=errors.append)
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))
            engine._dictate = mock.Mock(
                side_effect=ValueError("decode blew up"))
            with mock.patch.object(voice, "app_data_dir", return_value=tmp):
                engine._run(folder)
            self.assertEqual(engine.state, "idle")
            self.assertIn("ValueError: decode blew up", errors[0])
            self.assertIn("voice.log", errors[0])
            self.assertNotIn("মাইক্রোফোন ঠিকমতো", errors[0])
            with open(os.path.join(tmp, "voice.log"), encoding="utf-8") as fh:
                self.assertIn("ValueError: decode blew up", fh.read())

    def test_model_problems_are_specific(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(tmp)
            open(os.path.join(folder, "joiner.onnx"), "wb").close()
            os.remove(os.path.join(folder, "tokens.txt"))
            problems = voice.model_file_problems(folder)
            self.assertTrue(any("joiner.onnx" in p and "0 byte" in p
                                for p in problems))
            self.assertTrue(any("tokens.txt" in p for p in problems))
            with self.assertRaises(voice.VoiceError):
                voice.validate_model_files(folder)


class RecognizerRobustnessTests(unittest.TestCase):
    def test_non_ascii_model_path_copied_to_ascii_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = _write_model_files(os.path.join(tmp, "বাংলা-মডেল"))
            self.assertFalse(voice.is_ascii_path(source))
            dest = voice.ensure_ascii_model_dir(
                source, roots=[os.path.join(tmp, "cache")])
            self.assertTrue(voice.is_ascii_path(dest))
            self.assertTrue(all(
                os.path.getsize(os.path.join(dest, name)) > 0
                for name in voice.MODEL_FILES))

    def test_recognizer_gets_cpu_and_greedy_when_supported(self):
        seen = {}

        class FakeRecognizer:
            @staticmethod
            def from_transducer(encoder, decoder, joiner, tokens,
                                provider=None, decoding_method=None,
                                **kwargs):
                seen.update(provider=provider,
                            decoding_method=decoding_method,
                            encoder=encoder, kwargs=kwargs)
                return object()

        fake = types.SimpleNamespace(OnlineRecognizer=FakeRecognizer)
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))
            voice.create_recognizer(folder, fake)
        self.assertEqual(seen["provider"], "cpu")
        self.assertEqual(seen["decoding_method"], "greedy_search")
        self.assertTrue(seen["encoder"].endswith("encoder.onnx"))

    def test_recognizer_retries_without_unsupported_optional_kwargs(self):
        calls = []

        class FakeRecognizer:
            @staticmethod
            def from_transducer(**kwargs):
                calls.append(kwargs)
                if "provider" in kwargs:
                    raise TypeError("got an unexpected keyword argument")
                return object()

        fake = types.SimpleNamespace(OnlineRecognizer=FakeRecognizer)
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))
            voice.create_recognizer(folder, fake)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("provider", calls[1])


@unittest.skipUnless(np is not None, 'numpy not installed')
class MicrophoneFallbackTests(unittest.TestCase):
    def test_resample_and_downmix_math(self):
        stereo = np.column_stack([
            np.linspace(0, 1, 4800, dtype=np.float32),
            np.linspace(1, 0, 4800, dtype=np.float32)])
        mono = voice.convert_audio_chunk(stereo, 48000, np)
        self.assertEqual(len(mono), 1600)
        self.assertTrue(np.allclose(mono, 0.5, atol=0.01))
        same = voice.convert_audio_chunk(
            np.ones((160, 1), dtype=np.float32), 16000, np)
        self.assertEqual(len(same), 160)

    def test_default_none_picks_first_and_native_format_retries(self):
        attempts = []
        callbacks = []

        class FakeStream:
            def __init__(self, **kwargs):
                attempts.append(kwargs)
                callbacks.append(kwargs["callback"])
                if kwargs["samplerate"] == 16000:
                    raise RuntimeError("invalid sample rate")
            def start(self):
                pass
            def stop(self):
                pass
            def close(self):
                pass

        fake_sd = types.SimpleNamespace(
            default=types.SimpleNamespace(device=(-1, -1)),
            query_devices=lambda: [
                {"name": "Speakers", "max_input_channels": 0,
                 "default_samplerate": 48000},
                {"name": "USB Mic", "max_input_channels": 2,
                 "default_samplerate": 48000}],
            InputStream=FakeStream)
        index, device = voice.choose_input_device(fake_sd)
        self.assertEqual(index, 1)
        self.assertEqual(device["name"], "USB Mic")

        received = []
        stream, info = voice.open_microphone(
            fake_sd, received.append, np)
        self.assertEqual(info, {"device": 1, "samplerate": 48000,
                                "channels": 2})
        self.assertEqual(attempts[0]["samplerate"], 16000)
        callbacks[-1](np.ones((4800, 2), dtype=np.float32),
                      4800, None, None)
        self.assertEqual(len(received[0]), 1600)
        stream.close()


class VoiceSelfTestTests(unittest.TestCase):
    def _fake_deps(self):
        return (
            np,
            types.SimpleNamespace(__version__="9.9"),
            types.SimpleNamespace(__version__="8.8"))

    def test_self_test_reports_each_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))
            stream = mock.Mock()
            results = voice.run_voice_self_test(
                folder=folder, base=tmp,
                deps_loader=self._fake_deps,
                recognizer_factory=lambda path: types.SimpleNamespace(
                    create_stream=lambda: object()),
                mic_opener=lambda callback: (
                    stream, {"device": 1, "samplerate": 48000,
                             "channels": 2}))
            self.assertEqual([ok for _label, ok, _detail in results],
                             [True, True, True, True])
            text = voice.format_self_test_results(results)
            self.assertEqual(text.count("✓"), 4)
            stream.stop.assert_called_once()
            stream.close.assert_called_once()

    def test_self_test_failure_is_logged_with_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))

            def bad_recognizer(path):
                raise RuntimeError("bad onnx graph")

            results = voice.run_voice_self_test(
                folder=folder, base=tmp,
                deps_loader=self._fake_deps,
                recognizer_factory=bad_recognizer,
                mic_opener=lambda callback: (
                    mock.Mock(), {"device": 0, "samplerate": 16000,
                                  "channels": 1}))
            self.assertFalse(results[2][1])
            self.assertIn("bad onnx graph", results[2][2])
            with open(os.path.join(tmp, "voice.log"), encoding="utf-8") as fh:
                self.assertIn("bad onnx graph", fh.read())


@unittest.skipUnless(np is not None, 'numpy not installed')
class DictateRegressionTests(unittest.TestCase):
    def test_numpy_chunk_does_not_compare_to_tick_string(self):
        finals = []
        engine = voice.VoiceEngine(on_final=finals.append)
        engine.state = "recording"

        class FakeStream:
            def accept_waveform(self, rate, samples):
                self.samples = samples

        class FakeRecognizer:
            @staticmethod
            def from_transducer(**kwargs):
                return FakeRecognizer()
            def create_stream(self):
                return FakeStream()
            def is_ready(self, stream):
                return False
            def decode_stream(self, stream):
                pass
            def get_result(self, stream):
                return "আমার"
            def is_endpoint(self, stream):
                return False
            def reset(self, stream):
                pass

        class FakeMic:
            def __init__(self, **kwargs):
                self.callback = kwargs["callback"]
            def start(self):
                self.callback(np.ones((1600, 1), dtype=np.float32),
                              1600, None, None)
                engine._stop_reason = "user"
                engine._chunks.put(None)
            def stop(self):
                pass
            def close(self):
                pass

        fake_sherpa = types.SimpleNamespace(
            OnlineRecognizer=FakeRecognizer, __version__="fake")
        fake_sd = types.SimpleNamespace(
            default=types.SimpleNamespace(device=(0, 0)),
            query_devices=lambda: [{
                "name": "Mic", "max_input_channels": 1,
                "default_samplerate": 16000}],
            InputStream=FakeMic, __version__="fake")
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))
            with mock.patch.dict(sys.modules, {
                    "sherpa_onnx": fake_sherpa,
                    "sounddevice": fake_sd}):
                self.assertEqual(engine._dictate(folder), "user")
        self.assertEqual(finals, ["আমার"])



@unittest.skipUnless(np is not None, 'numpy not installed')
class LongSessionVoiceTests(unittest.TestCase):
    """'Works a while, then stops' regressions (v1.6.3)."""

    def _run_engine(self, engine, recognizer, chunks, stop=True):
        class FakeMic:
            def __init__(self, **kwargs):
                self.callback = kwargs["callback"]
            def start(self):
                for chunk in chunks:
                    self.callback(chunk, len(chunk), None, None)
                if stop:
                    engine._stop_reason = "user"
                    engine._chunks.put(None)
            def stop(self):
                pass
            def close(self):
                pass

        class FakeRecognizerFactory:
            @staticmethod
            def from_transducer(**kwargs):
                return recognizer

        fake_sherpa = types.SimpleNamespace(
            OnlineRecognizer=FakeRecognizerFactory, __version__="fake")
        fake_sd = types.SimpleNamespace(
            default=types.SimpleNamespace(device=(0, 0)),
            query_devices=lambda: [{
                "name": "Mic", "max_input_channels": 1,
                "default_samplerate": 16000}],
            InputStream=FakeMic, __version__="fake")
        with tempfile.TemporaryDirectory() as tmp:
            folder = _write_model_files(os.path.join(tmp, "model"))
            with mock.patch.dict(sys.modules, {
                    "sherpa_onnx": fake_sherpa,
                    "sounddevice": fake_sd}):
                engine._run(folder)

    def _silence_recognizer(self, sleep=0.07):
        class FakeStream:
            def accept_waveform(self, rate, samples):
                time.sleep(sleep)
        class FakeRecognizer:
            def create_stream(self):
                return FakeStream()
            def is_ready(self, stream):
                return False
            def decode_stream(self, stream):
                pass
            def get_result(self, stream):
                return ""
            def is_endpoint(self, stream):
                return False
            def reset(self, stream):
                pass
        return FakeRecognizer()

    def test_auto_stop_is_two_minutes_with_notice(self):
        self.assertEqual(voice.AUTO_STOP_SILENCE, 120.0)
        self.assertLessEqual(voice.SPEECH_LEVEL_THRESHOLD, 0.03)
        notices, stopped = [], []
        with tempfile.TemporaryDirectory() as tmp:
            engine = voice.VoiceEngine(
                on_notice=notices.append, on_stopped=stopped.append,
                log_base=tmp)
            engine.state = "recording"
            zeros = np.zeros((1600, 1), dtype=np.float32)
            with mock.patch.object(voice, "AUTO_STOP_SILENCE", 0.05):
                self._run_engine(engine, self._silence_recognizer(),
                                 [zeros, zeros], stop=False)
            self.assertEqual(stopped, ["silence"])
            self.assertEqual(notices, [voice.SILENCE_NOTICE_BN])
            with open(os.path.join(tmp, "voice.log"),
                      encoding="utf-8") as fh:
                self.assertIn("reason=silence", fh.read())

    def test_quiet_mic_above_new_threshold_does_not_auto_stop(self):
        notices, stopped = [], []
        with tempfile.TemporaryDirectory() as tmp:
            engine = voice.VoiceEngine(
                on_notice=notices.append, on_stopped=stopped.append,
                log_base=tmp)
            engine.state = "recording"
            # rms 0.0083 -> level ~0.05: below old 0.08, above new 0.03
            quiet = np.full((1600, 1), 0.0083, dtype=np.float32)
            with mock.patch.object(voice, "AUTO_STOP_SILENCE", 0.05):
                self._run_engine(engine, self._silence_recognizer(),
                                 [quiet, quiet], stop=True)
            self.assertEqual(stopped, ["user"])
            self.assertEqual(notices, [])

    def test_fresh_stream_per_segment_second_segment_emits(self):
        finals = []
        script = [("আমি", True), ("ভালো", True), ("", False)]

        class FakeStream:
            def __init__(self, text, endpoint):
                self.text = text
                self.endpoint = endpoint
            def accept_waveform(self, rate, samples):
                pass

        class FakeRecognizer:
            def __init__(self):
                self.created = 0
                self.resets = 0
            def create_stream(self):
                text, endpoint = script[min(self.created, 2)]
                self.created += 1
                return FakeStream(text, endpoint)
            def is_ready(self, stream):
                return False
            def decode_stream(self, stream):
                pass
            def get_result(self, stream):
                return stream.text
            def is_endpoint(self, stream):
                return stream.endpoint
            def reset(self, stream):
                self.resets += 1

        recognizer = FakeRecognizer()
        with tempfile.TemporaryDirectory() as tmp:
            engine = voice.VoiceEngine(on_final=finals.append,
                                       log_base=tmp)
            engine.state = "recording"
            loud = np.ones((1600, 1), dtype=np.float32)
            self._run_engine(engine, recognizer, [loud, loud])
            self.assertEqual(finals, ["আমি", "ভালো"])
            self.assertGreaterEqual(recognizer.created, 3)
            self.assertEqual(recognizer.resets, 0)
            with open(os.path.join(tmp, "voice.log"),
                      encoding="utf-8") as fh:
                log = fh.read()
            self.assertIn("voice session started", log)
            self.assertIn("voice final segment #1", log)
            self.assertIn("voice final segment #2", log)
            self.assertIn("reason=user", log)
            self.assertNotIn("আমি", log)  # text never logged

    def test_queue_cap_drops_oldest_and_logs_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = voice.VoiceEngine(log_base=tmp)
            for i in range(voice.MAX_QUEUED_CHUNKS + 25):
                engine._enqueue_chunk(i)
            self.assertEqual(engine._chunks.qsize(),
                             voice.MAX_QUEUED_CHUNKS)
            self.assertEqual(engine._dropped_chunks, 25)
            self.assertEqual(engine._chunks.get_nowait(), 25)
            with open(os.path.join(tmp, "voice.log"),
                      encoding="utf-8") as fh:
                self.assertEqual(fh.read().count("dropping oldest"), 1)

    def test_worker_error_mid_recording_reaches_ui_and_stops(self):
        errors, stopped = [], []

        class FakeStream:
            def accept_waveform(self, rate, samples):
                pass

        class FakeRecognizer:
            def create_stream(self):
                return FakeStream()
            def is_ready(self, stream):
                return True
            def decode_stream(self, stream):
                raise RuntimeError("decode exploded")
            def get_result(self, stream):
                return ""
            def is_endpoint(self, stream):
                return False
            def reset(self, stream):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            engine = voice.VoiceEngine(
                on_error=errors.append, on_stopped=stopped.append,
                log_base=tmp)
            engine.state = "recording"
            loud = np.ones((1600, 1), dtype=np.float32)
            self._run_engine(engine, FakeRecognizer(), [loud],
                             stop=False)
            self.assertEqual(stopped, ["error"])
            self.assertEqual(len(errors), 1)
            self.assertIn("decode exploded", errors[0])
            self.assertEqual(engine.state, "idle")


if __name__ == "__main__":
    unittest.main()

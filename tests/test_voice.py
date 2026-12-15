"""Voice typing unit tests (v1.6.0) -- fakes only, no mic/model."""
import hashlib
import io
import os
import tarfile
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()

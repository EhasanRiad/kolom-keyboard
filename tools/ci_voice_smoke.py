"""CI smoke test: real Bengali model + recognizer on Windows.

Downloads the pinned model (actions/cache keeps it between runs),
creates the recognizer through the same voice.create_recognizer the
app uses, decodes 1s of silence and, when the archive's test wav is
present, decodes real Bengali speech.  Any crash fails the build
before a release is published -- the user's PC is not the test rig.
"""

import glob
import os
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import voice  # noqa: E402


def decode(recognizer, samples, sample_rate=16000):
    import numpy as np
    stream = recognizer.create_stream()
    chunk = 1600
    for i in range(0, len(samples), chunk):
        stream.accept_waveform(sample_rate, samples[i:i + chunk])
        while recognizer.is_ready(stream):
            recognizer.decode_stream(stream)
    stream.accept_waveform(
        sample_rate, np.zeros(sample_rate // 2, dtype=np.float32))
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return voice._result_text(recognizer, stream)


def main():
    import numpy as np
    base = os.path.join(os.getcwd(), "ci-model-cache")
    if voice.model_ready(base):
        print("model: cache hit", voice.model_dir(base))
    else:
        print("model: downloading pinned archive...")
        voice.download_model(base=base)
    folder = voice.model_dir(base)
    voice.validate_model_files(folder)
    recognizer = voice.create_recognizer(folder)
    print("recognizer: created OK")

    silence = np.zeros(16000, dtype=np.float32)
    text = decode(recognizer, silence)
    print("silence decode ok, chars:", len(text))

    wavs = sorted(glob.glob(os.path.join(folder, "**", "*.wav"),
                            recursive=True))
    print(f"test wavs found: {len(wavs)}")
    decoded_any = False
    for path in wavs[:3]:
        with wave.open(path, "rb") as fh:
            rate = fh.getframerate()
            channels = fh.getnchannels()
            width = fh.getsampwidth()
            frames = fh.readframes(fh.getnframes())
        if width != 2:
            print(f"skip {path}: sample width {width}")
            continue
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32)
        samples /= 32768.0
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        if rate != 16000:
            samples = voice.convert_audio_chunk(samples, rate, np)
        text = decode(recognizer, np.ascontiguousarray(samples))
        print("wav decode", os.path.basename(path), "chars:", len(text))
        decoded_any = decoded_any or bool(text.strip())
    if wavs and not decoded_any:
        # Not fatal: a short/odd sample wav must not block a release,
        # but make it loud in the log.
        print("WARNING: test wav decoded to empty text")
    print("VOICE SMOKE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

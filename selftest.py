"""Built-exe smoke test: ``KolomKeyboard.exe --self-test``.

Run by CI on the actual PyInstaller onefile exe before the installer
is built, so missing native DLLs / bundled data fail the build
instead of reaching the user.  Windowed onefile has no console, so
the result is written to %TEMP%/kolom-selftest.txt (and stdout when
available); the exit code is authoritative: 0 = all checks passed.
"""

import os
import sys
import tempfile


def bundle_base():
    return getattr(sys, "_MEIPASS",
                   os.path.dirname(os.path.abspath(__file__)))


def run_self_test(base=None, out_path=None, import_module=None):
    """Return (exit_code, report_text).  Injectable for unit tests."""
    base = base or bundle_base()
    import_module = import_module or __import__
    lines = []
    failures = []

    def check(label, fn):
        try:
            detail = fn()
            lines.append(f"OK   {label}: {detail}")
        except Exception as exc:
            failures.append(label)
            lines.append(f"FAIL {label}: {type(exc).__name__}: {exc}")

    def _version(name):
        module = import_module(name)
        return str(getattr(module, "__version__", "unknown"))

    for name in ("numpy", "sherpa_onnx", "sounddevice", "certifi"):
        check(f"import {name}", lambda n=name: _version(n))

    def _certifi_ca():
        certifi = import_module("certifi")
        path = certifi.where()
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            raise RuntimeError(f"CA bundle missing/empty: {path}")
        import netutil
        netutil.ssl_context()  # must construct without error
        return path
    check("certifi CA bundle + SSL context", _certifi_ca)

    def _words():
        path = os.path.join(base, "words_bn.txt")
        with open(path, encoding="utf-8") as fh:
            count = sum(1 for line in fh if line.strip())
        if count < 1000:
            raise RuntimeError(f"only {count} words in {path}")
        return f"{count} words"
    check("bundled words_bn.txt", _words)

    def _fonts():
        folder = os.path.join(base, "fonts")
        ttfs = [n for n in os.listdir(folder)
                if n.lower().endswith(".ttf")]
        if len(ttfs) < 4:
            raise RuntimeError(f"fonts found: {ttfs}")
        return ", ".join(sorted(ttfs))
    check("bundled Hind Siliguri fonts", _fonts)

    def _custom_seed():
        import json
        path = os.path.join(base, "custom_seed.json")
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        entries = data.get("entries") if isinstance(data, dict) else data
        if not entries:
            raise RuntimeError(f"no seed entries in {path}")
        return f"{len(entries)} seed entries"
    check("bundled custom_seed.json", _custom_seed)

    def _app_version():
        from version import APP_VERSION, GITHUB_REPO
        return f"v{APP_VERSION} repo={GITHUB_REPO}"
    check("app version", _app_version)

    def _engine():
        from engine import CompositionEngine
        comp = CompositionEngine("bijoy_unicode")
        for token in ("g", "f", "m", "f", "v"):
            comp.feed(token)
        text = comp.emitted
        if text != "আমার":
            raise RuntimeError(f"engine render gave {text!r}")
        return text
    check("typing engine", _engine)

    def _status_bridge():
        # v2.1.7: localhost bridge module bundled + payload shape
        import clipboard_guard
        import status_bridge
        clipboard_guard.note_own_write("01823881186")
        assert clipboard_guard.is_own_write("01823881186")
        store = status_bridge.LatestPhoneStore()
        payload = store.publish("01823881186", "BS12263794751517",
                                source="image")
        assert payload["phone"] == "01823881186"
        assert payload["order_id"] == "BS12263794751517"
        assert status_bridge.phone_from_copied_text(
            "নাম্বার ০১৮২৩৮৮১১৮৬") == "01823881186"
        return f"port {status_bridge.PORT}"
    check("status bridge (localhost)", _status_bridge)

    lines.append("SELF-TEST " + ("FAILED: " + ", ".join(failures)
                                 if failures else "PASSED"))
    report = "\n".join(lines) + "\n"
    path = out_path or os.path.join(tempfile.gettempdir(),
                                     "kolom-selftest.txt")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(report)
    except Exception:
        pass
    try:
        if sys.stdout is not None:
            sys.stdout.write(report)
            sys.stdout.flush()
    except Exception:
        pass
    return (1 if failures else 0), report

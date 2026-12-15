"""Kolom Keyboard entry point (PyInstaller target)."""

import sys

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        # CI smoke test of the built exe; must not start the tray app
        # or take the single-instance mutex.
        from selftest import run_self_test
        raise SystemExit(run_self_test()[0])
    from app import main
    raise SystemExit(main())

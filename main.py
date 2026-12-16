"""Kolom Keyboard entry point (PyInstaller target)."""

import sys

if __name__ == "__main__":
    if "--update-helper" in sys.argv:
        # Self-update helper (copy of this exe in %TEMP%): wait for the
        # installed app to exit, silent-install, relaunch.  Must run
        # before the single-instance mutex / any UI.
        import updater
        parsed = updater.parse_helper_args(sys.argv[1:])
        raise SystemExit(updater.run_update_helper(**parsed))
    if "--self-test" in sys.argv:
        # CI smoke test of the built exe; must not start the tray app
        # or take the single-instance mutex.
        from selftest import run_self_test
        raise SystemExit(run_self_test()[0])
    try:
        from app_qt import main          # v2: Qt UI
    except Exception:                    # PySide6 missing -> classic Tk UI
        from app import main
    raise SystemExit(main())

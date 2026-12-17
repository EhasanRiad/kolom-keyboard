"""Production-polish logic for Kolom Keyboard v1.8.0.

Pure Python, no Tk / Win32 imports, so every rule here is unit
tested on Linux: theme palettes (Design B সাদা খাতা + dark),
settings sanitising / export / import, toolbar edge snapping,
per-app mode memory and the crash-restart decision.
"""

import json
import time

# ---------------------------------------------------------------------------
# Themes.  Light is Design B "সাদা খাতা" exactly as chosen by Ehasan
# (warm paper-white, deep green, red dot); dark keeps the same green
# and red on a deep green-charcoal paper.
# ---------------------------------------------------------------------------
THEMES = {
    "light": {
        "INK": "#1F2A24", "GREEN": "#046A4A", "GREEN_DARK": "#065F46",
        "RED": "#DC2626", "BG": "#F7F3EA", "CARD": "#FFFFFF",
        "BORDER": "#E7DFCE", "MUTED": "#7A7568", "SOFT": "#E6F2EC",
        "SOFT_HOVER": "#D8EBDF", "BAR_BG": "#FFFFFF",
        "BAR_BORDER": "#E7DFCE", "BAR_MUTED": "#6B7268",
        "BAR_HOVER": "#F1EAD9", "AMBER_BG": "#FFFBEB",
        "AMBER_BORDER": "#FDE68A", "AMBER_TEXT": "#92400E",
        "SHADOW": "#D8D2C0", "KEYCAP_BG": "#FAF8F2",
        "KEYCAP_BORDER": "#D9D4C5", "SWITCH_OFF": "#D1D5DB",
        "NAV_BG": "#EFE9DA",
    },
    "dark": {
        "INK": "#EDE8DA", "GREEN": "#1FA37A", "GREEN_DARK": "#34C08D",
        "RED": "#F87171", "BG": "#14201B", "CARD": "#1C2B23",
        "BORDER": "#2E4238", "MUTED": "#9AA79B", "SOFT": "#21392E",
        "SOFT_HOVER": "#2A4A3A", "BAR_BG": "#1C2B23",
        "BAR_BORDER": "#2E4238", "BAR_MUTED": "#9AA79B",
        "BAR_HOVER": "#27392F", "AMBER_BG": "#3A2E14",
        "AMBER_BORDER": "#8A6D2F", "AMBER_TEXT": "#FCD34D",
        "SHADOW": "#060B08", "KEYCAP_BG": "#24362C",
        "KEYCAP_BORDER": "#3A5546", "SWITCH_OFF": "#4B5B51",
        "NAV_BG": "#101A15",
    },
}


def theme_palette(name):
    """Palette dict for `name`; unknown names fall back to light."""
    return dict(THEMES.get(name, THEMES["light"]))


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "mode": "bijoy_unicode", "indicator": True,
    "topbar": True, "topbar_x": None, "topbar_y": None,
    "probhat_enabled": False, "phonetic_enabled": False,
    "suggestions_enabled": True, "voice_enabled": True,
    # v2.1.0 আমার নিজের সাজেশন (custom snippets replace dictionary)
    "custom_suggestions_enabled": False,
    # v2.1.4 ছবি থেকে ফোন নাম্বার কপি (clipboard image OCR)
    "phone_ocr_enabled": True,
    # v2.1.7 স্ট্যাটাস স্ক্রিপ্ট সংযোগ (localhost bridge for the
    # Believers order-status userscript; copied text with a
    # phone number also triggers the status search)
    "status_bridge_enabled": True,
    "auto_update": True, "skipped_version": "",
    "last_update_check": 0,
    # v1.8.0 production polish
    "theme": "light", "topbar_opacity": 1.0, "topbar_mini": False,
    "per_app_mode": True, "per_app_modes": {},
    "welcome_seen": False, "crash_restart": True,
}

_BOOL_KEYS = ("indicator", "topbar", "probhat_enabled",
              "phonetic_enabled", "suggestions_enabled",
              "custom_suggestions_enabled", "phone_ocr_enabled",
              "status_bridge_enabled",
              "voice_enabled", "auto_update", "topbar_mini",
              "per_app_mode", "welcome_seen", "crash_restart")


def clamp_opacity(value):
    """Toolbar opacity stays readable: 0.55 .. 1.0."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 1.0
    return max(0.55, min(1.0, value))


def sanitize_settings(data, modes, existed=True):
    """Merge untrusted settings data over the defaults, type-checked.

    `existed` says whether a settings file was already on disk: an
    upgrading user who has no welcome_seen key has clearly used the
    app, so the first-run welcome must not greet them; a brand-new
    install (no file) gets the welcome."""
    out = dict(DEFAULT_SETTINGS)
    out["per_app_modes"] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            if key not in DEFAULT_SETTINGS:
                continue
            if key in _BOOL_KEYS:
                out[key] = bool(value)
            elif key in ("topbar_x", "topbar_y"):
                out[key] = value if isinstance(value, int) else None
            elif key == "topbar_opacity":
                out[key] = clamp_opacity(value)
            elif key == "theme":
                out[key] = value if value in THEMES else "light"
            elif key == "per_app_modes":
                out[key] = sanitize_per_app_modes(value, modes)
            elif key == "last_update_check":
                out[key] = value if isinstance(value, (int, float)) else 0
            elif key in ("mode", "skipped_version"):
                out[key] = value if isinstance(value, str) else out[key]
    if out["mode"] not in modes:
        out["mode"] = "bijoy_unicode"
    if existed and not (isinstance(data, dict) and "welcome_seen" in data):
        out["welcome_seen"] = True
    return out


def export_payload(settings, user_words, app_version):
    """JSON-serialisable settings + learned-words backup."""
    return {
        "app": "Kolom Keyboard",
        "kind": "kolom-settings",
        "version": app_version,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "settings": {k: settings.get(k, v)
                     for k, v in DEFAULT_SETTINGS.items()},
        "user_words": dict(user_words or {}),
    }


def parse_import(text, modes):
    """Parse an exported backup; returns (settings, user_words) or
    raises ValueError with a Bengali reason for the popup."""
    try:
        data = json.loads(text)
    except Exception:
        raise ValueError("ফাইলটি পড়া যায়নি — এটি কলমের এক্সপোর্ট "
                         "ফাইল নয়।")
    if not isinstance(data, dict) or data.get("kind") != "kolom-settings" \
            or not isinstance(data.get("settings"), dict):
        raise ValueError("এটি কলম Keyboard-এর সেটিংস ফাইল নয়।")
    settings = sanitize_settings(data["settings"], modes, existed=True)
    words = {}
    raw_words = data.get("user_words")
    if isinstance(raw_words, dict):
        for word, value in raw_words.items():
            if not isinstance(word, str) or not word.strip():
                continue
            if isinstance(value, dict) and value.get("c", 0) > 0:
                words[word] = {"c": int(value["c"]),
                               "t": float(value.get("t", 0))}
            elif isinstance(value, (int, float)) and value > 0:
                words[word] = {"c": int(value), "t": 0.0}
    return settings, words


def merge_user_words(current, imported):
    """Merge imported learned words in place (engine holds the dict
    reference): keep the higher count, the newer last-used time."""
    for word, value in (imported or {}).items():
        entry = current.get(word)
        if entry is None:
            current[word] = dict(value)
        else:
            entry["c"] = max(entry.get("c", 0), value.get("c", 0))
            entry["t"] = max(entry.get("t", 0), value.get("t", 0))
    return current


# ---------------------------------------------------------------------------
# Toolbar edge snapping
# ---------------------------------------------------------------------------
def snap_position(x, y, width, height, work, threshold=20, margin=8):
    """Snap a dragged toolbar to the work-area edges when close,
    and always clamp it fully inside the work area."""
    left, top, right, bottom = work
    if abs(x - (left + margin)) <= threshold:
        x = left + margin
    elif abs((x + width) - (right - margin)) <= threshold:
        x = right - margin - width
    if abs(y - (top + margin)) <= threshold:
        y = top + margin
    elif abs((y + height) - (bottom - margin)) <= threshold:
        y = bottom - margin - height
    x = max(left, min(x, max(left, right - width)))
    y = max(top, min(y, max(top, bottom - height)))
    return int(x), int(y)


# ---------------------------------------------------------------------------
# Per-app mode memory
# ---------------------------------------------------------------------------
# Foreground processes that must never drive / receive a remembered
# mode: our own app, the shell and Windows overlay surfaces.
IGNORED_EXES = frozenset({
    "kolomkeyboard.exe", "explorer.exe", "searchhost.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "textinputhost.exe", "lockapp.exe", "python.exe", "pythonw.exe",
})


def normalize_exe(name):
    if not name or not isinstance(name, str):
        return ""
    return name.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()


def sanitize_per_app_modes(value, modes):
    out = {}
    if isinstance(value, dict):
        for exe, mode in value.items():
            exe = normalize_exe(exe)
            if exe and exe not in IGNORED_EXES and mode in modes:
                out[exe] = mode
    return out


class PerAppMemory:
    """Remembers the typing mode per foreground application."""

    MAX_APPS = 200

    def __init__(self, modes_map=None):
        self.map = dict(modes_map or {})

    def remember(self, exe, mode, modes):
        exe = normalize_exe(exe)
        if not exe or exe in IGNORED_EXES or mode not in modes:
            return False
        if self.map.get(exe) == mode:
            return False
        self.map[exe] = mode
        while len(self.map) > self.MAX_APPS:
            self.map.pop(next(iter(self.map)))
        return True

    def mode_for(self, exe, enabled_modes):
        """Remembered mode for `exe`, or None when unknown / the
        remembered optional mode is currently disabled."""
        exe = normalize_exe(exe)
        if not exe or exe in IGNORED_EXES:
            return None
        mode = self.map.get(exe)
        return mode if mode in enabled_modes else None

    def forget(self, exe):
        return self.map.pop(normalize_exe(exe), None) is not None


# ---------------------------------------------------------------------------
# Crash auto-restart
# ---------------------------------------------------------------------------
MAX_RESTARTS = 3
RESTART_WINDOW = 600        # seconds


def restart_decision(history, now=None, enabled=True, updating=False):
    """Should a crashed app relaunch itself?

    `history` is the list of previous restart epochs.  Never restart
    during a self-update (the helper relaunches), never when the
    user turned it off, and stop after MAX_RESTARTS inside the
    window so a crash loop cannot spin forever."""
    if not enabled or updating:
        return False
    now = time.time() if now is None else now
    recent = [t for t in (history or []) if now - t < RESTART_WINDOW]
    return len(recent) < MAX_RESTARTS


def prune_restarts(history, now=None):
    now = time.time() if now is None else now
    return [t for t in (history or []) if now - t < RESTART_WINDOW]

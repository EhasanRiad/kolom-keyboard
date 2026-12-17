"""Kolom Keyboard -- Windows tray app (Tkinter UI + pystray tray).

Design B "সাদা খাতা" (v1.3.0, chosen by Ehasan from demos): warm
paper-white, white cards, deep green primary, red dot accent.
Top bar has a mode dropdown (main 3 modes; Probhat/Phonetic opt-in
from settings) and a floating word-suggestion pill while typing.

Threads:
  main thread   Tkinter (hidden root, top bar, indicator, windows)
  hook thread   WH_KEYBOARD_LL / WH_MOUSE_LL (win_hook.HookService)
  worker thread synthesized output queue
  tray thread   pystray icon + Bengali menu
Tray/hook threads talk to the UI through a queue polled with after().
"""

import json
import os
import queue
import sys
import threading
import time
import webbrowser

from version import (APP_NAME, APP_NAME_BN, APP_VERSION, DEVELOPER_NAME,
                     DEVELOPER_URL, GITHUB_REPO)
import clipboard_guard
import polish
import updater
import voice
from engine import MODES, MODE_LABELS_BN, MODE_LETTERS
from controller import KeyboardController, MAIN_MODES, OPTIONAL_MODES
from suggestions import SuggestionEngine, UserWords, load_words

# ---------------------------------------------------------------------------
# Design tokens -- Design B "সাদা খাতা": warm paper, deep green, red dot.
# v1.8.0: tokens live in polish.THEMES (light = Design B exactly,
# dark = same green/red on deep green-charcoal); apply_theme()
# swaps the module globals and the UI surfaces are rebuilt.
# ---------------------------------------------------------------------------
INK = GREEN = GREEN_DARK = RED = BG = CARD = BORDER = MUTED = ""
SOFT = SOFT_HOVER = BAR_BG = BAR_BORDER = BAR_MUTED = BAR_HOVER = ""
AMBER_BG = AMBER_BORDER = AMBER_TEXT = SHADOW = KEYCAP_BG = ""
KEYCAP_BORDER = SWITCH_OFF = NAV_BG = ""
INDIGO = VIOLET = ACCENT = ""   # legacy aliases, set by apply_theme
CURRENT_THEME = "light"


def apply_theme(name):
    """Swap every design token to theme `name` (light/dark)."""
    global CURRENT_THEME, INDIGO, VIOLET, ACCENT
    palette = polish.theme_palette(name)
    globals().update(palette)
    CURRENT_THEME = name if name in polish.THEMES else "light"
    INDIGO = palette["GREEN_DARK"]
    VIOLET = palette["GREEN"]
    ACCENT = palette["GREEN"]
    return CURRENT_THEME


apply_theme("light")

MODE_COLORS = {
    "english": (148, 163, 184),      # gray dot
    "bijoy_unicode": (4, 106, 74),   # deep green
    "bijoy_ansi": (234, 88, 12),     # orange dot
    "probhat": (13, 148, 136),       # teal
    "phonetic": (101, 163, 13),      # lime green
}
TOPBAR_LABELS = {
    "english": "ইংরেজি",
    "bijoy_unicode": "বিজয় ইউনিকোড",
    "bijoy_ansi": "বিজয় ANSI",
    "probhat": "প্রভাত",
    "phonetic": "ফোনেটিক",
}
MODE_SHORTCUTS = {
    "english": "Ctrl+Alt+E",
    "bijoy_unicode": "Ctrl+Alt+U",
    "bijoy_ansi": "Ctrl+Alt+B",
    "probhat": "Ctrl+Alt+P",
    "phonetic": "Ctrl+Alt+F",
}
MODE_DESCS = {
    "english": "সাধারণ ইংরেজি টাইপিং",
    "bijoy_unicode": "বিজয় লেআউট · ইউনিকোড আউটপুট",
    "bijoy_ansi": "বিজয় লেআউট · SutonnyMJ এনকোডিং",
    "probhat": "প্রভাত লেআউট · ইউনিকোড আউটপুট",
    "phonetic": "উচ্চারণে বাংলা · amar = আমার",
}
SHORTCUT_ROWS = (
    ("F12", "ইংরেজি ↔ বাংলা টগল"),
    ("Ctrl+Alt+U", "বিজয় (ইউনিকোড)"),
    ("Ctrl+Alt+B", "বিজয় (ANSI)"),
    ("Ctrl+Alt+E", "ইংরেজি"),
    ("Ctrl+Alt+P / F", "প্রভাত / ফোনেটিক (সেটিংসে চালু থাকলে)"),
    ("Ctrl+Alt+V", "ভয়েস টাইপিং চালু/বন্ধ"),
    ("↑ / ↓", "সাজেশন বাছাই — লেখায় সরাসরি বসবে"),
    ("Enter", "মেসেজ সেন্ড (সাজেশন বসাবে না)"),
    ("Tab / ক্লিক", "সাজেশন বেছে বসাও"),
    ("Esc", "টাইপ করা শব্দে ফেরত / ভয়েস বাতিল"),
)
ANSI_FONT_NOTE = ("নোট: বিজয় (ANSI) মোডে লেখা SutonnyMJ এনকোডিংয়ে ওঠে। "
                  "Word-এ বাংলা দেখতে PC-তে SutonnyMJ ফন্ট ইনস্টল থাকতে হবে "
                  "(ফন্টটি লাইসেন্সের কারণে অ্যাপের সঙ্গে দেওয়া হয়নি)।")
FONT_PREFERENCE = ("Hind Siliguri", "Nirmala UI", "Segoe UI")  # Hind Siliguri is bundled in fonts/


def load_bundled_fonts():
    """Register the bundled Hind Siliguri fonts for this process only
    (no install, no admin) so the UI looks the same on every PC."""
    try:
        import ctypes
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        folder = os.path.join(base, "fonts")
        add = ctypes.windll.gdi32.AddFontResourceExW
        add.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        FR_PRIVATE = 0x10
        count = 0
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith(".ttf"):
                count += add(os.path.join(folder, name), FR_PRIVATE, None)
        return count
    except Exception:
        return 0


def _hex(rgb):
    return "#%02x%02x%02x" % rgb


def _lerp_color(c1, c2, t):
    a = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
    return _hex(tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)))


def settings_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "KolomKeyboard")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "settings.json")


def log_app_error(label, exc):
    """Append traceback to kolom-error.log; return its path ('' if
    logging itself failed).  User-facing failures must never be a
    bare generic popup with the real reason swallowed."""
    import datetime
    import traceback
    try:
        log_path = os.path.join(os.path.dirname(settings_path()),
                                "kolom-error.log")
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {label}: "
                     f"{type(exc).__name__}: {exc}\n")
            fh.write("".join(traceback.format_exception(
                type(exc), exc, exc.__traceback__)))
        return log_path
    except Exception:
        return ""


def detailed_error(summary, exc, log_path=""):
    text = f"{summary}\n\nকারণ: {type(exc).__name__}: {exc}"
    if log_path:
        text += (f"\n\nবিস্তারিত লগ: {log_path}\n"
                 "সমস্যা থাকলে এই লগ ফাইলটি ডেভেলপারকে পাঠান।")
    return text


def load_settings():
    data = None
    existed = False
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        existed = True
    except FileNotFoundError:
        pass
    except Exception as exc:
        existed = True
        log_app_error("settings load failed (defaults used)", exc)
    return polish.sanitize_settings(data, MODES, existed=existed)


def save_settings(settings):
    try:
        with open(settings_path(), "w", encoding="utf-8") as fh:
            json.dump(settings, fh, ensure_ascii=False, indent=2)
    except Exception as exc:
        log_app_error("settings save failed", exc)


def autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            winreg.QueryValueEx(key, APP_NAME)
        return True
    except Exception:
        return False


def set_autostart(enabled):
    try:
        import winreg
        exe = sys.executable
        if getattr(sys, "frozen", False):
            command = f'"{exe}" --background'
        else:
            command = f'"{exe}" "{os.path.abspath(sys.argv[0])}" --background'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception as exc:
        log_app_error("set_autostart failed", exc)
        return False


def tray_image(mode):
    """Design B tray icon: deep-green rounded tile, white mode letter,
    small red dot (the সাদা খাতা accent)."""
    from PIL import Image, ImageDraw, ImageFont
    size = 128
    base = (4, 106, 74)
    light = (6, 95, 70)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    grad = Image.new("RGB", (size, size))
    gdraw = ImageDraw.Draw(grad)
    for y in range(size):
        t = y / (size - 1)
        gdraw.line([(0, y), (size, y)],
                   fill=tuple(round(light[i] + (base[i] - light[i]) * t)
                              for i in range(3)))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [3, 3, size - 4, size - 4], radius=30, fill=255)
    img.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arialbd.ttf", 68)
    except Exception:
        font = ImageFont.load_default()
    draw.text((size / 2 - 4, size / 2 + 2), MODE_LETTERS[mode], font=font,
              fill=(255, 255, 255, 255), anchor="mm")
    draw.ellipse([size - 38, 14, size - 14, 38], fill=(220, 38, 38, 255))
    return img


class KolomApp:
    def __init__(self):
        import tkinter as tk
        import tkinter.font as tkfont
        self.tk = tk
        load_bundled_fonts()   # must run before the Tk root is created
        self.settings = load_settings()
        apply_theme(self.settings.get("theme", "light"))
        self.per_app = polish.PerAppMemory(
            self.settings.get("per_app_modes") or {})
        self._foreground_exe = ""
        self._last_app_exe = ""
        self._updating = False
        self._crash_restarts = [
            float(t) for t in
            os.environ.get("KOLOM_RESTART_HISTORY", "").split(",")
            if t.strip().replace(".", "", 1).isdigit()]
        self.user_words = UserWords.load(os.path.join(
            os.path.dirname(settings_path()), "user_words.json"))
        self.user_words.deferred_save = True   # no disk write per word
        self.suggester = SuggestionEngine(
            load_words(), user_counts=self.user_words.counts)
        self.controller = KeyboardController(
            self.settings["mode"],
            enabled_modes=self._enabled_modes(),
            suggester=self.suggester,
            suggestions_enabled=self.settings.get(
                "suggestions_enabled", True))
        self.events = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        # Crash watchdog (v1.8.0): a Tk callback crash logs and
        # relaunches the app instead of leaving a dead keyboard.
        self.root.report_callback_exception = \
            lambda exc, val, tb: self._handle_crash(val, "UI callback")
        self.root.title(APP_NAME_BN)
        families = set(tkfont.families(self.root))
        self.font_family = next(
            (f for f in FONT_PREFERENCE if f in families), "Segoe UI")
        try:
            self.root.iconbitmap(self._icon_path())
        except Exception:
            pass
        self._windows = {}
        self._indicator = None
        self._indicator_after = None
        self._topbar = None
        self._dropdown_btn = None
        self._mode_dot = None
        self._dropdown = None
        self._suggestion_pill = None
        self._suggestion_rows = []
        # v1.6.9 smooth popup: window built once and reused;
        # state/size/pos tracked so unchanged content never
        # redraws and geometry only changes when it must.
        self._suggestion_shell = None
        self._suggestion_footer = None
        self._suggestion_state = None
        self._suggestion_size = (0, 0)
        self._suggestion_pos = None
        self._suggestion_painted = []
        self._suggestion_packed_count = 0
        self._suggestion_stars = []
        self._suggestion_accents = []
        self._context_menu = None
        self._menu_esc_after = None
        self._topbar_extras = []      # widgets hidden in mini mode
        self._topbar_widgets = []     # all bar widgets (flash/hover)
        self._flash_after = None
        self._settings_page = "general"
        self._last_click = None
        self._busy_until = 0.0         # adaptive event pump
        self._suggestion_anchor = None  # popup x stays put while typing
        self._update_win = None
        self._update_busy = False
        self._topbar_drag = None
        self._mic_btn = None
        self._voice_pill = None
        self._voice_after = None
        self._voice_started = 0.0
        self._voice_formatter = voice.SegmentFormatter()
        self._voice_download_busy = False
        self._voice_download_win = None
        self._voice_test_busy = False
        self._voice_test_result = ""
        self.voice_engine = voice.VoiceEngine(
            on_partial=lambda text: self.events.put(("voice_partial", text)),
            on_final=lambda text: self.events.put(("voice_final", text)),
            on_error=lambda msg: self.events.put(("voice_error", msg)),
            on_notice=lambda msg: self.events.put(("voice_notice", msg)),
            on_stopped=lambda reason: self.events.put(
                ("voice_stopped", reason)))
        self.tray = None
        self.hook = None

    def _enabled_modes(self):
        modes = list(MAIN_MODES)
        if self.settings.get("probhat_enabled"):
            modes.append("probhat")
        if self.settings.get("phonetic_enabled"):
            modes.append("phonetic")
        return modes

    @staticmethod
    def _icon_path():
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(base, "kolom.ico")

    # -- small design helpers --------------------------------------------------
    def _f(self, size, bold=False):
        return (self.font_family, size, "bold") if bold else (self.font_family, size)

    @staticmethod
    def _hover(widget, normal_bg, hover_bg):
        widget.bind("<Enter>", lambda e: widget.configure(bg=hover_bg))
        widget.bind("<Leave>", lambda e: widget.configure(bg=normal_bg))

    def _card(self, parent, padx=16, pady=14, bg=CARD, border=BORDER):
        """White card with a soft 1px border; returns (outer, inner)."""
        outer = self.tk.Frame(parent, bg=border)
        inner = self.tk.Frame(outer, bg=bg, padx=padx, pady=pady)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        return outer, inner

    def _section(self, parent, title, subtitle=None):
        tk = self.tk
        head = tk.Frame(parent, bg=BG)
        head.pack(anchor="w", pady=(20, 2))
        tk.Frame(head, bg=GREEN, width=4, height=16).pack(
            side="left", padx=(0, 8))
        tk.Label(head, text=title, font=self._f(12, True), fg=INK,
                 bg=BG).pack(side="left")
        if subtitle:
            tk.Label(parent, text=subtitle, font=self._f(9), fg=MUTED,
                     bg=BG).pack(anchor="w", pady=(0, 8))

    def _button(self, parent, text, command, primary=False):
        tk = self.tk
        if primary:
            btn = tk.Button(parent, text=text, command=command,
                            font=self._f(10, True), relief="flat", bd=0,
                            padx=20, pady=9, cursor="hand2", takefocus=0,
                            bg=ACCENT, fg="white",
                            activebackground=VIOLET, activeforeground="white")
            self._hover(btn, ACCENT, VIOLET)
        else:
            btn = tk.Button(parent, text=text, command=command,
                            font=self._f(10), relief="flat", bd=0,
                            padx=18, pady=9, cursor="hand2", takefocus=0,
                            bg=SOFT, fg=INDIGO,
                            activebackground=SOFT_HOVER,
                            activeforeground=INDIGO)
            self._hover(btn, SOFT, SOFT_HOVER)
        return btn

    def _dev_link(self, parent, bg, size=10, prefix="ডেভেলপার: ", pack=None):
        """Developer name as a clickable link (no URL text shown)."""
        tk = self.tk
        row = tk.Frame(parent, bg=bg)
        if prefix:
            tk.Label(row, text=prefix, font=self._f(size), fg=MUTED,
                     bg=bg).pack(side="left")
        base = self._f(size, True)
        under = (self.font_family, size, "bold underline")
        name = tk.Label(row, text=DEVELOPER_NAME, font=base, fg=ACCENT,
                        bg=bg, cursor="hand2")
        name.pack(side="left")
        name.bind("<Button-1>", lambda e: webbrowser.open(DEVELOPER_URL))
        name.bind("<Enter>", lambda e: name.configure(font=under, fg=VIOLET))
        name.bind("<Leave>", lambda e: name.configure(font=base, fg=ACCENT))
        return row

    @staticmethod
    def _round_rect(canvas, x1, y1, x2, y2, r, **kw):
        points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
                  x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
                  x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return canvas.create_polygon(points, smooth=True, **kw)

    def _header(self, parent, title, subtitle, height=96):
        """Design B header: warm paper, green logo tile, ink title,
        red dot accent, soft-green version pill."""
        tk = self.tk
        canvas = tk.Canvas(parent, height=height, highlightthickness=0,
                           bd=0, bg=BG)
        canvas.pack(fill="x")

        def draw(event=None):
            w = canvas.winfo_width()
            if w < 50:
                return
            canvas.delete("all")
            canvas.create_rectangle(0, 0, w, height, fill=BG, outline="")
            # green logo tile + white ক
            self._round_rect(canvas, 22, height // 2 - 26, 74,
                             height // 2 + 26, 14, fill=GREEN, outline="")
            canvas.create_text(48, height // 2 + 1, text="ক",
                               font=self._f(24, True), fill="white")
            canvas.create_text(92, height // 2 - 13, text=title, anchor="w",
                               font=self._f(17, True), fill=INK)
            canvas.create_text(92, height // 2 + 15, text=subtitle,
                               anchor="w", font=self._f(10), fill=MUTED)
            # red dot after title block + version pill (top-right)
            label = f"v{APP_VERSION}"
            pw = 14 + len(label) * 8
            self._round_rect(canvas, w - pw - 20, 18, w - 20, 42, 12,
                             fill=SOFT, outline="")
            canvas.create_text(w - 20 - pw / 2, 30, text=label,
                               font=("Consolas", 9, "bold"), fill=GREEN_DARK)
            canvas.create_oval(w - pw - 44, 26, w - pw - 32, 38,
                               fill=RED, outline="")
            canvas.create_line(22, height - 1, w - 22, height - 1,
                               fill=BORDER)

        canvas.bind("<Configure>", draw)
        return canvas

    def _switch_row(self, parent, label, desc, var, command):
        """Label + description on the left, pill switch on the right."""
        tk = self.tk
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=5)
        texts = tk.Frame(row, bg=CARD)
        texts.pack(side="left", fill="x", expand=True)
        tk.Label(texts, text=label, font=self._f(10, True), fg=INK,
                 bg=CARD).pack(anchor="w")
        if desc:
            tk.Label(texts, text=desc, font=self._f(9), fg=MUTED,
                     bg=CARD).pack(anchor="w")
        canvas = tk.Canvas(row, width=46, height=26, bg=CARD,
                           highlightthickness=0, bd=0, cursor="hand2")
        canvas.pack(side="right", padx=(10, 0))

        def draw():
            canvas.delete("all")
            on = bool(var.get())
            self._round_rect(canvas, 1, 2, 45, 24, 11,
                             fill=ACCENT if on else SWITCH_OFF, outline="")
            cx = 34 if on else 12
            canvas.create_oval(cx - 9, 4, cx + 9, 22, fill="white",
                               outline="")

        def toggle(event=None):
            var.set(not var.get())
            draw()
            command()

        canvas.bind("<Button-1>", toggle)
        draw()
        return draw

    def _scrollable(self, win):
        """Returns an inner frame inside a vertically scrolling canvas."""
        tk = self.tk
        canvas = tk.Canvas(win, bg=BG, highlightthickness=0, bd=0)
        scroll = tk.Scrollbar(win, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=BG)
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfigure(window_id, width=e.width))

        def wheel(event):
            canvas.yview_scroll(int(-event.delta / 120) or
                                (-1 if event.delta > 0 else 1), "units")

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))
        return inner

    # -- lifecycle ---------------------------------------------------------
    def run(self):
        from win_hook import HookService
        self.hook = HookService(
            self.controller,
            on_mode_change=lambda mode: self.events.put(("mode", mode)),
            on_error=lambda msg: self.events.put(("error", msg)),
            on_suggestions=lambda words, highlight=0: self.events.put(
                ("suggestions", (words, highlight))),
            on_commit=lambda word: self.events.put(("commit", word)),
            on_mouse_click=lambda x, y: self.events.put(
                ("mouse_click", (x, y))),
            on_voice_toggle=lambda: self.events.put(("voice_toggle", None)),
            on_voice_cancel=lambda: self.events.put(("voice_cancel", None)))
        self.hook.suggestion_bounds = self._suggestion_bounds
        self.hook.voice_bounds = self._voice_bounds
        self.hook.start()
        threading.Thread(target=self._run_tray, daemon=True,
                         name="kolom-tray").start()
        self.root.after(30, self._poll_events)
        self.root.after(20000, self._auto_update_tick)
        self.root.after(1000, self._per_app_tick)
        # Floating top bar (Bijoy Bayanno / Kontho style), shown by default.
        if self.settings.get("topbar", True):
            self.root.after(100, self._show_topbar)
        if not self.settings.get("welcome_seen", True):
            # First run ever: 3-step welcome (v1.8.0).
            self.root.after(400, self._show_welcome)
        elif "--background" not in sys.argv:
            # Manual launch: show settings so the user sees it works.
            self.root.after(300, lambda: self._open_window("settings"))
        try:
            self.root.mainloop()
        except Exception as exc:
            if not self._handle_crash(exc, "main loop"):
                raise

    def _cleanup_before_exit(self):
        """Best-effort shutdown of settings/voice/hook/tray.

        Every step is guarded: during self-update this runs right before
        os._exit(0), and a failure here must never keep the process (and
        therefore KolomKeyboard.exe) alive.
        """
        try:
            save_settings(self.settings)
        except Exception:
            pass
        try:
            self.user_words.flush()
        except Exception:
            pass
        try:
            self.voice_engine.cancel()
        except Exception:
            pass
        try:
            if self.hook:
                self.hook.stop()
        except Exception:
            pass
        try:
            if self.tray:
                self.tray.stop()
        except Exception:
            pass

    def quit(self):
        self._cleanup_before_exit()
        self.root.after(0, self.root.destroy)

    # -- crash watchdog (v1.8.0) ---------------------------------------------
    def _handle_crash(self, exc, label):
        """Log the crash and relaunch the app (max 3 restarts in
        10 minutes, never during a self-update).  True if a fresh
        instance was spawned and this one should exit quietly."""
        log_app_error(f"crash watchdog: {label}", exc)
        history = polish.prune_restarts(self._crash_restarts)
        if not polish.restart_decision(
                history,
                enabled=self.settings.get("crash_restart", True),
                updating=self._updating):
            return False
        try:
            import subprocess
            history.append(time.time())
            env = dict(os.environ)
            env["KOLOM_RESTART_HISTORY"] = ",".join(
                str(t) for t in history)
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--background"]
            else:
                cmd = [sys.executable,
                       os.path.abspath(sys.argv[0]), "--background"]
            flags = 0
            if sys.platform == "win32":
                flags = (subprocess.DETACHED_PROCESS
                         | subprocess.CREATE_NEW_PROCESS_GROUP
                         | subprocess.CREATE_NO_WINDOW)
            subprocess.Popen(cmd, env=env, creationflags=flags,
                             close_fds=True)
        except Exception as spawn_exc:
            log_app_error("crash watchdog relaunch failed", spawn_exc)
            return False
        self._cleanup_before_exit()
        try:
            self.root.destroy()
        except Exception:
            pass
        return True

    # -- per-app mode memory (v1.8.0) -----------------------------------------
    def _per_app_tick(self):
        """Poll the foreground app; auto-switch to its remembered
        mode.  700 ms is invisible to the user and costs nothing."""
        try:
            if self.settings.get("per_app_mode", True) \
                    and not self.voice_engine.recording:
                from win_hook import foreground_exe_name
                exe = foreground_exe_name()
                if exe and exe not in polish.IGNORED_EXES:
                    self._last_app_exe = exe
                    if exe != self._foreground_exe:
                        self._foreground_exe = exe
                        mode = self.per_app.mode_for(
                            exe, self.controller.enabled_modes)
                        if mode and mode != self.controller.mode:
                            self.controller.set_mode(mode)
                            self._on_mode_changed(mode, remember=False)
                elif exe:
                    self._foreground_exe = exe
        except Exception:
            pass
        self.root.after(1000, self._per_app_tick)

    def _remember_mode_for_app(self, mode):
        if not self.settings.get("per_app_mode", True):
            return
        exe = self._foreground_exe
        if not exe or exe in polish.IGNORED_EXES:
            # Mode changed from our own settings/menu: apply it to
            # the app the user was last typing in.
            exe = self._last_app_exe
        if self.per_app.remember(exe, mode, MODES):
            self.settings["per_app_modes"] = dict(self.per_app.map)
            save_settings(self.settings)

    # -- theme (v1.8.0) ---------------------------------------------------------
    def _set_theme(self, name):
        if name == CURRENT_THEME:
            return
        self.settings["theme"] = name
        save_settings(self.settings)
        apply_theme(name)
        self._rebuild_surfaces(reopen_settings=True)

    def _rebuild_surfaces(self, reopen_settings=False):
        """Destroy every themed surface so it rebuilds with the
        new palette; the top bar comes back if it was visible."""
        self._hide_context_menu()
        self._hide_dropdown()
        for win in list(self._windows.values()):
            try:
                if win is not None and win.winfo_exists():
                    win.destroy()
            except Exception:
                pass
        self._windows = {}
        for attr in ("_indicator", "_dropdown", "_suggestion_pill",
                     "_voice_pill", "_context_menu"):
            win = getattr(self, attr, None)
            try:
                if win is not None and win.winfo_exists():
                    win.destroy()
            except Exception:
                pass
            setattr(self, attr, None)
        self._suggestion_state = None
        self._suggestion_size = (0, 0)
        self._suggestion_pos = None
        self._suggestion_rows = []
        self._suggestion_stars = []
        self._suggestion_accents = []
        self._suggestion_packed_count = 0
        topbar_was = self._topbar is not None \
            and self._topbar.winfo_exists() \
            and self._topbar.winfo_viewable()
        if self._topbar is not None and self._topbar.winfo_exists():
            self._topbar.destroy()
        self._topbar = None
        self._dropdown_btn = None
        self._mode_dot = None
        self._mic_btn = None
        if topbar_was or self.settings.get("topbar", True):
            self._show_topbar()
        self._refresh_tray()
        if reopen_settings:
            self._open_window("settings")

    # -- tray ----------------------------------------------------------------
    def _build_tray_menu(self):
        import pystray
        return pystray.Menu(
            *[pystray.MenuItem(
                MODE_LABELS_BN[mode],
                (lambda m: lambda icon, item: self.events.put(("set_mode", m)))(mode),
                checked=(lambda m: lambda item: self.controller.mode == m)(mode),
                radio=True)
              for mode in self._enabled_modes()],
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "টপ বার দেখাও/লুকাও",
                lambda icon, item: self.events.put(("topbar_toggle", None)),
                checked=lambda item: bool(self.settings.get("topbar", True))),
            pystray.MenuItem(
                "ভয়েস টাইপিং (Ctrl+Alt+V)",
                lambda icon, item: self.events.put(("voice_toggle", None)),
                checked=lambda item: self.voice_engine.recording),
            pystray.MenuItem("লেআউট চার্ট",
                             lambda icon, item: self.events.put(("open", "chart"))),
            pystray.MenuItem("কনভার্টার (ইউনিকোড ↔ বিজয়)",
                             lambda icon, item: self.events.put(("open", "converter"))),
            pystray.MenuItem("সেটিংস",
                             lambda icon, item: self.events.put(("open", "settings"))),
            pystray.MenuItem(
                "আপডেট চেক করুন",
                lambda icon, item: self.events.put(("update_check", True))),
            pystray.MenuItem(
                "Windows চালুর সঙ্গে অটো-স্টার্ট",
                lambda icon, item: self.events.put(("autostart", None)),
                checked=lambda item: autostart_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(f"ডেভেলপার: {DEVELOPER_NAME}",
                             lambda icon, item: webbrowser.open(DEVELOPER_URL)),
            pystray.MenuItem("বের হোন",
                             lambda icon, item: self.events.put(("quit", None))),
        )

    def _run_tray(self):
        try:
            import pystray
            self.tray = pystray.Icon(
                "kolom-keyboard", tray_image(self.controller.mode),
                f"{APP_NAME_BN} — {MODE_LABELS_BN[self.controller.mode]}",
                self._build_tray_menu())
            self.tray.run()
        except Exception as exc:
            log_path = log_app_error("tray icon crashed", exc)
            self.events.put(("error", detailed_error(
                "সিস্টেম ট্রে আইকন চালু হয়নি।", exc, log_path)))

    def _refresh_tray(self):
        if self.tray:
            try:
                self.tray.icon = tray_image(self.controller.mode)
                self.tray.title = (f"{APP_NAME_BN} — "
                                   f"{MODE_LABELS_BN[self.controller.mode]}")
                self.tray.menu = self._build_tray_menu()
                self.tray.update_menu()
            except Exception:
                pass

    # -- UI-thread event pump --------------------------------------------------
    def _poll_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._busy_until = time.monotonic() + 1.5
                if kind == "mode":
                    self._on_mode_changed(payload)
                elif kind == "set_mode":
                    self.controller.set_mode(payload)
                    self._on_mode_changed(payload)
                elif kind == "open":
                    self._open_window(payload)
                elif kind == "autostart":
                    set_autostart(not autostart_enabled())
                    self._refresh_tray()
                elif kind == "topbar_toggle":
                    self._set_topbar_visible(
                        not self.settings.get("topbar", True))
                elif kind == "suggestions":
                    words, highlight = payload \
                        if isinstance(payload, tuple) else (payload, 0)
                    self._show_suggestions(words, highlight)
                elif kind == "commit":
                    self.user_words.learn(payload)
                elif kind == "mouse_click":
                    self._on_mouse_click(*payload)
                elif kind == "voice_toggle":
                    self._toggle_voice()
                elif kind == "voice_cancel":
                    self.voice_engine.cancel()
                elif kind == "voice_partial":
                    self._voice_partial(payload)
                elif kind == "voice_final":
                    self._voice_insert(payload)
                elif kind == "voice_error":
                    # Close the pill first so a mid-recording failure
                    # never leaves a frozen pill behind the popup.
                    self._voice_stopped("error")
                    self._voice_notice(payload)
                elif kind == "voice_notice":
                    self._voice_stopped("silence")
                    self._voice_notice(payload)
                elif kind == "voice_stopped":
                    self._voice_stopped(payload)
                elif kind == "voice_dl_progress":
                    self._voice_download_progress(payload)
                elif kind == "voice_dl_done":
                    self._voice_download_done(payload)
                elif kind == "voice_dl_error":
                    self._voice_download_error(payload)
                elif kind == "voice_test_done":
                    self._voice_test_done(payload)
                elif kind == "update_check":
                    self._start_update_check(manual=payload)
                elif kind == "update_found":
                    self._on_update_found(*payload)
                elif kind == "update_none":
                    self._update_message("আপনি সর্বশেষ সংস্করণেই আছেন "
                                         f"(v{APP_VERSION})।")
                elif kind == "update_error":
                    self._update_message(payload, error=True)
                elif kind == "update_progress":
                    self._update_progress(payload)
                elif kind == "update_ready":
                    if self._install_update(payload):
                        return
                elif kind == "error":
                    from tkinter import messagebox
                    messagebox.showerror(APP_NAME_BN, payload)
                elif kind == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        # Adaptive pump: 16 ms while typing/active, 45 ms when idle
        # (about 3x fewer idle wake-ups than a fixed 30 ms timer).
        delay = 16 if time.monotonic() < self._busy_until else 45
        self.root.after(delay, self._poll_events)

    def _on_mode_changed(self, mode, remember=True):
        self.settings["mode"] = mode
        save_settings(self.settings)
        if remember:
            self._remember_mode_for_app(mode)
        self._hide_dropdown()
        self._hide_context_menu()
        self._show_suggestions([])
        self._refresh_tray()
        self._refresh_topbar()
        self._flash_topbar()
        if self.settings.get("indicator", True):
            self._show_indicator(mode)
        win = self._windows.get("settings")
        if win is not None and win.winfo_exists():
            if hasattr(win, "_mode_var"):
                win._mode_var.set(mode)
            if hasattr(win, "_refresh_mode_cards"):
                win._refresh_mode_cards()

    # -- self-update ------------------------------------------------------------
    def _auto_update_tick(self):
        """Quiet background check at most once a day."""
        try:
            due = time.time() - float(self.settings.get("last_update_check", 0)) \
                > 20 * 3600
            if self.settings.get("auto_update", True) and due \
                    and updater.repo_configured(GITHUB_REPO):
                self._start_update_check(manual=False)
        finally:
            self.root.after(3600 * 1000, self._auto_update_tick)

    def _start_update_check(self, manual):
        if self._update_busy:
            return
        self._update_busy = True
        if not manual:
            self.settings["last_update_check"] = time.time()
            save_settings(self.settings)

        def work():
            try:
                info = updater.fetch_latest(GITHUB_REPO)
                if updater.is_newer(info["version"], APP_VERSION):
                    self.events.put(("update_found", (info, manual)))
                elif manual:
                    self.events.put(("update_none", None))
            except updater.UpdateError as exc:
                if manual:
                    self.events.put(("update_error", str(exc)))
            except Exception as exc:
                log_path = updater.log_update_error(
                    "update check crashed", exc)
                if manual:
                    self.events.put(("update_error", detailed_error(
                        "আপডেট চেক করা যায়নি।", exc, log_path)))
            finally:
                self._update_busy = False

        threading.Thread(target=work, daemon=True, name="kolom-update").start()

    def _update_message(self, text, error=False):
        from tkinter import messagebox
        (messagebox.showwarning if error else messagebox.showinfo)(
            APP_NAME_BN, text)

    def _on_update_found(self, info, manual):
        from tkinter import messagebox
        if not manual and info["version"] == self.settings.get("skipped_version"):
            return
        notes = info["notes"][:500] + ("…" if len(info["notes"]) > 500 else "")
        text = (f"নতুন সংস্করণ v{info['version']} এসেছে "
                f"(আপনার v{APP_VERSION})।\n\n"
                + (notes + "\n\n" if notes else "")
                + "এখনই আপডেট করবেন? অ্যাপ নিজেই বন্ধ হয়ে নতুন সংস্করণে "
                  "আবার চালু হবে; আপনার সেটিংস ও শেখা শব্দ থাকবে।")
        if messagebox.askyesno(APP_NAME_BN, text):
            self._start_download(info)
        elif not manual:
            self.settings["skipped_version"] = info["version"]
            save_settings(self.settings)

    def _start_download(self, info):
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.title(APP_NAME_BN)
        win.configure(bg=BG)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        tk.Label(win, text=f"v{info['version']} ডাউনলোড হচ্ছে…",
                 font=self._f(11, True), fg=INK, bg=BG).pack(
            padx=28, pady=(20, 8))
        bar = tk.Canvas(win, width=300, height=10, bg=BORDER,
                        highlightthickness=0, bd=0)
        bar.pack(padx=28)
        fill = bar.create_rectangle(0, 0, 0, 10, fill=GREEN, outline="")
        pct = tk.Label(win, text="0%", font=self._f(9), fg=MUTED, bg=BG)
        pct.pack(pady=(8, 18))
        win._bar, win._fill, win._pct = bar, fill, pct
        self._update_win = win
        win.update_idletasks()
        x = (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2
        y = (win.winfo_screenheight() - win.winfo_reqheight()) // 3
        win.geometry(f"+{x}+{y}")
        win.protocol("WM_DELETE_WINDOW", lambda: None)

        def work():
            try:
                path = updater.download(
                    info, progress=lambda p: self.events.put(
                        ("update_progress", p)))
                self.events.put(("update_ready", path))
            except updater.UpdateError as exc:
                self.events.put(("update_progress", -1))
                self.events.put(("update_error", str(exc)))
            except Exception as exc:
                log_path = updater.log_update_error(
                    "update download crashed", exc)
                self.events.put(("update_progress", -1))
                self.events.put(("update_error", detailed_error(
                    "আপডেট ব্যর্থ হয়েছে।", exc, log_path)))

        threading.Thread(target=work, daemon=True,
                         name="kolom-download").start()

    def _update_progress(self, percent):
        win = self._update_win
        if win is None or not win.winfo_exists():
            return
        if percent < 0:
            win.destroy()
            self._update_win = None
            return
        win._bar.coords(win._fill, 0, 0, 3 * percent, 10)
        win._pct.configure(text=f"{percent}%")

    def _install_update(self, path):
        if self._update_win is not None and self._update_win.winfo_exists():
            self._update_win.destroy()
            self._update_win = None
        self._updating = True   # crash watchdog must not relaunch
        try:
            # Spawns the detached helper only; the installer itself runs
            # after this process is fully gone (see updater.py).
            updater.launch_installer(path)
        except Exception as exc:
            log_path = updater.log_update_error(
                f"helper spawn failed; staying on v{APP_VERSION}", exc)
            self._update_message(detailed_error(
                "ইনস্টলার চালু করা যায়নি।", exc, log_path), error=True)
            self._updating = False
            return False
        # Hard-exit promptly: a normal Tk quit can leave the PyInstaller
        # onefile parent/child alive and KolomKeyboard.exe locked, which
        # silently aborted the silent install in v1.5.0 -> v1.6.0.  The
        # helper waits for the exe to disappear, installs, relaunches.
        updater.log_update("app hard-exiting for update helper")
        updater.hard_exit(cleanup=self._cleanup_before_exit)
        return True

    # -- floating mode indicator ----------------------------------------------
    def _show_indicator(self, mode):
        tk = self.tk
        if self._indicator is None or not self._indicator.winfo_exists():
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg="#14201B")
            inner = tk.Frame(win, bg="#14201B", padx=16, pady=8)
            inner.pack(fill="both", expand=True, padx=1, pady=1)
            dot = tk.Label(inner, text="●", font=self._f(11), bg="#14201B")
            dot.pack(side="left", padx=(0, 8))
            label = tk.Label(inner, text="", font=self._f(11, True),
                             fg="white", bg="#14201B")
            label.pack(side="left")
            win._dot = dot
            win._label = label
            self._indicator = win
            self._make_no_activate(win)
        win = self._indicator
        win._dot.configure(fg=_hex(MODE_COLORS[mode]))
        win._label.configure(text=MODE_LABELS_BN[mode])
        win.update_idletasks()
        width, height = win.winfo_reqwidth(), win.winfo_reqheight()
        x = win.winfo_screenwidth() - width - 24
        y = win.winfo_screenheight() - height - 64
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        win.lift()
        if self._indicator_after:
            self.root.after_cancel(self._indicator_after)
        self._indicator_after = self.root.after(1300, win.withdraw)

    # -- floating top bar ------------------------------------------------------
    def _set_topbar_visible(self, visible):
        self.settings["topbar"] = bool(visible)
        save_settings(self.settings)
        if visible:
            self._show_topbar()
        elif self._topbar is not None and self._topbar.winfo_exists():
            self._topbar.withdraw()
            self._hide_dropdown()
        self._refresh_tray()
        win = self._windows.get("settings")
        if win is not None and win.winfo_exists():
            if hasattr(win, "_topbar_var"):
                win._topbar_var.set(bool(visible))
            if hasattr(win, "_refresh_switches"):
                win._refresh_switches()

    def _show_topbar(self):
        if self._topbar is None or not self._topbar.winfo_exists():
            self._build_topbar()
        self._refresh_topbar()
        self._topbar.deiconify()
        self._topbar.lift()

    # -- rounded borderless windows (pill shapes) ------------------------------
    _KEY = "#010101"   # transparent colour key (Windows only)

    def _shell(self, win):
        """Make `win` a rounded-shape host: returns (canvas, inner frame).
        Call _finish_shell() after the inner widgets are packed."""
        tk = self.tk
        win.configure(bg=self._KEY)
        try:
            win.attributes("-transparentcolor", self._KEY)
        except Exception:
            win.configure(bg=BORDER)   # non-Windows fallback: square
        canvas = tk.Canvas(win, bg=self._KEY, highlightthickness=0, bd=0)
        canvas.pack()
        inner = tk.Frame(canvas, bg=CARD)
        window_id = canvas.create_window(0, 0, window=inner, anchor="nw")
        return canvas, inner, window_id

    def _finish_shell(self, canvas, inner, window_id, radius, pad_x, pad_y,
                      fill=CARD, border=BORDER):
        inner.update_idletasks()
        width = inner.winfo_reqwidth() + 2 * pad_x
        height = inner.winfo_reqheight() + 2 * pad_y
        canvas.configure(width=width, height=height)
        poly = self._round_rect(canvas, 0, 0, width - 1, height - 1, radius,
                                fill=fill, outline=border, tags="pill")
        canvas.tag_lower(poly)
        canvas.coords(window_id, pad_x, pad_y)
        inner.configure(bg=fill)
        return width, height

    def _icon_font(self):
        """Segoe Fluent Icons / MDL2 give crisp native glyphs on
        Windows 10/11; None -> plain symbol fallback."""
        if getattr(self, "_icon_font_name", "?") == "?":
            self._icon_font_name = None
            try:
                import tkinter.font as tkfont
                have = set(tkfont.families(self.root))
                for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
                    if name in have:
                        self._icon_font_name = name
                        break
            except Exception:
                pass
        return self._icon_font_name

    # -- top bar (compact pill) ----------------------------------------------
    def _build_topbar(self):
        tk = self.tk
        icons = self._icon_font()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        canvas, bar, wid = self._shell(win)
        bar.configure(bg=BAR_BG)
        extras = []          # hidden in mini mode (v1.8.0)
        widgets = [bar]      # flash targets

        logo = tk.Label(bar, text="ক", font=self._f(11, True), fg="white",
                        bg=GREEN, width=3)
        logo.pack(side="left", padx=(0, 6), ipady=0)
        self._logo_chip = logo

        self._mode_dot = tk.Label(bar, text="●", font=self._f(8),
                                  fg=_hex(MODE_COLORS["bijoy_unicode"]),
                                  bg=BAR_BG, cursor="hand2")
        self._mode_dot.pack(side="left", padx=(0, 0))
        self._mode_dot.bind("<Button-1>", lambda e: self._cycle_mode())
        self._dropdown_btn = tk.Button(
            bar, text="", font=self._f(9, True), relief="flat", bd=0,
            padx=6, pady=2, takefocus=0, cursor="hand2", anchor="w",
            bg=BAR_BG, fg=INK, activebackground=BAR_HOVER,
            activeforeground=INK, command=self._cycle_mode)
        self._dropdown_btn.pack(side="left")
        self._hover(self._dropdown_btn, BAR_BG, BAR_HOVER)
        # Small tray-like list icon (v2.1.2): mode label click
        # cycles to the next mode; this opens the mode list.
        self._tray_btn = tk.Button(
            bar, text="\uE8FD" if icons else "▾",
            font=(icons, 9) if icons else ("Segoe UI Symbol", 9),
            relief="flat", bd=0, padx=3, pady=2, takefocus=0,
            cursor="hand2", bg=BAR_BG, fg=BAR_MUTED,
            activebackground=BAR_HOVER, activeforeground=INK,
            command=self._toggle_dropdown)
        self._tray_btn.pack(side="left")
        self._hover(self._tray_btn, BAR_BG, BAR_HOVER)
        widgets += [self._mode_dot, self._dropdown_btn, self._tray_btn]

        keycap = tk.Label(bar, text="F12", font=("Consolas", 8, "bold"),
                          fg=BAR_MUTED, bg=KEYCAP_BG, padx=4,
                          highlightthickness=1,
                          highlightbackground=KEYCAP_BORDER)
        keycap.pack(side="left", padx=(4, 6))
        divider = tk.Frame(bar, bg=BORDER, width=1, height=16)
        divider.pack(side="left", padx=(0, 4))
        extras += [keycap, divider]

        self._mic_btn = tk.Button(
            bar, text="\uE720" if icons else "◉",
            font=(icons, 11) if icons else ("Segoe UI Symbol", 11),
            relief="flat",
            bd=0, padx=5, pady=0, takefocus=0, cursor="hand2", bg=BAR_BG,
            fg=BAR_MUTED, activebackground=BAR_HOVER,
            activeforeground=RED, command=self._toggle_voice)
        self._mic_btn.pack(side="left", padx=1)
        self._mic_btn.bind(
            "<Enter>", lambda e: self._mic_btn.configure(bg=BAR_HOVER))
        self._mic_btn.bind(
            "<Leave>", lambda e: self._refresh_mic_btn())
        extras.append(self._mic_btn)
        widgets.append(self._mic_btn)
        if icons:
            symbols = (("\uE8AB", "converter"), ("\uE765", "chart"),
                       ("\uE713", "settings"))
        else:
            symbols = (("⇄", "converter"), ("⌨", "chart"), ("⚙", "settings"))
        for symbol, action in symbols:
            btn = tk.Button(bar, text=symbol,
                            font=(icons, 10) if icons
                            else ("Segoe UI Symbol", 10),
                            relief="flat", bd=0, padx=5, pady=0,
                            takefocus=0, cursor="hand2", bg=BAR_BG,
                            fg=BAR_MUTED, activebackground=BAR_HOVER,
                            activeforeground=INK,
                            command=(lambda a: lambda: self._open_window(a))(action))
            btn.pack(side="left", padx=1)
            btn.bind("<Enter>", lambda e, b=btn: b.configure(bg=BAR_HOVER, fg=INK))
            btn.bind("<Leave>", lambda e, b=btn: b.configure(bg=BAR_BG, fg=BAR_MUTED))
            extras.append(btn)
            widgets.append(btn)
        hide = tk.Button(bar, text="\uE921" if icons else "—",
                         font=(icons, 9) if icons else self._f(10, True),
                         relief="flat",
                         bd=0, padx=5, pady=0, takefocus=0, cursor="hand2",
                         bg=BAR_BG, fg=BAR_MUTED, activebackground=BAR_HOVER,
                         activeforeground=INK,
                         command=lambda: self._set_topbar_visible(False))
        hide.pack(side="left", padx=1)
        hide.bind("<Enter>", lambda e: hide.configure(bg=BAR_HOVER, fg=INK))
        hide.bind("<Leave>", lambda e: hide.configure(bg=BAR_BG, fg=BAR_MUTED))
        extras.append(hide)
        widgets.append(hide)

        self._topbar_canvas = canvas
        self._topbar_shell = (bar, wid)
        self._topbar = win
        self._topbar_extras = extras
        self._topbar_widgets = widgets
        self._apply_topbar_mini()
        self._topbar_size()
        self._apply_topbar_opacity()

        # Drag by the logo / F12 key / bar background; position
        # remembered and snapped to screen edges on release.
        # Double-click toggles mini mode; right-click opens the
        # custom context menu (v1.8.0) from anywhere on the bar.
        for widget in (canvas, bar, logo, keycap):
            widget.bind("<ButtonPress-1>", self._topbar_drag_start)
            widget.bind("<B1-Motion>", self._topbar_drag_move)
            widget.bind("<ButtonRelease-1>", self._topbar_drag_end)
            widget.bind("<Double-Button-1>",
                        lambda e: self._toggle_topbar_mini())
        for widget in [canvas, bar, logo, keycap, self._mode_dot,
                       self._dropdown_btn, self._tray_btn] + extras:
            widget.bind("<Button-3>", self._show_context_menu)

        win.update_idletasks()
        x, y = self.settings.get("topbar_x"), self.settings.get("topbar_y")
        if not isinstance(x, int) or not isinstance(y, int):
            x = max(0, (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2)
            y = 8
        win.geometry(f"+{x}+{y}")
        # Clicking the bar must never steal focus from Word/Chrome.
        self._make_no_activate(win)

    def _apply_topbar_mini(self):
        """Mini mode: only the logo, mode dot and mode name."""
        mini = bool(self.settings.get("topbar_mini", False))
        for widget in self._topbar_extras:
            try:
                if mini:
                    widget.pack_forget()
                elif not widget.winfo_ismapped():
                    widget.pack(side="left", padx=1)
            except Exception:
                pass

    def _toggle_topbar_mini(self):
        self.settings["topbar_mini"] = not self.settings.get(
            "topbar_mini", False)
        save_settings(self.settings)
        # Rebuild so pack order is exactly as designed.
        was_visible = self._topbar is not None \
            and self._topbar.winfo_exists() \
            and self._topbar.winfo_viewable()
        if self._topbar is not None and self._topbar.winfo_exists():
            self._topbar.destroy()
        self._topbar = None
        if was_visible:
            self._show_topbar()

    def _apply_topbar_opacity(self):
        if self._topbar is not None and self._topbar.winfo_exists():
            try:
                self._topbar.attributes(
                    "-alpha",
                    polish.clamp_opacity(
                        self.settings.get("topbar_opacity", 1.0)))
            except Exception:
                pass

    def _flash_topbar(self):
        """Subtle green flash on mode change, fading back in
        ~6 steps; never blocks typing."""
        if self._topbar is None or not self._topbar.winfo_exists() \
                or not self._topbar.winfo_viewable():
            return
        if self._flash_after:
            try:
                self.root.after_cancel(self._flash_after)
            except Exception:
                pass

        def step(i=0):
            if self._topbar is None or not self._topbar.winfo_exists():
                return
            colour = _lerp_color(SOFT, BAR_BG, i / 6)
            for widget in self._topbar_widgets:
                try:
                    if widget is not self._mic_btn or \
                            not self.voice_engine.recording:
                        widget.configure(bg=colour)
                except Exception:
                    pass
            bar, _wid = self._topbar_shell
            canvas = self._topbar_canvas
            canvas.delete("pill")
            width, height = self._finish_shell(
                canvas, bar, _wid, 18, 6, 4, fill=colour,
                border=BAR_BORDER)
            if i < 6:
                self._flash_after = self.root.after(45, step, i + 1)
            else:
                self._flash_after = None
                self._refresh_topbar()

        step()

    def _topbar_size(self):
        """(Re)draw the pill background to fit the bar's current content."""
        bar, wid = self._topbar_shell
        canvas = self._topbar_canvas
        canvas.delete("pill")
        width, height = self._finish_shell(
            canvas, bar, wid, 18, 6, 4, fill=BAR_BG, border=BAR_BORDER)
        self._topbar.geometry(f"{width}x{height}")

    def _topbar_choose(self, mode):
        self.controller.set_mode(mode)
        self._on_mode_changed(mode)

    def _refresh_topbar(self):
        if self._dropdown_btn is not None:
            try:
                self._mode_dot.configure(
                    fg=_hex(MODE_COLORS[self.controller.mode]))
                chip = getattr(self, "_logo_chip", None)
                if chip is not None:
                    chip.configure(
                        bg=_hex(MODE_COLORS[self.controller.mode]),
                        text=MODE_LETTERS.get(self.controller.mode, "ক")
                        if self.controller.mode == "english" else "ক")
                self._dropdown_btn.configure(
                    text=TOPBAR_LABELS[self.controller.mode], fg=INK)
                self._refresh_mic_btn()
                self._topbar_size()
            except Exception:
                pass

    # -- toolbar right-click menu (v1.8.0, custom, themed) -------------------
    def _hide_context_menu(self):
        if self._menu_esc_after:
            try:
                self.root.after_cancel(self._menu_esc_after)
            except Exception:
                pass
            self._menu_esc_after = None
        if self._context_menu is not None \
                and self._context_menu.winfo_exists():
            self._context_menu.withdraw()

    def _context_menu_bounds(self):
        win = self._context_menu
        if win is None or not win.winfo_exists() \
                or not win.winfo_viewable():
            return None
        x, y = win.winfo_x(), win.winfo_y()
        return (x, y, x + win.winfo_width(), y + win.winfo_height())

    def _menu_item(self, card, glyph, text, command, tick=False,
                   danger=False, shortcut=""):
        tk = self.tk
        row = tk.Frame(card, bg=CARD, cursor="hand2", padx=10, pady=5)
        row.pack(fill="x")
        icon = tk.Label(row, text=glyph, font=("Segoe UI Symbol", 10),
                        fg=RED if danger else GREEN, bg=CARD, width=2)
        icon.pack(side="left")
        label = tk.Label(row, text=text, font=self._f(10, tick),
                         fg=RED if danger else INK, bg=CARD, anchor="w")
        label.pack(side="left", fill="x", expand=True)
        side = tk.Label(row, text="✓" if tick else shortcut,
                        font=self._f(9, tick), fg=GREEN if tick else MUTED,
                        bg=CARD)
        side.pack(side="right", padx=(16, 0))
        widgets = (row, icon, label, side)

        def enter(_e):
            for w in widgets:
                w.configure(bg=SOFT_HOVER)

        def leave(_e):
            for w in widgets:
                w.configure(bg=CARD)

        def click(_e):
            self._hide_context_menu()
            command()

        for w in widgets:
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            w.bind("<Button-1>", click)
        return row

    def _menu_separator(self, card):
        self.tk.Frame(card, bg=BORDER, height=1).pack(
            fill="x", padx=10, pady=4)

    def _show_context_menu(self, event=None):
        """Paper-white rounded menu with soft shadow; never steals
        focus (no-activate), outside click / Esc closes it."""
        tk = self.tk
        self._hide_dropdown()
        if self._context_menu is not None \
                and self._context_menu.winfo_exists():
            self._context_menu.destroy()
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        canvas, card, wid = self._shell(win)
        card.configure(bg=CARD)
        tk.Label(card, text="টাইপিং মোড", font=self._f(8, True),
                 fg=MUTED, bg=CARD, anchor="w", padx=12).pack(
                     fill="x", pady=(6, 2))
        for mode in self._enabled_modes():
            self._menu_item(
                card, "●", TOPBAR_LABELS[mode],
                (lambda m: lambda: self._topbar_choose(m))(mode),
                tick=mode == self.controller.mode,
                shortcut=MODE_SHORTCUTS[mode])
        self._menu_separator(card)
        self._menu_item(card, "◉", "ভয়েস টাইপিং", self._toggle_voice,
                        shortcut="Ctrl+Alt+V")
        self._menu_item(card, "⌨", "লেআউট চার্ট",
                        lambda: self._open_window("chart"))
        self._menu_item(card, "⇄", "কনভার্টার",
                        lambda: self._open_window("converter"))
        self._menu_item(card, "⚙", "সেটিংস",
                        lambda: self._open_window("settings"))
        self._menu_separator(card)
        self._menu_item(
            card, "◐",
            "ডার্ক মোড" if CURRENT_THEME == "light" else "লাইট মোড",
            lambda: self._set_theme(
                "dark" if CURRENT_THEME == "light" else "light"))
        self._menu_item(
            card, "▭",
            "ছোট বার" if not self.settings.get("topbar_mini")
            else "বড় বার",
            self._toggle_topbar_mini)
        self._menu_item(card, "↻", "আপডেট চেক করুন",
                        lambda: self._start_update_check(manual=True))
        self._menu_item(card, "—", "টুলবার লুকাও",
                        lambda: self._set_topbar_visible(False))
        self._menu_item(card, "✕", "বন্ধ করুন", self.quit, danger=True)
        self._menu_separator(card)
        tk.Label(card,
                 text=f"{APP_NAME_BN} v{APP_VERSION} · {DEVELOPER_NAME}",
                 font=self._f(8), fg=MUTED, bg=CARD, anchor="w",
                 padx=12).pack(fill="x", pady=(0, 7))
        # Fixed menu width; shadow = offset rounded shape behind.
        card.configure(width=252)
        card.pack_propagate(False)
        card.update_idletasks()
        width = 252 + 16
        height = card.winfo_reqheight() + 14
        canvas.configure(width=width, height=height)
        shadow = self._round_rect(canvas, 5, 6, width - 2, height - 1,
                                  12, fill=SHADOW, outline="",
                                  tags="pill")
        poly = self._round_rect(canvas, 1, 1, width - 6, height - 6,
                                12, fill=CARD, outline=BORDER,
                                tags="pill")
        canvas.tag_lower(poly)
        canvas.tag_lower(shadow)
        canvas.coords(wid, 8, 5)
        # Position at the click, clamped/flipped inside work area.
        if event is not None:
            x, y = event.x_root, event.y_root
        elif self._topbar is not None and self._topbar.winfo_exists():
            x = self._topbar.winfo_x()
            y = self._topbar.winfo_y() + self._topbar.winfo_height() + 4
        else:
            x, y = 100, 60
        work = (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
        try:
            from win_hook import work_area
            work = work_area() or work
        except Exception:
            pass
        if y + height > work[3] - 4:
            y = y - height
        x = max(work[0] + 4, min(x, work[2] - width - 4))
        y = max(work[1] + 4, min(y, work[3] - height - 4))
        win.geometry(f"{width}x{height}+{x}+{y}")
        try:
            win.attributes("-alpha", polish.clamp_opacity(
                self.settings.get("topbar_opacity", 1.0)))
        except Exception:
            pass
        self._context_menu = win
        self._make_no_activate(win)
        win.deiconify()
        win.lift()
        self._menu_esc_poll()

    def _menu_esc_poll(self):
        """Esc closes the menu even though it never takes focus:
        poll the physical key while the menu is open."""
        win = self._context_menu
        if win is None or not win.winfo_exists() \
                or not win.winfo_viewable():
            self._menu_esc_after = None
            return
        try:
            import ctypes
            if ctypes.WinDLL("user32").GetAsyncKeyState(0x1B) & 0x8000:
                self._hide_context_menu()
                return
        except Exception:
            pass
        self._menu_esc_after = self.root.after(90, self._menu_esc_poll)

    # -- mode dropdown menu --------------------------------------------------
    def _cycle_mode(self):
        # Toolbar mode-label click (v2.1.2): next enabled mode.
        self._hide_dropdown()
        mode = self.controller.cycle_mode()
        if mode:
            self._on_mode_changed(mode)

    def _toggle_dropdown(self):
        if self._dropdown is not None and self._dropdown.winfo_exists() \
                and self._dropdown.winfo_viewable():
            self._hide_dropdown()
        else:
            self._show_dropdown()

    def _hide_dropdown(self):
        if self._dropdown is not None and self._dropdown.winfo_exists():
            self._dropdown.withdraw()

    def _show_dropdown(self):
        tk = self.tk
        if self._dropdown is not None and self._dropdown.winfo_exists():
            self._dropdown.destroy()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=BORDER)
        card = tk.Frame(win, bg=CARD, padx=6, pady=6)
        card.pack(fill="both", expand=True, padx=1, pady=1)
        for mode in self._enabled_modes():
            active = mode == self.controller.mode
            row_bg = SOFT if active else CARD
            row = tk.Frame(card, bg=row_bg, padx=12, pady=8, cursor="hand2")
            row.pack(fill="x", pady=1)
            dot = tk.Label(row, text="●", font=self._f(9),
                           fg=_hex(MODE_COLORS[mode]), bg=row_bg)
            dot.pack(side="left", padx=(0, 10))
            label = tk.Label(row, text=TOPBAR_LABELS[mode],
                             font=self._f(11, active), fg=INK, bg=row_bg)
            label.pack(side="left")
            check = tk.Label(row, text="✓" if active else "",
                             font=self._f(11, True), fg=GREEN, bg=row_bg)
            check.pack(side="right", padx=(24, 0))
            for widget in (row, dot, label, check):
                widget.bind("<Button-1>",
                            (lambda m: lambda e: self._topbar_choose(m))(mode))
                if not active:
                    widget.bind("<Enter>", lambda e, r=row, ws=(dot, label, check):
                                [w.configure(bg=BAR_HOVER) for w in (r,) + ws])
                    widget.bind("<Leave>", lambda e, r=row, ws=(dot, label, check):
                                [w.configure(bg=CARD) for w in (r,) + ws])
        win.update_idletasks()
        if self._topbar is not None and self._topbar.winfo_exists():
            x = self._topbar.winfo_x() + 34
            y = (self._topbar.winfo_y() + self._topbar.winfo_height() + 4)
        else:
            x, y = 100, 60
        win.geometry(f"+{x}+{y}")
        self._dropdown = win
        self._make_no_activate(win)
        win.deiconify()
        win.lift()

    # -- word suggestion pill --------------------------------------------------
    def _suggestion_bounds(self):
        pill = self._suggestion_pill
        if pill is None or not pill.winfo_exists() \
                or not pill.winfo_viewable():
            return None
        x, y = pill.winfo_x(), pill.winfo_y()
        return (x, y, x + pill.winfo_width(), y + pill.winfo_height())

    # Fixed popup geometry (v1.6.9): width never changes while
    # typing, height depends only on row count (5 word rows /
    # 2 number rows), so fast typing cannot shake the window.
    _SUGGESTION_WIDTH = 290
    _SUGGESTION_ROW_H = 26

    def _build_suggestion_pill(self):
        """Build the suggestion popup ONCE (v1.6.9).

        Before, every keystroke destroyed the Toplevel and built
        a new one (shell measure + geometry + deiconify + lift),
        which flickered/shook at fast typing speed.  Now the
        window and its 5 rows are created a single time and only
        label text / highlight / position update in place."""
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        canvas, card, wid = self._shell(win)
        rows = []
        self._suggestion_stars = []
        self._suggestion_accents = []
        for index in range(5):
            row = tk.Frame(card, bg=CARD, cursor="hand2",
                           height=self._SUGGESTION_ROW_H)
            row.pack(fill="x")
            row.pack_propagate(False)
            # Accent bar on the selected row (v1.8.0 polish).
            accent = tk.Frame(row, bg=CARD, width=3)
            accent.pack(side="left", fill="y")
            # No number labels (v1.7.0, Ehasan): just the word.
            label = tk.Label(row, text="", font=self._f(11), fg=INK,
                             bg=CARD, anchor="w", padx=8)
            label.pack(side="left", fill="x", expand=True)
            # ★ marks a word learned from the user's own typing.
            star = tk.Label(row, text="", font=self._f(9, True),
                            fg=GREEN, bg=CARD, padx=8)
            star.pack(side="right")
            rows.append((row, label))
            self._suggestion_stars.append(star)
            self._suggestion_accents.append(accent)
            for widget in (row, label, star, accent):
                # Click selects+inserts; hover does NOTHING
                # (v1.7.0: mouse over a row must not change text).
                widget.bind("<Button-1>", (lambda i: lambda e:
                            self._accept_suggestion(i))(index))
        divider = tk.Frame(card, bg=BORDER, height=1)
        divider.pack(fill="x", pady=(3, 0))
        footer = tk.Label(
            card,
            text="↑↓ লেখা বদলাবে · Enter সেন্ড · Tab/ক্লিক বসান · Esc ফেরত",
            font=self._f(8), fg=MUTED, bg=CARD, anchor="w",
            padx=10, pady=3)
        footer.pack(fill="x")
        self._suggestion_pill = win
        self._suggestion_rows = rows
        self._suggestion_shell = (canvas, card, wid)
        self._suggestion_footer = divider   # rows pack before this
        self._suggestion_painted = [None] * 5
        self._suggestion_packed_count = 5   # all rows packed above
        self._make_no_activate(win)
        return win

    def _paint_suggestions(self, active, count, ansi):
        """Highlight update in place; rows whose paint state did
        not change are not reconfigured at all.  Learned words
        (from the user's own typing) carry a small ★ (v1.8.0)."""
        internal = self.controller.current_suggestions
        for i, (row, label) in enumerate(self._suggestion_rows):
            if i >= count:
                continue
            learned = i >= 2 and i < len(internal) \
                and self.user_words.is_learned(internal[i])
            state = (i == active, ansi, learned)
            if self._suggestion_painted[i] == state:
                continue
            self._suggestion_painted[i] = state
            bg = SOFT if i == active else CARD
            row.configure(bg=bg)
            if i < len(self._suggestion_accents):
                self._suggestion_accents[i].configure(
                    bg=GREEN if i == active else bg)
            if i < len(self._suggestion_stars):
                self._suggestion_stars[i].configure(
                    text="★" if learned else "", bg=bg)
            # ANSI dictionary rows are SutonnyMJ-encoded; row 1 is
            # raw Latin keystrokes and must stay in the normal font
            # or SutonnyMJ would render it as Bangla glyphs.  The
            # 2-row number popup shows Bangla digits in row 2, so
            # it also uses the normal font (count == 2).
            label.configure(
                bg=bg, fg=INK,
                font=("SutonnyMJ", 12,
                      "bold" if i == active else "normal")
                if ansi and i > 0 and count > 2
                else self._f(11, i == active))

    def _show_suggestions(self, words, highlight=0):
        """5-row popup, no number labels (সাদা খাতা theme):
        row 1 raw English keystrokes ("rfv" for পার, even in
        Unicode mode), row 2 the exact typed word (highlighted
        first), rows 3-5 dictionary suggestions; pure digits
        show 2 rows ("123" / "১২৩", v1.6.9).  Arrows live-replace
        the word in the text; hover does nothing, click accepts
        (v1.7.0); the window never takes focus (no-activate) and
        is reused, never recreated (v1.6.9)."""
        words = list(words[:5])
        pill = self._suggestion_pill
        if not words:
            if pill is not None and pill.winfo_exists() \
                    and pill.winfo_viewable():
                pill.withdraw()
            self._suggestion_state = None
            self._suggestion_pos = None
            self._suggestion_anchor = None
            return
        highlight = max(0, min(highlight, len(words) - 1))
        ansi = self.controller.mode == "bijoy_ansi"
        state = (tuple(words), highlight, ansi)
        if state == self._suggestion_state and pill is not None \
                and pill.winfo_exists() and pill.winfo_viewable():
            return      # nothing changed: no redraw, no move
        if pill is None or not pill.winfo_exists():
            pill = self._build_suggestion_pill()
            self._suggestion_state = None
            self._suggestion_size = (0, 0)
            self._suggestion_pos = None
        self._suggestion_state = state
        # Row packing must track what is ACTUALLY packed, not the
        # last shown state: hiding the popup clears the state but
        # leaves rows packed.  v1.6.9 bug (Ehasan's video): word
        # popup (5 rows) -> hide -> digit popup (2 rows) re-packed
        # rows 1-2 AFTER stale dictionary rows 3-5 and never
        # forgot them, so 1111 showed old তত... words on top with
        # the digit rows clipped below.  On any count change,
        # forget every row and pack exactly the needed ones in
        # order.
        if len(words) != self._suggestion_packed_count:
            for row, _label in self._suggestion_rows:
                row.pack_forget()
            for i in range(len(words)):
                self._suggestion_rows[i][0].pack(
                    fill="x", before=self._suggestion_footer)
                self._suggestion_painted[i] = None
            self._suggestion_packed_count = len(words)
        for i, (row, label) in enumerate(self._suggestion_rows):
            if i < len(words) and label.cget("text") != words[i]:
                label.configure(text=words[i])
        self._paint_suggestions(highlight, len(words), ansi)
        # Size: fixed width; height only from row count.  The
        # rounded shell is redrawn only when the size changes.
        width = self._SUGGESTION_WIDTH
        height = 38 + self._SUGGESTION_ROW_H * len(words)
        size_changed = (width, height) != self._suggestion_size
        if size_changed:
            self._suggestion_size = (width, height)
            canvas, card, wid = self._suggestion_shell
            canvas.configure(width=width, height=height)
            canvas.delete("pill")
            # Soft shadow: offset rounded shape behind the card
            # (v1.8.0); the card itself sits 4px up-left of it.
            shadow = self._round_rect(canvas, 5, 6, width - 2,
                                      height - 1, 12, fill=SHADOW,
                                      outline="", tags="pill")
            poly = self._round_rect(canvas, 1, 1, width - 6,
                                    height - 6, 12, fill=CARD,
                                    outline=BORDER, tags="pill")
            canvas.tag_lower(poly)
            canvas.tag_lower(shadow)
            canvas.coords(wid, 11, 5)
            card.configure(width=width - 24, height=height - 12)
            card.pack_propagate(False)
        # Position: follow the caret, but only actually move the
        # window when the target moved (or it was hidden/resized).
        screen_w = pill.winfo_screenwidth()
        screen_h = pill.winfo_screenheight()
        # Work area excludes the taskbar; never clip under it.
        work = (0, 0, screen_w, screen_h)
        pos = None
        try:
            from win_hook import caret_screen_pos, work_area
            pos = caret_screen_pos()
            work = work_area() or work
        except Exception:
            pos = None
        if pos is None and self._last_click is not None \
                and time.time() - self._last_click[2] < 6:
            # App exposes no caret (Chrome etc.): use where they last clicked.
            pos = (self._last_click[0], self._last_click[1] + 14,
                   self._last_click[1] - 14)
        if pos is None:
            # Nothing reliable: use where the mouse pointer is now
            # rather than a stale click from minutes ago.
            try:
                px, py = pill.winfo_pointerxy()
                pos = (px, py + 18, py - 6)
            except Exception:
                pos = None
        if pos is not None:
            caret_x, caret_bottom = pos[0], pos[1]
            caret_top = pos[2] if len(pos) > 2 else caret_bottom - 24
            # Anchor x at the word start: while typing along one line
            # the popup stays still instead of chasing every letter.
            x_new = caret_x - 14
            anc = self._suggestion_anchor
            if pill.winfo_viewable() and anc is not None \
                    and abs(caret_bottom - anc[1]) < 10 \
                    and -4 <= x_new - anc[0] < 260:
                x = anc[0]
            else:
                x = x_new
                self._suggestion_anchor = (x_new, caret_bottom)
            y = caret_bottom + 6
            if y + height > work[3] - 4:
                # No room below: flip FULLY above the caret so
                # every row stays visible (v1.7.0).
                y = caret_top - height - 6
        elif self._topbar is not None and self._topbar.winfo_exists() \
                and self._topbar.winfo_viewable():
            x = self._topbar.winfo_x()
            y = self._topbar.winfo_y() + self._topbar.winfo_height() + 6
        else:
            x = max(0, (screen_w - width) // 2)
            y = 64
        x = max(work[0] + 4, min(x, work[2] - width - 4))
        y = max(work[1] + 4, min(y, work[3] - height - 4))
        was_viewable = pill.winfo_viewable()
        if size_changed or not was_viewable:
            pill.geometry(f"{width}x{height}+{x}+{y}")
            self._suggestion_pos = (x, y)
        elif self._suggestion_pos is None or \
                abs(x - self._suggestion_pos[0]) > 3 or \
                abs(y - self._suggestion_pos[1]) > 3:
            pill.geometry(f"+{x}+{y}")
            self._suggestion_pos = (x, y)
        if not was_viewable:
            try:
                pill.attributes("-alpha", 0.6)
            except Exception:
                pass
            pill.deiconify()
            pill.lift()
            self.root.after(16, self._popup_opaque)

    def _popup_opaque(self):
        pill = self._suggestion_pill
        try:
            if pill is not None and pill.winfo_exists():
                pill.attributes("-alpha", 1.0)
        except Exception:
            pass

    def _accept_suggestion(self, index):
        decision = self.controller.accept_suggestion(index)
        self._show_suggestions([])
        if decision is None:
            return
        if self.hook is not None:
            self.hook.enqueue(decision)
        if decision.get("committed"):
            self.user_words.learn(decision["committed"])

    def _on_mouse_click(self, x, y):
        self._last_click = (x, y, time.time())
        # Close dropdown / context menu when clicking outside them
        # and outside the top bar.
        for win in (self._dropdown, self._context_menu, self._topbar):
            if win is not None and win.winfo_exists() \
                    and win.winfo_viewable():
                wx, wy = win.winfo_x(), win.winfo_y()
                if wx <= x <= wx + win.winfo_width() \
                        and wy <= y <= wy + win.winfo_height():
                    return
        self._hide_dropdown()
        self._hide_context_menu()

    def _topbar_drag_start(self, event):
        self._topbar_drag = (event.x_root - self._topbar.winfo_x(),
                             event.y_root - self._topbar.winfo_y())

    def _topbar_drag_move(self, event):
        if self._topbar_drag is None:
            return
        dx, dy = self._topbar_drag
        self._topbar.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")

    def _topbar_drag_end(self, event):
        self._topbar_drag = None
        # Snap to screen edges when dropped near one (v1.8.0).
        work = (0, 0, self._topbar.winfo_screenwidth(),
                self._topbar.winfo_screenheight())
        try:
            from win_hook import work_area
            work = work_area() or work
        except Exception:
            pass
        x, y = polish.snap_position(
            self._topbar.winfo_x(), self._topbar.winfo_y(),
            self._topbar.winfo_width(), self._topbar.winfo_height(),
            work)
        self._topbar.geometry(f"+{x}+{y}")
        self.settings["topbar_x"] = x
        self.settings["topbar_y"] = y
        save_settings(self.settings)

    @staticmethod
    def _make_no_activate(win):
        """WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW: never steal focus,
        never show in the taskbar/Alt-Tab."""
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = win.winfo_id()
            user32 = ctypes.WinDLL("user32")
            # 64-bit safe variants with full signatures (no truncated handles)
            user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int,
                                                 ctypes.c_ssize_t]
            user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            GWL_EXSTYLE = -20
            style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE,
                                     style | 0x08000000 | 0x00000080)
        except Exception:
            pass

    # -- voice typing ---------------------------------------------------------
    def _refresh_mic_btn(self):
        if self._mic_btn is None:
            return
        try:
            if self.voice_engine.recording:
                self._mic_btn.configure(fg="white", bg=RED,
                                        activebackground=RED)
            else:
                self._mic_btn.configure(fg=BAR_MUTED, bg=BAR_BG,
                                        activebackground=BAR_HOVER)
        except Exception:
            pass

    def _voice_notice(self, text):
        from tkinter import messagebox
        messagebox.showwarning(APP_NAME_BN, text)

    def _toggle_voice(self):
        if self.voice_engine.recording:
            self.voice_engine.stop()
            return
        if self.voice_engine.state != "idle" or self._voice_download_busy:
            return
        if not self.settings.get("voice_enabled", True):
            self._voice_notice("ভয়েস টাইপিং সেটিংস থেকে বন্ধ করা আছে।")
            return
        ok, reason = voice.voice_available(
            folder=voice.model_dir(), log_failure=True)
        if not ok:
            self._voice_notice(reason)
            return
        if not voice.model_ready():
            from tkinter import messagebox
            size_mb = round(voice.MODEL_SIZE_BYTES / 1048576)
            if not messagebox.askyesno(
                    APP_NAME_BN,
                    "বাংলা ভয়েস টাইপিংয়ের জন্য প্রথমবার একটি মডেল "
                    f"ডাউনলোড করতে হবে (প্রায় {size_mb} MB, একবারই)।\n\n"
                    "ডাউনলোডের পর ভয়েস টাইপিং সম্পূর্ণ অফলাইনে চলবে — "
                    "আপনার অডিও PC-র বাইরে যাবে না।\n\n"
                    "এখন ডাউনলোড করবেন?"):
                return
            self._start_voice_download(then_start=True)
            return
        self._start_voice()

    def _start_voice(self):
        self._voice_formatter.reset()
        if self.voice_engine.start(voice.model_dir()):
            self.controller.voice_recording = True
            self._voice_started = time.time()
            self._show_suggestions([])
            self._show_voice_pill()
            self._refresh_mic_btn()
            self._refresh_tray()
            self._voice_tick()

    def _voice_stopped(self, reason):
        self.controller.voice_recording = False
        if self._voice_after:
            try:
                self.root.after_cancel(self._voice_after)
            except Exception:
                pass
            self._voice_after = None
        if self._voice_pill is not None and self._voice_pill.winfo_exists():
            self._voice_pill.withdraw()
        self._refresh_mic_btn()
        self._refresh_tray()
        self._refresh_voice_settings()

    def _voice_bounds(self):
        pill = self._voice_pill
        if pill is None or not pill.winfo_exists() \
                or not pill.winfo_viewable():
            return None
        x, y = pill.winfo_x(), pill.winfo_y()
        return (x, y, x + pill.winfo_width(), y + pill.winfo_height())

    def _show_voice_pill(self):
        tk = self.tk
        if self._voice_pill is not None and self._voice_pill.winfo_exists():
            self._voice_pill.destroy()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        canvas, card, wid = self._shell(win)
        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x", padx=6, pady=(4, 0))
        win._dot = tk.Label(top, text="●", font=self._f(11), fg=RED, bg=CARD)
        win._dot.pack(side="left", padx=(2, 6))
        tk.Label(top, text="শুনছি… বাংলায় বলুন", font=self._f(10, True),
                 fg=INK, bg=CARD).pack(side="left")
        win._timer = tk.Label(top, text="0:00", font=("Consolas", 9, "bold"),
                              fg=MUTED, bg=CARD)
        win._timer.pack(side="left", padx=(10, 0))
        win._level = tk.Canvas(top, width=46, height=14, bg=CARD,
                               highlightthickness=0, bd=0)
        win._level.pack(side="left", padx=(10, 0))
        win._bars = [win._level.create_rectangle(
            2 + i * 9, 12, 7 + i * 9, 13, fill=BORDER, outline="")
            for i in range(5)]
        stop = tk.Button(top, text="■ থামান", font=self._f(9, True),
                         relief="flat", bd=0, padx=10, pady=3, takefocus=0,
                         cursor="hand2", bg=RED, fg="white",
                         activebackground="#B91C1C", activeforeground="white",
                         command=lambda: self.voice_engine.stop())
        stop.pack(side="right", padx=(14, 2))
        win._partial = tk.Label(card, text="", font=self._f(12), fg=GREEN,
                                bg=SOFT, anchor="w", justify="left",
                                wraplength=430, padx=10, pady=6)
        win._partial.pack(fill="x", padx=6, pady=(6, 2))
        tk.Label(card, text="দাঁড়ি · কমা · প্রশ্ন চিহ্ন · নতুন লাইন বললেই "
                            "যতিচিহ্ন বসবে · Esc বাতিল",
                 font=self._f(8), fg=MUTED, bg=CARD, anchor="w",
                 padx=8, pady=2).pack(fill="x")
        width, height = self._finish_shell(canvas, card, wid, 14, 8, 8)
        win._size = (width, height)
        win._canvas, win._card, win._wid = canvas, card, wid
        self._voice_pill = win
        self._position_voice_pill()
        self._make_no_activate(win)
        win.deiconify()
        win.lift()

    def _position_voice_pill(self):
        win = self._voice_pill
        if win is None or not win.winfo_exists():
            return
        width, height = win._size
        if self._topbar is not None and self._topbar.winfo_exists() \
                and self._topbar.winfo_viewable():
            x = self._topbar.winfo_x() + self._topbar.winfo_width() - width
            y = self._topbar.winfo_y() + self._topbar.winfo_height() + 8
        else:
            x = max(0, (win.winfo_screenwidth() - width) // 2)
            y = 56
        x = max(0, min(x, win.winfo_screenwidth() - width - 4))
        y = max(0, min(y, win.winfo_screenheight() - height - 4))
        win.geometry(f"{width}x{height}+{x}+{y}")

    def _voice_tick(self):
        """Pulse the red dot, update timer + level bars (UI thread)."""
        win = self._voice_pill
        if not self.voice_engine.recording or win is None \
                or not win.winfo_exists():
            return
        elapsed = int(time.time() - self._voice_started)
        win._timer.configure(text=f"{elapsed // 60}:{elapsed % 60:02d}")
        win._dot.configure(fg=RED if elapsed % 2 == 0 else "#FCA5A5")
        level = self.voice_engine.level
        for i, bar in enumerate(win._bars):
            active = level * 5 > i
            win._level.itemconfigure(bar, fill=GREEN if active else BORDER)
            top = 12 - (3 + i * 2) if active else 12
            win._level.coords(bar, 2 + i * 9, top, 7 + i * 9, 13)
        self._voice_after = self.root.after(150, self._voice_tick)

    def _voice_partial(self, text):
        win = self._voice_pill
        if win is not None and win.winfo_exists():
            win._partial.configure(text=text or "…")
            # Partial text can grow the pill: re-fit + keep position.
            try:
                win._canvas.delete("pill")
                width, height = self._finish_shell(
                    win._canvas, win._card, win._wid, 14, 8, 8)
                win._size = (width, height)
                self._position_voice_pill()
            except Exception:
                pass

    def _voice_insert(self, raw_text):
        """Final ASR segment -> insert at caret in the current mode's
        encoding, through the same output queue as typed text."""
        insert = self._voice_formatter.format(raw_text)
        if not insert:
            return
        encoded = voice.encode_for_mode(insert, self.controller.mode)
        self.controller.reset_buffer()
        self._show_suggestions([])
        self._last_voice_insert = encoded
        if self.hook is None:
            return
        jobs = []
        text = []
        for ch in encoded:
            if ch == "\n":
                if text:
                    jobs.append(("text", "".join(text)))
                    text = []
                jobs.append(("key", 0x0D))   # VK_RETURN
            else:
                text.append(ch)
        if text:
            jobs.append(("text", "".join(text)))
        self.hook.enqueue({"jobs": [("sequence", jobs)]})

    # -- voice model download ---------------------------------------------------
    def _start_voice_download(self, then_start=False):
        if self._voice_download_busy:
            return
        self._voice_download_busy = True
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.title(APP_NAME_BN)
        win.configure(bg=BG)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        tk.Label(win, text="ভয়েস মডেল ডাউনলোড হচ্ছে (প্রায় ৮৩ MB)…",
                 font=self._f(11, True), fg=INK, bg=BG).pack(
            padx=28, pady=(20, 8))
        bar = tk.Canvas(win, width=300, height=10, bg=BORDER,
                        highlightthickness=0, bd=0)
        bar.pack(padx=28)
        win._fill = bar.create_rectangle(0, 0, 0, 10, fill=GREEN, outline="")
        win._bar = bar
        win._pct = tk.Label(win, text="0%", font=self._f(9), fg=MUTED, bg=BG)
        win._pct.pack(pady=(8, 18))
        self._voice_download_win = win
        win.update_idletasks()
        x = (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2
        y = (win.winfo_screenheight() - win.winfo_reqheight()) // 3
        win.geometry(f"+{x}+{y}")
        win.protocol("WM_DELETE_WINDOW", lambda: None)

        def work():
            try:
                voice.download_model(progress=lambda p: self.events.put(
                    ("voice_dl_progress", p)))
                self.events.put(("voice_dl_done", then_start))
            except voice.VoiceError as exc:
                log_path = voice.log_voice_error(
                    "voice model download failed", exc,
                    folder=voice.model_dir())
                self.events.put(("voice_dl_error", voice.format_voice_error(
                    str(exc), exc, log_path)))
            except Exception as exc:
                log_path = voice.log_voice_error(
                    "voice model download failed", exc,
                    folder=voice.model_dir())
                self.events.put(("voice_dl_error", voice.format_voice_error(
                    "মডেল ডাউনলোড ব্যর্থ হয়েছে।", exc, log_path)))

        threading.Thread(target=work, daemon=True,
                         name="kolom-voice-download").start()

    def _voice_download_progress(self, percent):
        win = self._voice_download_win
        if win is not None and win.winfo_exists():
            win._bar.coords(win._fill, 0, 0, 3 * percent, 10)
            win._pct.configure(text=f"{percent}%")

    def _voice_download_done(self, then_start):
        self._voice_download_busy = False
        if self._voice_download_win is not None \
                and self._voice_download_win.winfo_exists():
            self._voice_download_win.destroy()
        self._voice_download_win = None
        self._refresh_voice_settings()
        if then_start:
            self._start_voice()

    def _voice_download_error(self, message):
        self._voice_download_busy = False
        if self._voice_download_win is not None \
                and self._voice_download_win.winfo_exists():
            self._voice_download_win.destroy()
        self._voice_download_win = None
        self._refresh_voice_settings()
        self._voice_notice(message)

    def _start_voice_self_test(self):
        if self._voice_test_busy:
            return
        if self.voice_engine.recording or self._voice_download_busy:
            self._voice_notice(
                "ভয়েস চলমান/মডেল ডাউনলোডের সময় টেস্ট করা যাবে না।")
            return
        self._voice_test_busy = True
        self._voice_test_result = "ভয়েস টেস্ট চলছে…"
        self._refresh_voice_settings()

        def work():
            try:
                results = voice.run_voice_self_test(
                    folder=voice.model_dir())
                text = voice.format_self_test_results(
                    results, voice.voice_log_path())
            except Exception as exc:  # self-test itself must report
                log_path = voice.log_voice_error(
                    "voice self-test crashed", exc,
                    folder=voice.model_dir())
                text = voice.format_voice_error(
                    "✗ ভয়েস টেস্ট চালানো যায়নি।", exc, log_path)
            self.events.put(("voice_test_done", text))

        threading.Thread(target=work, daemon=True,
                         name="kolom-voice-self-test").start()

    def _voice_test_done(self, text):
        self._voice_test_busy = False
        self._voice_test_result = text
        self._refresh_voice_settings()

    def _refresh_voice_settings(self):
        win = self._windows.get("settings")
        if win is not None and win.winfo_exists() \
                and hasattr(win, "_refresh_voice"):
            win._refresh_voice()

    # -- windows ----------------------------------------------------------------
    def _open_window(self, name):
        win = self._windows.get(name)
        if win is not None and win.winfo_exists():
            win.deiconify()
            win.lift()
            win.focus_force()
            return
        builder = {"settings": self._build_settings,
                   "chart": self._build_chart,
                   "converter": self._build_converter}[name]
        self._windows[name] = builder()

    def _new_window(self, title, size):
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry(size)
        win.configure(bg=BG)
        win.minsize(480, 420)
        try:
            win.iconbitmap(self._icon_path())
        except Exception:
            pass
        return win

    def _footer(self, parent):
        tk = self.tk
        footer = tk.Frame(parent, bg=BG)
        footer.pack(fill="x", pady=(20, 6))
        self._dev_link(footer, BG, 10).pack()

    # -- first-run welcome (v1.8.0) -------------------------------------------
    def _show_welcome(self):
        tk = self.tk
        win = self._windows.get("welcome")
        if win is not None and win.winfo_exists():
            win.deiconify()
            win.lift()
            win.focus_force()
            return
        win = self._new_window(f"{APP_NAME_BN} — স্বাগতম", "560x620")
        win.resizable(False, False)
        self._windows["welcome"] = win
        self._header(win, f"{APP_NAME_BN}-তে স্বাগতম",
                     "বাংলা টাইপিং এখন আরও সহজ — ৩ ধাপে শুরু করুন")
        frame = tk.Frame(win, bg=BG, padx=24, pady=10)
        frame.pack(fill="both", expand=True)
        steps = (
            ("F12", "বাংলা ↔ ইংরেজি বদলান",
             "যেকোনো অ্যাপে F12 চাপলেই বাংলা আর ইংরেজির মধ্যে "
             "বদলে যাবে। উপরের ছোট বারেও মোড দেখা যাবে।"),
            ("ক", "পছন্দের মোড বাছুন",
             "বিজয় ইউনিকোড, বিজয় ANSI আর ইংরেজি মূল মোড। "
             "প্রভাত ও ফোনেটিক সেটিংস থেকে চালু করা যায়। "
             "টুলবারে ডান-ক্লিক করলেই সব অপশন পাবেন।"),
            ("◉", "বললেই লেখা উঠবে",
             "Ctrl+Alt+V চেপে বাংলায় বলুন — ইন্টারনেট ছাড়াই "
             "লেখা উঠবে, অডিও আপনার PC-র বাইরে যাবে না।"),
        )
        for glyph, title, desc in steps:
            outer, inner = self._card(frame, padx=16, pady=12)
            outer.pack(fill="x", pady=5)
            tile = tk.Label(inner, text=glyph, font=self._f(13, True),
                            fg="white", bg=GREEN, padx=11, pady=7)
            tile.pack(side="left")
            texts = tk.Frame(inner, bg=CARD)
            texts.pack(side="left", fill="x", expand=True, padx=(14, 0))
            tk.Label(texts, text=title, font=self._f(11, True), fg=INK,
                     bg=CARD).pack(anchor="w")
            tk.Label(texts, text=desc, font=self._f(9), fg=MUTED,
                     bg=CARD, wraplength=400, justify="left").pack(
                         anchor="w")
        again_var = tk.BooleanVar(value=True)

        def close():
            if again_var.get():
                self.settings["welcome_seen"] = True
                save_settings(self.settings)
            win.destroy()
            self._windows.pop("welcome", None)

        row = tk.Frame(frame, bg=BG)
        row.pack(fill="x", pady=(14, 0))
        check = tk.Checkbutton(
            row, text="আর দেখাবেন না", variable=again_var,
            font=self._f(10), fg=INK, bg=BG, activebackground=BG,
            selectcolor=CARD, takefocus=0, cursor="hand2")
        check.pack(side="left")
        self._button(row, "শুরু করুন", close, primary=True).pack(
            side="right")
        win.protocol("WM_DELETE_WINDOW", close)
        self._footer(frame)
        win.lift()
        win.focus_force()

    # -- settings export / import (v1.8.0) --------------------------------------
    def _export_settings(self):
        from tkinter import filedialog, messagebox
        path = filedialog.asksaveasfilename(
            title="সেটিংস এক্সপোর্ট",
            defaultextension=".json",
            initialfile="kolom-settings.json",
            filetypes=[("JSON ফাইল", "*.json")])
        if not path:
            return
        try:
            payload = polish.export_payload(
                self.settings, self.user_words.counts, APP_VERSION)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            messagebox.showinfo(
                APP_NAME_BN,
                "সেটিংস ও শেখা শব্দ এক্সপোর্ট হয়েছে।\n" + path)
        except Exception as exc:
            log_path = log_app_error("settings export failed", exc)
            messagebox.showerror(APP_NAME_BN, detailed_error(
                "এক্সপোর্ট করা যায়নি।", exc, log_path))

    def _import_settings(self):
        from tkinter import filedialog, messagebox
        path = filedialog.askopenfilename(
            title="সেটিংস ইমপোর্ট",
            filetypes=[("JSON ফাইল", "*.json")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as fh:
                settings, words = polish.parse_import(fh.read(), MODES)
        except ValueError as exc:
            messagebox.showerror(APP_NAME_BN, str(exc))
            return
        except Exception as exc:
            log_path = log_app_error("settings import failed", exc)
            messagebox.showerror(APP_NAME_BN, detailed_error(
                "ইমপোর্ট করা যায়নি।", exc, log_path))
            return
        self.settings = settings
        save_settings(self.settings)
        polish.merge_user_words(self.user_words.counts, words)
        self.user_words.save()
        self.per_app = polish.PerAppMemory(
            self.settings.get("per_app_modes") or {})
        # Apply everything live: mode, optional modes, suggestions,
        # theme and toolbar rebuild with the imported values.
        self.controller.set_enabled_modes(self._enabled_modes())
        self.controller.set_suggestions_enabled(
            self.settings.get("suggestions_enabled", True))
        self.controller.set_mode(self.settings["mode"])
        apply_theme(self.settings.get("theme", "light"))
        self._rebuild_surfaces(reopen_settings=True)
        self._on_mode_changed(self.controller.mode, remember=False)
        messagebox.showinfo(APP_NAME_BN, "সেটিংস ইমপোর্ট হয়েছে।")

    @staticmethod
    def _bn_digits(number):
        return str(number).translate(
            str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))

    def _build_settings(self):
        """v1.8.0: left navigation, right pages —
        সাধারণ / মোড / সাজেশন / ভয়েস / সম্পর্কে."""
        tk = self.tk
        win = self._new_window(f"{APP_NAME_BN} — সেটিংস", "820x720")
        self._header(win, APP_NAME_BN,
                     "বিজয় · প্রভাত · ফোনেটিক — এক অ্যাপেই সব বাংলা টাইপিং",
                     height=84)
        body = tk.Frame(win, bg=BG)
        body.pack(fill="both", expand=True)
        nav = tk.Frame(body, bg=NAV_BG, width=184)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        content = self._scrollable(body)
        pages = {}
        nav_buttons = {}

        def show_page(name):
            self._settings_page = name
            for page_name, page in pages.items():
                if page_name == name:
                    page.pack(fill="both", expand=True)
                else:
                    page.pack_forget()
            for page_name, btn in nav_buttons.items():
                active = page_name == name
                btn.configure(bg=SOFT if active else NAV_BG,
                              fg=GREEN_DARK if active else INK,
                              font=self._f(11, active))
                btn._accent.configure(bg=GREEN if active else NAV_BG)
                btn._holder.configure(bg=SOFT if active else NAV_BG)

        for name, glyph, label in (
                ("general", "⚙", "সাধারণ"), ("modes", "ক", "মোড"),
                ("suggestions", "★", "সাজেশন"),
                ("voice", "◉", "ভয়েস"), ("about", "●", "সম্পর্কে")):
            holder = tk.Frame(nav, bg=NAV_BG)
            holder.pack(fill="x", pady=1, padx=(8, 8))
            accent = tk.Frame(holder, bg=NAV_BG, width=3)
            accent.pack(side="left", fill="y", pady=7)
            btn = tk.Button(
                holder, text=f"{glyph}  {label}", font=self._f(11),
                relief="flat", bd=0, padx=14, pady=10, takefocus=0,
                cursor="hand2", anchor="w", bg=NAV_BG, fg=INK,
                activebackground=SOFT_HOVER, activeforeground=INK,
                command=(lambda n: lambda: show_page(n))(name))
            btn.pack(side="left", fill="x", expand=True)
            btn._accent, btn._holder = accent, holder
            nav_buttons[name] = btn
            page = tk.Frame(content, bg=BG, padx=22, pady=6)
            pages[name] = page
        nav_foot = tk.Frame(nav, bg=NAV_BG)
        nav_foot.pack(side="bottom", anchor="w", padx=18, pady=14)
        tk.Label(nav_foot, text=f"v{APP_VERSION}", font=self._f(8),
                 fg=MUTED, bg=NAV_BG).pack(anchor="w")
        self._dev_link(nav_foot, NAV_BG, 8, prefix="").pack(anchor="w")

        redraws = []

        # ================= সাধারণ =================
        frame = pages["general"]
        self._section(frame, "চেহারা ও টুলবার")
        outer, inner = self._card(frame, padx=16, pady=8)
        outer.pack(fill="x")
        dark_var = tk.BooleanVar(value=CURRENT_THEME == "dark")
        topbar_var = tk.BooleanVar(value=self.settings.get("topbar", True))
        win._topbar_var = topbar_var
        indicator_var = tk.BooleanVar(
            value=self.settings.get("indicator", True))
        mini_var = tk.BooleanVar(
            value=self.settings.get("topbar_mini", False))

        def toggle_dark():
            self._set_theme("dark" if dark_var.get() else "light")

        def toggle_indicator():
            self.settings["indicator"] = indicator_var.get()
            save_settings(self.settings)

        def toggle_mini():
            if bool(self.settings.get("topbar_mini", False)) \
                    != mini_var.get():
                self._toggle_topbar_mini()

        redraws += [
            self._switch_row(inner, "ডার্ক মোড",
                             "টুলবার, সাজেশন, মেনু ও সেটিংস গাঢ় রঙে",
                             dark_var, toggle_dark),
            self._switch_row(inner, "টপ বার",
                             "স্ক্রিনের উপরে ভাসমান মোড বার",
                             topbar_var,
                             lambda: self._set_topbar_visible(
                                 topbar_var.get())),
            self._switch_row(inner, "ছোট বার (মিনি)",
                             "শুধু মোডের নাম · টুলবারে ডাবল-ক্লিকেও হয়",
                             mini_var, toggle_mini),
            self._switch_row(inner, "মোড নির্দেশক",
                             "মোড বদলালে স্ক্রিনের কোণে ছোট পিল দেখাও",
                             indicator_var, toggle_indicator),
        ]
        opacity_row = tk.Frame(inner, bg=CARD)
        opacity_row.pack(fill="x", pady=(8, 4))
        tk.Label(opacity_row, text="টুলবারের স্বচ্ছতা",
                 font=self._f(10, True), fg=INK, bg=CARD).pack(
                     anchor="w")
        opacity_var = tk.IntVar(value=int(round(
            polish.clamp_opacity(
                self.settings.get("topbar_opacity", 1.0)) * 100)))

        def set_opacity(_value=None):
            self.settings["topbar_opacity"] = polish.clamp_opacity(
                opacity_var.get() / 100)
            save_settings(self.settings)
            self._apply_topbar_opacity()

        tk.Scale(opacity_row, from_=55, to=100, orient="horizontal",
                 variable=opacity_var, command=set_opacity,
                 font=self._f(8), fg=MUTED, bg=CARD, bd=0,
                 highlightthickness=0, troughcolor=SOFT,
                 activebackground=GREEN, sliderrelief="flat",
                 length=260).pack(anchor="w")

        self._section(frame, "আচরণ")
        outer, inner = self._card(frame, padx=16, pady=8)
        outer.pack(fill="x")
        per_app_var = tk.BooleanVar(
            value=self.settings.get("per_app_mode", True))
        autostart_var = tk.BooleanVar(value=autostart_enabled())
        autoupd_var = tk.BooleanVar(
            value=self.settings.get("auto_update", True))
        crash_var = tk.BooleanVar(
            value=self.settings.get("crash_restart", True))

        def toggle_per_app():
            self.settings["per_app_mode"] = per_app_var.get()
            save_settings(self.settings)

        def toggle_autostart():
            set_autostart(autostart_var.get())
            self._refresh_tray()

        def toggle_autoupd():
            self.settings["auto_update"] = autoupd_var.get()
            save_settings(self.settings)

        def toggle_crash():
            self.settings["crash_restart"] = crash_var.get()
            save_settings(self.settings)

        redraws += [
            self._switch_row(
                inner, "প্রতি-অ্যাপ মোড মনে রাখুন",
                "Word-এ ANSI, চ্যাটে ইউনিকোড — অ্যাপ অনুযায়ী "
                "মোড নিজে বদলে যাবে",
                per_app_var, toggle_per_app),
            self._switch_row(inner, "অটো-স্টার্ট",
                             "Windows চালুর সঙ্গে কলম চালু হোক",
                             autostart_var, toggle_autostart),
            self._switch_row(
                inner, "স্বয়ংক্রিয় আপডেট",
                f"নতুন সংস্করণ এলে জানাবে · বর্তমান v{APP_VERSION}",
                autoupd_var, toggle_autoupd),
            self._switch_row(
                inner, "ক্র্যাশ হলে নিজে চালু হোক",
                "অ্যাপ হঠাৎ বন্ধ হলে লগ রেখে আবার চালু হবে",
                crash_var, toggle_crash),
        ]
        btn_row = tk.Frame(inner, bg=CARD)
        btn_row.pack(fill="x", pady=(10, 4))
        self._button(btn_row, "এখনই আপডেট চেক করুন",
                     lambda: self._start_update_check(manual=True)
                     ).pack(side="left", padx=(0, 8))
        self._button(btn_row, "স্বাগত জানালা আবার দেখুন",
                     self._show_welcome).pack(side="left")

        self._section(frame, "ব্যাকআপ",
                      "সেটিংস ও শেখা শব্দ এক ফাইলে রাখুন বা ফেরত আনুন")
        outer, inner = self._card(frame, padx=16, pady=12)
        outer.pack(fill="x")
        btn_row = tk.Frame(inner, bg=CARD)
        btn_row.pack(fill="x")
        self._button(btn_row, "সেটিংস এক্সপোর্ট",
                     self._export_settings, primary=True).pack(
                         side="left", padx=(0, 8))
        self._button(btn_row, "সেটিংস ইমপোর্ট",
                     self._import_settings).pack(side="left")

        # ================= মোড =================
        frame = pages["modes"]
        self._section(frame, "টাইপিং মোড",
                      "মেইন ৩টি মোড টপ বারের ড্রপডাউনে থাকে; "
                      "F12 দিয়ে বাংলা ↔ ইংরেজি বদলানো যায়")
        mode_var = tk.StringVar(value=self.controller.mode)
        win._mode_var = mode_var
        cards = {}

        def choose(mode):
            mode_var.set(mode)
            self.controller.set_mode(mode)
            self._on_mode_changed(mode)

        for mode in MAIN_MODES:
            outer, inner = self._card(frame, padx=14, pady=10)
            outer.pack(fill="x", pady=4)
            tile = tk.Label(inner, text=MODE_LETTERS[mode],
                            font=self._f(13, True), fg="white",
                            bg=_hex(MODE_COLORS[mode]), padx=11, pady=6)
            tile.pack(side="left")
            texts = tk.Frame(inner, bg=CARD)
            texts.pack(side="left", fill="x", expand=True, padx=(14, 0))
            name_lbl = tk.Label(texts, text=MODE_LABELS_BN[mode],
                                font=self._f(11, True), fg=INK, bg=CARD)
            name_lbl.pack(anchor="w")
            desc_lbl = tk.Label(
                texts, text=f"{MODE_DESCS[mode]}  ·  {MODE_SHORTCUTS[mode]}",
                font=self._f(9), fg=MUTED, bg=CARD)
            desc_lbl.pack(anchor="w")
            check = tk.Label(inner, text="✓", font=self._f(14, True),
                             fg=ACCENT, bg=CARD)
            check.pack(side="right", padx=(8, 2))
            cards[mode] = (outer, inner, texts, name_lbl, desc_lbl, check)
            for widget in (outer, inner, tile, texts, name_lbl, desc_lbl,
                           check):
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>",
                            (lambda m: lambda e: choose(m))(mode))

        def refresh_cards():
            for mode, (outer, inner, texts, name_lbl, desc_lbl,
                       check) in cards.items():
                selected = mode == self.controller.mode
                outer.configure(bg=ACCENT if selected else BORDER)
                bg = SOFT if selected else CARD
                for widget in (inner, texts, name_lbl, desc_lbl, check):
                    widget.configure(bg=bg)
                check.configure(text="✓" if selected else "")

        win._refresh_mode_cards = refresh_cards
        refresh_cards()

        self._section(frame, "অতিরিক্ত মোড")
        outer, inner = self._card(frame, padx=16, pady=8)
        outer.pack(fill="x")
        probhat_var = tk.BooleanVar(
            value=self.settings.get("probhat_enabled", False))
        phonetic_var = tk.BooleanVar(
            value=self.settings.get("phonetic_enabled", False))

        def toggle_optional():
            self.settings["probhat_enabled"] = probhat_var.get()
            self.settings["phonetic_enabled"] = phonetic_var.get()
            save_settings(self.settings)
            new_mode = self.controller.set_enabled_modes(
                self._enabled_modes())
            self._hide_dropdown()
            self._refresh_tray()
            self._refresh_topbar()
            if new_mode:
                self._on_mode_changed(new_mode)

        redraws += [
            self._switch_row(inner, "প্রভাত মোড",
                             "টপ বারের ড্রপডাউনে যোগ করুন", probhat_var,
                             toggle_optional),
            self._switch_row(inner, "ফোনেটিক মোড",
                             "টপ বারের ড্রপডাউনে যোগ করুন", phonetic_var,
                             toggle_optional),
        ]

        self._section(frame, "শর্টকাট")
        outer, inner = self._card(frame, padx=16, pady=10)
        outer.pack(fill="x")
        for keys, desc in SHORTCUT_ROWS:
            row = tk.Frame(inner, bg=CARD)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=keys, font=("Consolas", 9, "bold"),
                     fg=INDIGO, bg=SOFT, relief="solid", bd=1,
                     padx=8, pady=3).pack(side="left")
            tk.Label(row, text=desc, font=self._f(10), fg=INK,
                     bg=CARD).pack(side="left", padx=(14, 0))
        outer, inner = self._card(frame, padx=16, pady=12,
                                  bg=AMBER_BG, border=AMBER_BORDER)
        outer.pack(fill="x", pady=(16, 0))
        tk.Label(inner, text=ANSI_FONT_NOTE, font=self._f(9),
                 fg=AMBER_TEXT, bg=AMBER_BG, wraplength=460,
                 justify="left").pack(anchor="w")

        # ================= সাজেশন =================
        frame = pages["suggestions"]
        self._section(frame, "শব্দ সাজেশন")
        outer, inner = self._card(frame, padx=16, pady=8)
        outer.pack(fill="x")
        suggestions_var = tk.BooleanVar(
            value=self.settings.get("suggestions_enabled", True))

        def toggle_suggestions():
            self.settings["suggestions_enabled"] = suggestions_var.get()
            save_settings(self.settings)
            decision = self.controller.set_suggestions_enabled(
                suggestions_var.get())
            if not suggestions_var.get():
                if decision.get("jobs") and self.hook is not None:
                    self.hook.enqueue(decision)
                self._show_suggestions([])

        redraws.append(self._switch_row(
            inner, "শব্দ সাজেশন",
            "৫ সারির তালিকা · ↑↓ লেখা বদলাবে, Enter সেন্ড · "
            "শেখা শব্দে ★ চিহ্ন",
            suggestions_var, toggle_suggestions))

        self._section(frame, "শেখা শব্দ",
                      "আপনার বেশি লেখা শব্দ সাজেশনে সবার আগে আসে")
        outer, inner = self._card(frame, padx=16, pady=12)
        outer.pack(fill="x")
        learned_list = tk.Listbox(
            inner, font=self._f(11), fg=INK, bg=CARD, bd=0,
            highlightthickness=1, highlightbackground=BORDER,
            selectbackground=SOFT_HOVER, selectforeground=INK,
            activestyle="none", height=9)
        learned_list.pack(fill="x")
        learned_status = tk.Label(inner, text="", font=self._f(9),
                                  fg=MUTED, bg=CARD)
        learned_status.pack(anchor="w", pady=(6, 0))
        learned_words = []

        def refresh_learned():
            learned_words.clear()
            learned_list.delete(0, "end")
            for word, count in self.user_words.sorted_words():
                learned_words.append(word)
                learned_list.insert(
                    "end", f"★ {word}   ·   "
                           f"{self._bn_digits(count)} বার")
            total = len(learned_words)
            learned_status.configure(
                text=f"মোট {self._bn_digits(total)}টি শেখা শব্দ"
                if total else "এখনো কোনো শব্দ শেখা হয়নি — লিখতে "
                              "থাকলেই শিখবে।")

        def delete_learned():
            selection = learned_list.curselection()
            if not selection:
                return
            word = learned_words[selection[0]]
            if self.user_words.delete(word):
                refresh_learned()

        def clear_learned():
            from tkinter import messagebox
            if not learned_words:
                return
            if messagebox.askyesno(
                    APP_NAME_BN,
                    "সব শেখা শব্দ মুছে ফেলবেন? সাজেশন আবার "
                    "অভিধান অনুযায়ী আসবে।"):
                self.user_words.clear()
                refresh_learned()

        btn_row = tk.Frame(inner, bg=CARD)
        btn_row.pack(fill="x", pady=(10, 0))
        self._button(btn_row, "নির্বাচিত শব্দ মুছুন",
                     delete_learned).pack(side="left", padx=(0, 8))
        self._button(btn_row, "সব মুছুন", clear_learned).pack(
            side="left")
        win._refresh_learned = refresh_learned
        refresh_learned()

        # ================= ভয়েস =================
        frame = pages["voice"]
        self._section(frame, "ভয়েস টাইপিং",
                      "বাংলায় বললেই লেখা উঠবে · Ctrl+Alt+V বা টপ বারের "
                      "মাইক বোতাম")
        outer, inner = self._card(frame, padx=16, pady=8)
        outer.pack(fill="x")
        voice_var = tk.BooleanVar(
            value=self.settings.get("voice_enabled", True))

        def toggle_voice_enabled():
            self.settings["voice_enabled"] = voice_var.get()
            save_settings(self.settings)
            if not voice_var.get() and self.voice_engine.recording:
                self.voice_engine.cancel()

        redraws.append(self._switch_row(
            inner, "ভয়েস টাইপিং",
            "ইংরেজি মোডেও ভয়েসে বাংলা লেখা উঠবে",
            voice_var, toggle_voice_enabled))
        voice_status = tk.Label(inner, text="", font=self._f(10),
                                fg=INK, bg=CARD, anchor="w")
        voice_status.pack(fill="x", pady=(10, 2))
        voice_btn_row = tk.Frame(inner, bg=CARD)
        voice_btn_row.pack(fill="x", pady=(4, 6))
        voice_test_result = tk.Label(
            inner, text=self._voice_test_result, font=self._f(9),
            fg=INK, bg=SOFT, anchor="w", justify="left",
            wraplength=460, padx=10, pady=6)
        if self._voice_test_result:
            voice_test_result.pack(fill="x", pady=(2, 6))
        voice_privacy = tk.Label(
            inner,
            text="গোপনীয়তা: অডিও আপনার PC-র বাইরে যায় না — মডেল "
                 "ডাউনলোডের পর ভয়েস টাইপিং সম্পূর্ণ অফলাইন।\n"
                 "কমান্ড: দাঁড়ি (।) · কমা (,) · প্রশ্ন চিহ্ন (?) · "
                 "নতুন লাইন · নতুন অনুচ্ছেদ। Esc দিলে বাতিল।",
            font=self._f(9), fg=MUTED, bg=CARD, wraplength=460,
            justify="left")
        voice_privacy.pack(anchor="w", pady=(2, 8))

        def refresh_voice():
            for widget in voice_btn_row.winfo_children():
                widget.destroy()
            if self._voice_test_result:
                voice_test_result.configure(text=self._voice_test_result)
                if not voice_test_result.winfo_ismapped():
                    voice_test_result.pack(fill="x", pady=(2, 6),
                                           before=voice_privacy)
            self._button(
                voice_btn_row,
                "টেস্ট চলছে…" if self._voice_test_busy
                else "ভয়েস টেস্ট করুন",
                self._start_voice_self_test).pack(side="left", padx=(0, 8))
            if voice.model_ready():
                voice_status.configure(
                    text="মডেল: প্রস্তুত ✓ (অফলাইনে চলবে)", fg=GREEN)
                self._button(
                    voice_btn_row, "মডেল মুছুন",
                    lambda: (voice.delete_model(), refresh_voice())
                    ).pack(side="left")
            else:
                size_mb = round(voice.MODEL_SIZE_BYTES / 1048576)
                voice_status.configure(
                    text=f"মডেল: ডাউনলোড হয়নি (প্রথমবার প্রায় {size_mb} MB)",
                    fg=AMBER_TEXT)
                self._button(
                    voice_btn_row, "মডেল ডাউনলোড করুন",
                    lambda: self._start_voice_download(then_start=False),
                    primary=True).pack(side="left")

        win._refresh_voice = refresh_voice
        refresh_voice()

        # ================= সম্পর্কে =================
        frame = pages["about"]
        self._section(frame, "সম্পর্কে")
        outer, inner = self._card(frame, padx=18, pady=16)
        outer.pack(fill="x")
        tk.Label(inner, text=APP_NAME_BN, font=self._f(16, True),
                 fg=INK, bg=CARD).pack(anchor="w")
        tk.Label(inner, text=f"সংস্করণ v{APP_VERSION}",
                 font=self._f(10), fg=MUTED, bg=CARD).pack(
                     anchor="w", pady=(2, 10))
        self._dev_link(inner, CARD, 11).pack(anchor="w", pady=(0, 12))
        self._button(inner, "আপডেট চেক করুন",
                     lambda: self._start_update_check(manual=True),
                     primary=True).pack(anchor="w")
        outer, inner = self._card(frame, padx=16, pady=12)
        outer.pack(fill="x", pady=(14, 0))
        tk.Label(
            inner,
            text="বিজয় স্টাইলে ইউনিকোড বাংলা: ি/ে/ৈ কার শব্দের "
                 "আগে দেখায়, Backspace-ও সেই ক্রমেই মোছে। "
                 "সাজেশন, সংখ্যার বাংলা/ইংরেজি বাছাই আর অফলাইন "
                 "ভয়েস টাইপিংসহ।",
            font=self._f(9), fg=MUTED, bg=CARD, wraplength=460,
            justify="left").pack(anchor="w")
        self._footer(frame)

        win._refresh_switches = lambda: [r() for r in redraws]
        show_page(self._settings_page
                  if self._settings_page in pages else "general")
        return win

    def _build_chart(self):
        tk = self.tk
        from chart_text import CHART_TEXT
        win = self._new_window(f"{APP_NAME_BN} — লেআউট চার্ট", "680x660")
        self._header(win, "লেআউট চার্ট",
                     "বিজয় · প্রভাত · ফোনেটিক — কোন কিতে কোন অক্ষর",
                     height=84)
        frame = tk.Frame(win, bg=BG, padx=22, pady=16)
        frame.pack(fill="both", expand=True)
        outer, inner = self._card(frame, padx=6, pady=6)
        outer.pack(fill="both", expand=True)
        text = tk.Text(inner, font=("Consolas", 11), wrap="none", width=1,
                       relief="flat", bd=0, bg=CARD, fg=INK,
                       padx=14, pady=12, spacing1=2, spacing3=2)
        text.insert("1.0", CHART_TEXT)
        text.configure(state="disabled")
        scroll = tk.Scrollbar(inner, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        return win

    def _build_converter(self):
        tk = self.tk
        from converter import unicode_to_bijoy, bijoy_to_unicode
        win = self._new_window(f"{APP_NAME_BN} — কনভার্টার", "680x640")
        self._header(win, "কনভার্টার",
                     "ইউনিকোড বাংলা ↔ বিজয় ANSI (SutonnyMJ)", height=84)
        frame = tk.Frame(win, bg=BG, padx=22, pady=8)
        frame.pack(fill="both", expand=True)

        def text_card(title, font):
            self._section(frame, title)
            outer, inner = self._card(frame, padx=10, pady=8)
            outer.pack(fill="x")
            box = tk.Text(inner, height=6, width=1, font=font, wrap="word",
                          relief="flat", bd=0, bg=CARD, fg=INK,
                          insertbackground=ACCENT, padx=6, pady=6)
            box.pack(fill="x")
            return box

        uni = text_card("ইউনিকোড বাংলা", self._f(13))
        ansi = text_card("বিজয় ANSI (SutonnyMJ)", ("SutonnyMJ", 15))

        def to_ansi():
            ansi.delete("1.0", "end")
            ansi.insert("1.0", unicode_to_bijoy(uni.get("1.0", "end-1c")))

        def to_unicode():
            uni.delete("1.0", "end")
            uni.insert("1.0", bijoy_to_unicode(ansi.get("1.0", "end-1c")))

        def copy(widget):
            text = widget.get("1.0", "end-1c")
            clipboard_guard.note_own_write(text)   # v2.1.8 gate
            win.clipboard_clear()
            win.clipboard_append(text)

        row = tk.Frame(frame, bg=BG)
        row.pack(fill="x", pady=(18, 0))
        self._button(row, "ইউনিকোড → বিজয় ANSI", to_ansi,
                     primary=True).pack(side="left", padx=(0, 8))
        self._button(row, "বিজয় ANSI → ইউনিকোড", to_unicode,
                     primary=True).pack(side="left", padx=(0, 8))
        self._button(row, "ANSI কপি",
                     lambda: copy(ansi)).pack(side="left", padx=(0, 8))
        self._button(row, "ইউনিকোড কপি",
                     lambda: copy(uni)).pack(side="left")

        outer, inner = self._card(frame, padx=16, pady=12,
                                  bg=AMBER_BG, border=AMBER_BORDER)
        outer.pack(fill="x", pady=(16, 0))
        tk.Label(inner, text=ANSI_FONT_NOTE, font=self._f(9),
                 fg=AMBER_TEXT, bg=AMBER_BG, wraplength=580,
                 justify="left").pack(anchor="w")
        self._footer(frame)
        return win


_mutex_handle = None  # kept alive for the life of the process


def _wait_for_single_instance(acquire, timeout=15.0, interval=0.25,
                              sleep=None, clock=None):
    """Retry ``acquire`` until it succeeds or ``timeout`` seconds pass.

    Factored out for tests.  During a self-update the old instance may
    still be exiting when the relaunched app starts; without this wait
    the new instance saw the mutex, showed "already running" (or, for
    --background launches, exited silently) and nothing was left running.
    """
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    deadline = clock() + timeout
    while True:
        if acquire():
            return True
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        sleep(min(interval, remaining))


def _try_acquire_mutex():
    """One attempt at the single-instance mutex; True if we own it."""
    global _mutex_handle
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                          wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.CreateMutexW(
            None, False, "KolomKeyboardSingleInstance")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            # Close our duplicate handle before retrying, otherwise the
            # named mutex object stays alive through us even after the
            # old instance exits and every retry would still "exist".
            if handle:
                kernel32.CloseHandle(handle)
            return False
        _mutex_handle = handle
        return True
    except Exception:
        return True


def _single_instance(timeout=15.0):
    """True if we are the first instance (Windows named mutex).

    Waits up to ``timeout`` seconds for a previous instance to finish
    exiting (self-update relaunch race) before giving up.
    """
    return _wait_for_single_instance(_try_acquire_mutex, timeout=timeout)


def main():
    if "--self-test" in sys.argv:
        from selftest import run_self_test
        return run_self_test()[0]
    if sys.platform != "win32":
        print("Kolom Keyboard is a Windows app. "
              "Run the tests (python -m unittest) to check the engine.")
        return 1
    # Hook thread vs UI thread: a short GIL switch interval keeps
    # key handling instant even while the UI is busy.
    try:
        sys.setswitchinterval(0.001)
    except Exception:
        pass
    if not _single_instance():
        # Background launches (autostart, installer [Run], update helper)
        # can legitimately race each other; the winner is already running,
        # so exit silently instead of popping up "already running".
        if "--background" not in sys.argv:
            try:
                import ctypes
                ctypes.WinDLL("user32").MessageBoxW(
                    None, "কলম Keyboard ইতিমধ্যে চলছে (সিস্টেম ট্রে দেখুন)।",
                    APP_NAME_BN, 0x40)
            except Exception:
                pass
        return 0
    try:
        KolomApp().run()
    except Exception as exc:
        # Never die silently: log it and tell the user the real reason.
        log_path = log_app_error("app startup crashed", exc)
        try:
            import ctypes
            ctypes.WinDLL("user32").MessageBoxW(
                None,
                detailed_error("কলম Keyboard চালু হতে পারেনি।",
                               exc, log_path),
                APP_NAME_BN, 0x10)
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

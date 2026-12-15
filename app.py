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
import updater
import voice
from engine import MODES, MODE_LABELS_BN, MODE_LETTERS
from controller import KeyboardController, MAIN_MODES, OPTIONAL_MODES
from suggestions import SuggestionEngine, UserWords, load_words

# ---------------------------------------------------------------------------
# Design tokens -- Design B "সাদা খাতা": warm paper, deep green, red dot
# ---------------------------------------------------------------------------
INK = "#1F2A24"          # ink text
GREEN = "#046A4A"        # primary deep green
GREEN_DARK = "#065F46"
RED = "#DC2626"          # accent dot
INDIGO = GREEN_DARK      # legacy aliases kept for shared helpers
VIOLET = GREEN
ACCENT = GREEN
BG = "#F7F3EA"           # warm paper-white
CARD = "#FFFFFF"
BORDER = "#E7DFCE"       # warm soft border
MUTED = "#7A7568"
SOFT = "#E6F2EC"         # soft green fill
SOFT_HOVER = "#D8EBDF"
BAR_BG = "#FFFFFF"       # white top-bar pill
BAR_BORDER = "#E7DFCE"
BAR_MUTED = "#6B7268"
BAR_HOVER = "#F1EAD9"    # paper hover
AMBER_BG = "#FFFBEB"
AMBER_BORDER = "#FDE68A"
AMBER_TEXT = "#92400E"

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
    ("Tab / 1–5", "সাজেশন বেছে বসাও"),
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
    defaults = {"mode": "bijoy_unicode", "indicator": True,
                "topbar": True, "topbar_x": None, "topbar_y": None,
                "probhat_enabled": False, "phonetic_enabled": False,
                "suggestions_enabled": True,
                "suggestion_number_keys": True, "voice_enabled": True,
                "auto_update": True, "skipped_version": "",
                "last_update_check": 0}
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        defaults.update({k: v for k, v in data.items() if k in defaults})
    except FileNotFoundError:
        pass
    except Exception as exc:
        log_app_error("settings load failed (defaults used)", exc)
    if defaults["mode"] not in MODES:
        defaults["mode"] = "bijoy_unicode"
    return defaults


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
        self.user_words = UserWords.load(os.path.join(
            os.path.dirname(settings_path()), "user_words.json"))
        self.suggester = SuggestionEngine(
            load_words(), user_counts=self.user_words.counts)
        self.controller = KeyboardController(
            self.settings["mode"],
            enabled_modes=self._enabled_modes(),
            suggester=self.suggester,
            suggestions_enabled=self.settings.get(
                "suggestions_enabled", True),
            number_key_suggestions=self.settings.get(
                "suggestion_number_keys", True))
        self.events = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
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
        self._last_click = None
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
        tk.Label(parent, text=title, font=self._f(12, True), fg=INK,
                 bg=BG).pack(anchor="w", pady=(18, 2))
        if subtitle:
            tk.Label(parent, text=subtitle, font=self._f(9), fg=MUTED,
                     bg=BG).pack(anchor="w", pady=(0, 8))

    def _button(self, parent, text, command, primary=False):
        tk = self.tk
        if primary:
            btn = tk.Button(parent, text=text, command=command,
                            font=self._f(10, True), relief="flat", bd=0,
                            padx=16, pady=8, cursor="hand2", takefocus=0,
                            bg=ACCENT, fg="white",
                            activebackground=VIOLET, activeforeground="white")
            self._hover(btn, ACCENT, VIOLET)
        else:
            btn = tk.Button(parent, text=text, command=command,
                            font=self._f(10), relief="flat", bd=0,
                            padx=14, pady=8, cursor="hand2", takefocus=0,
                            bg=SOFT, fg=INDIGO,
                            activebackground=SOFT_HOVER,
                            activeforeground=INDIGO)
            self._hover(btn, SOFT, SOFT_HOVER)
        return btn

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
                             fill=ACCENT if on else "#D1D5DB", outline="")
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
        # Floating top bar (Bijoy Bayanno / Kontho style), shown by default.
        if self.settings.get("topbar", True):
            self.root.after(100, self._show_topbar)
        # First run: show the settings window so the user sees it works,
        # unless started in the background (autostart).
        if "--background" not in sys.argv:
            self.root.after(300, lambda: self._open_window("settings"))
        self.root.mainloop()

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
        self.root.after(30, self._poll_events)

    def _on_mode_changed(self, mode):
        self.settings["mode"] = mode
        save_settings(self.settings)
        self._hide_dropdown()
        self._show_suggestions([])
        self._refresh_tray()
        self._refresh_topbar()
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
        try:
            # Spawns the detached helper only; the installer itself runs
            # after this process is fully gone (see updater.py).
            updater.launch_installer(path)
        except Exception as exc:
            log_path = updater.log_update_error(
                f"helper spawn failed; staying on v{APP_VERSION}", exc)
            self._update_message(detailed_error(
                "ইনস্টলার চালু করা যায়নি।", exc, log_path), error=True)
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

    # -- top bar (compact, 34px) ---------------------------------------------
    def _build_topbar(self):
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        canvas, bar, wid = self._shell(win)
        bar.configure(bg=BAR_BG)

        logo = tk.Label(bar, text="ক", font=self._f(11, True), fg="white",
                        bg=GREEN, width=2)
        logo.pack(side="left", padx=(0, 6), ipady=0)

        self._mode_dot = tk.Label(bar, text="●", font=self._f(8),
                                  fg=_hex(MODE_COLORS["bijoy_unicode"]),
                                  bg=BAR_BG, cursor="hand2")
        self._mode_dot.pack(side="left", padx=(0, 0))
        self._mode_dot.bind("<Button-1>", lambda e: self._toggle_dropdown())
        self._dropdown_btn = tk.Button(
            bar, text="", font=self._f(9, True), relief="flat", bd=0,
            padx=6, pady=2, takefocus=0, cursor="hand2", anchor="w",
            bg=BAR_BG, fg=INK, activebackground=BAR_HOVER,
            activeforeground=INK, command=self._toggle_dropdown)
        self._dropdown_btn.pack(side="left")
        self._hover(self._dropdown_btn, BAR_BG, BAR_HOVER)

        keycap = tk.Label(bar, text="F12", font=("Consolas", 8, "bold"),
                          fg=BAR_MUTED, bg="#FAF8F2", padx=4,
                          highlightthickness=1, highlightbackground="#D9D4C5")
        keycap.pack(side="left", padx=(4, 6))
        tk.Frame(bar, bg=BORDER, width=1, height=16).pack(
            side="left", padx=(0, 4))

        self._mic_btn = tk.Button(
            bar, text="🎙", font=("Segoe UI Emoji", 10), relief="flat",
            bd=0, padx=5, pady=0, takefocus=0, cursor="hand2", bg=BAR_BG,
            fg=BAR_MUTED, activebackground=BAR_HOVER,
            activeforeground=RED, command=self._toggle_voice)
        self._mic_btn.pack(side="left", padx=1)
        self._mic_btn.bind(
            "<Enter>", lambda e: self._mic_btn.configure(bg=BAR_HOVER))
        self._mic_btn.bind(
            "<Leave>", lambda e: self._refresh_mic_btn())
        symbols = (("⇄", "converter"), ("⌨", "chart"), ("⚙", "settings"))
        for symbol, action in symbols:
            btn = tk.Button(bar, text=symbol, font=("Segoe UI Symbol", 10),
                            relief="flat", bd=0, padx=5, pady=0,
                            takefocus=0, cursor="hand2", bg=BAR_BG,
                            fg=BAR_MUTED, activebackground=BAR_HOVER,
                            activeforeground=INK,
                            command=(lambda a: lambda: self._open_window(a))(action))
            btn.pack(side="left", padx=1)
            btn.bind("<Enter>", lambda e, b=btn: b.configure(bg=BAR_HOVER, fg=INK))
            btn.bind("<Leave>", lambda e, b=btn: b.configure(bg=BAR_BG, fg=BAR_MUTED))
        hide = tk.Button(bar, text="—", font=self._f(10, True), relief="flat",
                         bd=0, padx=5, pady=0, takefocus=0, cursor="hand2",
                         bg=BAR_BG, fg=BAR_MUTED, activebackground=BAR_HOVER,
                         activeforeground=INK,
                         command=lambda: self._set_topbar_visible(False))
        hide.pack(side="left", padx=1)
        hide.bind("<Enter>", lambda e: hide.configure(bg=BAR_HOVER, fg=INK))
        hide.bind("<Leave>", lambda e: hide.configure(bg=BAR_BG, fg=BAR_MUTED))

        self._topbar_canvas = canvas
        self._topbar_shell = (bar, wid)
        self._topbar = win
        self._topbar_size()

        # Drag by the logo / F12 key / bar background; position remembered.
        for widget in (canvas, bar, logo, keycap):
            widget.bind("<ButtonPress-1>", self._topbar_drag_start)
            widget.bind("<B1-Motion>", self._topbar_drag_move)
            widget.bind("<ButtonRelease-1>", self._topbar_drag_end)

        win.update_idletasks()
        x, y = self.settings.get("topbar_x"), self.settings.get("topbar_y")
        if not isinstance(x, int) or not isinstance(y, int):
            x = max(0, (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2)
            y = 8
        win.geometry(f"+{x}+{y}")
        # Clicking the bar must never steal focus from Word/Chrome.
        self._make_no_activate(win)

    def _topbar_size(self):
        """(Re)draw the pill background to fit the bar's current content."""
        bar, wid = self._topbar_shell
        canvas = self._topbar_canvas
        canvas.delete("pill")
        width, height = self._finish_shell(
            canvas, bar, wid, 17, 5, 3, fill=BAR_BG, border=BAR_BORDER)
        self._topbar.geometry(f"{width}x{height}")

    def _topbar_choose(self, mode):
        self.controller.set_mode(mode)
        self._on_mode_changed(mode)

    def _refresh_topbar(self):
        if self._dropdown_btn is not None:
            try:
                self._mode_dot.configure(
                    fg=_hex(MODE_COLORS[self.controller.mode]))
                self._dropdown_btn.configure(
                    text=TOPBAR_LABELS[self.controller.mode], fg=INK)
                self._refresh_mic_btn()
                self._topbar_size()
            except Exception:
                pass

    # -- mode dropdown menu --------------------------------------------------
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
        for index in range(5):
            row = tk.Frame(card, bg=CARD, cursor="hand2",
                           height=self._SUGGESTION_ROW_H)
            row.pack(fill="x")
            row.pack_propagate(False)
            num = tk.Label(row, text=f"{index + 1}.",
                           font=("Consolas", 9, "bold"), fg=BAR_MUTED,
                           bg=CARD, width=3, anchor="e")
            num.pack(side="left", padx=(6, 2))
            label = tk.Label(row, text="", font=self._f(11), fg=INK,
                             bg=CARD, anchor="w", padx=4)
            label.pack(side="left", fill="x", expand=True)
            rows.append((row, num, label))
            for widget in (row, num, label):
                widget.bind("<Button-1>", (lambda i: lambda e:
                            self._accept_suggestion(i))(index))
                widget.bind("<Enter>", (lambda i: lambda e:
                            self._preview_suggestion(i))(index))
        divider = tk.Frame(card, bg=BORDER, height=1)
        divider.pack(fill="x", pady=(3, 0))
        footer = tk.Label(
            card,
            text="↑↓ লেখা বদলাবে · Enter সেন্ড · Tab/1–5 বসান · Esc ফেরত",
            font=self._f(8), fg=MUTED, bg=CARD, anchor="w",
            padx=10, pady=3)
        footer.pack(fill="x")
        self._suggestion_pill = win
        self._suggestion_rows = rows
        self._suggestion_shell = (canvas, card, wid)
        self._suggestion_footer = divider   # rows pack before this
        self._suggestion_painted = [None] * 5
        self._make_no_activate(win)
        return win

    def _paint_suggestions(self, active, count, ansi):
        """Highlight update in place; rows whose paint state did
        not change are not reconfigured at all."""
        for i, (row, num, label) in enumerate(self._suggestion_rows):
            if i >= count:
                continue
            state = (i == active, ansi)
            if self._suggestion_painted[i] == state:
                continue
            self._suggestion_painted[i] = state
            bg = SOFT if i == active else CARD
            row.configure(bg=bg)
            num.configure(bg=bg,
                          fg=GREEN if i == active else BAR_MUTED)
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
        """5-row numbered popup (সাদা খাতা theme): row 1 raw
        English keystrokes ("rfv" for পার, even in Unicode mode),
        row 2 the exact typed word (highlighted first), rows 3-5
        dictionary suggestions; pure digits show 2 rows ("123" /
        "১২৩", v1.6.9).  Arrow/hover live-replaces the word in
        the text; click accepts; the window never takes focus
        (no-activate) and is reused, never recreated (v1.6.9)."""
        words = list(words[:5])
        pill = self._suggestion_pill
        if not words:
            if pill is not None and pill.winfo_exists() \
                    and pill.winfo_viewable():
                pill.withdraw()
            self._suggestion_state = None
            self._suggestion_pos = None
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
        prev_count = len(self._suggestion_state[0]) \
            if self._suggestion_state else 0
        self._suggestion_state = state
        # Update row labels in place; pack/unpack only when the
        # row count changes (word 5 rows <-> number 2 rows).
        for i, (row, _num, label) in enumerate(self._suggestion_rows):
            if i < len(words):
                if label.cget("text") != words[i]:
                    label.configure(text=words[i])
                if i >= prev_count:
                    row.pack(fill="x", before=self._suggestion_footer)
            elif i < prev_count:
                row.pack_forget()
                self._suggestion_painted[i] = None
        self._paint_suggestions(highlight, len(words), ansi)
        # Size: fixed width; height only from row count.  The
        # rounded shell is redrawn only when the size changes.
        width = self._SUGGESTION_WIDTH
        height = 34 + self._SUGGESTION_ROW_H * len(words)
        size_changed = (width, height) != self._suggestion_size
        if size_changed:
            self._suggestion_size = (width, height)
            canvas, card, wid = self._suggestion_shell
            canvas.configure(width=width, height=height)
            canvas.delete("pill")
            poly = self._round_rect(canvas, 0, 0, width - 1,
                                    height - 1, 10, fill=CARD,
                                    outline=BORDER, tags="pill")
            canvas.tag_lower(poly)
            canvas.coords(wid, 10, 4)
            card.configure(width=width - 20, height=height - 8)
            card.pack_propagate(False)
        # Position: follow the caret, but only actually move the
        # window when the target moved (or it was hidden/resized).
        screen_w = pill.winfo_screenwidth()
        screen_h = pill.winfo_screenheight()
        pos = None
        try:
            from win_hook import caret_screen_pos
            pos = caret_screen_pos()
        except Exception:
            pos = None
        if pos is None and self._last_click is not None \
                and time.time() - self._last_click[2] < 180:
            # App exposes no caret (Chrome etc.): use where they last clicked.
            pos = (self._last_click[0], self._last_click[1] + 14)
        if pos is not None:
            x, y = pos[0], pos[1] + 6
            if y + height > screen_h - 8:      # no room below: flip above
                y = pos[1] - height - 30
        elif self._topbar is not None and self._topbar.winfo_exists() \
                and self._topbar.winfo_viewable():
            x = self._topbar.winfo_x()
            y = self._topbar.winfo_y() + self._topbar.winfo_height() + 6
        else:
            x = max(0, (screen_w - width) // 2)
            y = 64
        x = max(0, min(x, screen_w - width - 4))
        y = max(0, min(y, screen_h - height - 4))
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
            pill.deiconify()
            pill.lift()

    def _preview_suggestion(self, index):
        # Hover = same live replace as arrow keys (v1.6.8).
        if self._suggestion_state is None:
            return
        words, _highlight, ansi = self._suggestion_state
        if not (0 <= index < len(words)):
            return
        decision = self.controller.preview_suggestion(index)
        self._suggestion_state = (words, index, ansi)
        self._paint_suggestions(index, len(words), ansi)
        if decision is not None and decision.get("jobs") \
                and self.hook is not None:
            self.hook.enqueue(decision)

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
        # Close the dropdown when clicking anywhere outside it/top bar.
        for win in (self._dropdown, self._topbar):
            if win is not None and win.winfo_exists() \
                    and win.winfo_viewable():
                wx, wy = win.winfo_x(), win.winfo_y()
                if wx <= x <= wx + win.winfo_width() \
                        and wy <= y <= wy + win.winfo_height():
                    return
        self._hide_dropdown()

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
        self.settings["topbar_x"] = self._topbar.winfo_x()
        self.settings["topbar_y"] = self._topbar.winfo_y()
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
        tk.Label(footer, text=f"ডেভেলপার: {DEVELOPER_NAME}",
                 font=self._f(10, True), fg=INK, bg=BG).pack()
        link = tk.Label(footer, text=DEVELOPER_URL,
                        font=self._f(9), fg=ACCENT, bg=BG, cursor="hand2")
        link.pack(pady=(1, 0))
        link.bind("<Button-1>", lambda e: webbrowser.open(DEVELOPER_URL))
        link.bind("<Enter>", lambda e: link.configure(fg=VIOLET))
        link.bind("<Leave>", lambda e: link.configure(fg=ACCENT))

    def _build_settings(self):
        tk = self.tk
        win = self._new_window(f"{APP_NAME_BN} — সেটিংস", "580x760")
        self._header(win, APP_NAME_BN,
                     "বিজয় · প্রভাত · ফোনেটিক — এক অ্যাপেই সব বাংলা টাইপিং")
        body = self._scrollable(win)
        frame = tk.Frame(body, bg=BG, padx=22, pady=4)
        frame.pack(fill="both", expand=True)

        # --- mode cards ---------------------------------------------------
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

        # --- toggles ---------------------------------------------------------
        self._section(frame, "সেটিংস")
        outer, inner = self._card(frame, padx=16, pady=8)
        outer.pack(fill="x")

        probhat_var = tk.BooleanVar(
            value=self.settings.get("probhat_enabled", False))
        phonetic_var = tk.BooleanVar(
            value=self.settings.get("phonetic_enabled", False))
        suggestions_var = tk.BooleanVar(
            value=self.settings.get("suggestions_enabled", True))
        number_keys_var = tk.BooleanVar(
            value=self.settings.get("suggestion_number_keys", True))
        topbar_var = tk.BooleanVar(value=self.settings.get("topbar", True))
        win._topbar_var = topbar_var
        indicator_var = tk.BooleanVar(
            value=self.settings.get("indicator", True))
        autostart_var = tk.BooleanVar(value=autostart_enabled())

        def toggle_indicator():
            self.settings["indicator"] = indicator_var.get()
            save_settings(self.settings)

        def toggle_autostart():
            set_autostart(autostart_var.get())
            self._refresh_tray()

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

        def toggle_suggestions():
            self.settings["suggestions_enabled"] = suggestions_var.get()
            save_settings(self.settings)
            decision = self.controller.set_suggestions_enabled(
                suggestions_var.get())
            if not suggestions_var.get():
                # Restores typed word if a preview was on screen.
                if decision.get("jobs") and self.hook is not None:
                    self.hook.enqueue(decision)
                self._show_suggestions([])

        def toggle_number_keys():
            self.settings["suggestion_number_keys"] = \
                number_keys_var.get()
            save_settings(self.settings)
            self.controller.number_key_suggestions = \
                number_keys_var.get()

        autoupd_var = tk.BooleanVar(
            value=self.settings.get("auto_update", True))

        def toggle_autoupd():
            self.settings["auto_update"] = autoupd_var.get()
            save_settings(self.settings)

        redraws = [
            self._switch_row(inner, "প্রভাত মোড",
                             "টপ বারের ড্রপডাউনে যোগ করুন", probhat_var,
                             toggle_optional),
            self._switch_row(inner, "ফোনেটিক মোড",
                             "টপ বারের ড্রপডাউনে যোগ করুন", phonetic_var,
                             toggle_optional),
            self._switch_row(inner, "শব্দ সাজেশন",
                             "৫ সারির তালিকা · ↑↓ লেখা বদলাবে, "
                             "Enter সেন্ড",
                             suggestions_var, toggle_suggestions),
            self._switch_row(inner, "সংখ্যা কী দিয়ে সাজেশন",
                             "পপআপ খোলা থাকলে 1–5 চাপলেই ওই শব্দ "
                             "বসবে (বন্ধ থাকলে সংখ্যা টাইপ হবে)",
                             number_keys_var, toggle_number_keys),
            self._switch_row(inner, "টপ বার",
                             "স্ক্রিনের উপরে ভাসমান মোড বার", topbar_var,
                             lambda: self._set_topbar_visible(
                                 topbar_var.get())),
            self._switch_row(inner, "মোড নির্দেশক",
                             "মোড বদলালে স্ক্রিনের কোণে ছোট পিল দেখাও",
                             indicator_var, toggle_indicator),
            self._switch_row(inner, "অটো-স্টার্ট",
                             "Windows চালুর সঙ্গে কলম চালু হোক",
                             autostart_var, toggle_autostart),
            self._switch_row(inner, "স্বয়ংক্রিয় আপডেট",
                             f"নতুন সংস্করণ এলে জানাবে · বর্তমান v{APP_VERSION}",
                             autoupd_var, toggle_autoupd),
        ]
        self._button(inner, "এখনই আপডেট চেক করুন",
                     lambda: self._start_update_check(manual=True)
                     ).pack(anchor="w", pady=(10, 0))
        win._refresh_switches = lambda: [r() for r in redraws]

        # --- voice typing ------------------------------------------------------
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
            wraplength=480, padx=10, pady=6)
        if self._voice_test_result:
            voice_test_result.pack(fill="x", pady=(2, 6))
        voice_privacy = tk.Label(
            inner,
            text="গোপনীয়তা: অডিও আপনার PC-র বাইরে যায় না — মডেল "
                 "ডাউনলোডের পর ভয়েস টাইপিং সম্পূর্ণ অফলাইন।\n"
                 "কমান্ড: দাঁড়ি (।) · কমা (,) · প্রশ্ন চিহ্ন (?) · "
                 "নতুন লাইন · নতুন অনুচ্ছেদ। Esc দিলে বাতিল।",
            font=self._f(9), fg=MUTED, bg=CARD, wraplength=480,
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

        # --- shortcuts ---------------------------------------------------------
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

        # --- ANSI note ---------------------------------------------------------
        outer, inner = self._card(frame, padx=16, pady=12,
                                  bg=AMBER_BG, border=AMBER_BORDER)
        outer.pack(fill="x", pady=(16, 0))
        tk.Label(inner, text=ANSI_FONT_NOTE, font=self._f(9),
                 fg=AMBER_TEXT, bg=AMBER_BG, wraplength=480,
                 justify="left").pack(anchor="w")

        self._footer(frame)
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
            win.clipboard_clear()
            win.clipboard_append(widget.get("1.0", "end-1c"))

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

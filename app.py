"""Kolom Keyboard -- Windows tray app (Tkinter UI + pystray tray).

Threads:
  main thread   Tkinter (hidden root, indicator pill, windows)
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
import webbrowser

from version import (APP_NAME, APP_NAME_BN, APP_VERSION, DEVELOPER_NAME,
                     DEVELOPER_URL)
from engine import MODES, MODE_LABELS_BN, MODE_LETTERS
from controller import KeyboardController

MODE_COLORS = {
    "english": (107, 114, 128),     # gray
    "bijoy_unicode": (63, 58, 183),  # indigo
    "bijoy_ansi": (194, 65, 12),     # burnt orange
    "probhat": (13, 148, 136),       # teal
    "phonetic": (22, 163, 74),       # green
}
TOPBAR_LABELS = {
    "english": "ইংরেজি",
    "bijoy_unicode": "বিজয় ইউনিকোড",
    "bijoy_ansi": "বিজয় ANSI",
    "probhat": "প্রভাত",
    "phonetic": "ফোনেটিক",
}
SHORTCUTS_TEXT = (
    "F12 — ইংরেজি ↔ বাংলা টগল\n"
    "Ctrl+Alt+E — ইংরেজি        Ctrl+Alt+U — বিজয় (ইউনিকোড)\n"
    "Ctrl+Alt+B — বিজয় (ANSI)   Ctrl+Alt+P — প্রভাত\n"
    "Ctrl+Alt+F — ফোনেটিক       Ctrl+Alt+1..5 — একই ক্রমে মোড"
)
ANSI_FONT_NOTE = ("নোট: বিজয় (ANSI) মোডে লেখা SutonnyMJ এনকোডিংয়ে ওঠে। "
                  "Word-এ বাংলা দেখতে PC-তে SutonnyMJ ফন্ট ইনস্টল থাকতে হবে "
                  "(ফন্টটি লাইসেন্সের কারণে অ্যাপের সঙ্গে দেওয়া হয়নি)।")


def settings_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "KolomKeyboard")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "settings.json")


def load_settings():
    defaults = {"mode": "bijoy_unicode", "indicator": True,
                "topbar": True, "topbar_x": None, "topbar_y": None}
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        defaults.update({k: v for k, v in data.items() if k in defaults})
    except Exception:
        pass
    if defaults["mode"] not in MODES:
        defaults["mode"] = "bijoy_unicode"
    return defaults


def save_settings(settings):
    try:
        with open(settings_path(), "w", encoding="utf-8") as fh:
            json.dump(settings, fh, ensure_ascii=False, indent=2)
    except Exception:
        pass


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
    except Exception:
        return False


def tray_image(mode):
    from PIL import Image, ImageDraw, ImageFont
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([2, 2, size - 3, size - 3], radius=14,
                           fill=MODE_COLORS[mode] + (255,))
    try:
        font = ImageFont.truetype("arialbd.ttf", 36)
    except Exception:
        font = ImageFont.load_default()
    draw.text((size / 2, size / 2), MODE_LETTERS[mode], font=font,
              fill=(255, 255, 255, 255), anchor="mm")
    return img


class KolomApp:
    def __init__(self):
        import tkinter as tk
        self.tk = tk
        self.settings = load_settings()
        self.controller = KeyboardController(self.settings["mode"])
        self.events = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(APP_NAME_BN)
        try:
            self.root.iconbitmap(self._icon_path())
        except Exception:
            pass
        self._windows = {}
        self._indicator = None
        self._indicator_after = None
        self._topbar = None
        self._topbar_buttons = {}
        self._topbar_drag = None
        self.tray = None
        self.hook = None

    @staticmethod
    def _icon_path():
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(base, "kolom.ico")

    # -- lifecycle ---------------------------------------------------------
    def run(self):
        from win_hook import HookService
        self.hook = HookService(
            self.controller,
            on_mode_change=lambda mode: self.events.put(("mode", mode)),
            on_error=lambda msg: self.events.put(("error", msg)))
        self.hook.start()
        threading.Thread(target=self._run_tray, daemon=True,
                         name="kolom-tray").start()
        self.root.after(80, self._poll_events)
        # Floating top bar (Bijoy Bayanno / Kontho style), shown by default.
        if self.settings.get("topbar", True):
            self.root.after(100, self._show_topbar)
        # First run: show the settings window so the user sees it works,
        # unless started in the background (autostart).
        if "--background" not in sys.argv:
            self.root.after(300, lambda: self._open_window("settings"))
        self.root.mainloop()

    def quit(self):
        save_settings(self.settings)
        if self.hook:
            self.hook.stop()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.after(0, self.root.destroy)

    # -- tray ----------------------------------------------------------------
    def _run_tray(self):
        import pystray
        menu = pystray.Menu(
            *[pystray.MenuItem(
                MODE_LABELS_BN[mode],
                (lambda m: lambda icon, item: self.events.put(("set_mode", m)))(mode),
                checked=(lambda m: lambda item: self.controller.mode == m)(mode),
                radio=True)
              for mode in MODES],
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "টপ বার দেখাও/লুকাও",
                lambda icon, item: self.events.put(("topbar_toggle", None)),
                checked=lambda item: bool(self.settings.get("topbar", True))),
            pystray.MenuItem("লেআউট চার্ট",
                             lambda icon, item: self.events.put(("open", "chart"))),
            pystray.MenuItem("কনভার্টার (ইউনিকোড ↔ বিজয়)",
                             lambda icon, item: self.events.put(("open", "converter"))),
            pystray.MenuItem("সেটিংস",
                             lambda icon, item: self.events.put(("open", "settings"))),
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
        self.tray = pystray.Icon(
            "kolom-keyboard", tray_image(self.controller.mode),
            f"{APP_NAME_BN} — {MODE_LABELS_BN[self.controller.mode]}", menu)
        self.tray.run()

    def _refresh_tray(self):
        if self.tray:
            try:
                self.tray.icon = tray_image(self.controller.mode)
                self.tray.title = (f"{APP_NAME_BN} — "
                                   f"{MODE_LABELS_BN[self.controller.mode]}")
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
                elif kind == "error":
                    from tkinter import messagebox
                    messagebox.showerror(APP_NAME_BN, payload)
                elif kind == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        self.root.after(80, self._poll_events)

    def _on_mode_changed(self, mode):
        self.settings["mode"] = mode
        save_settings(self.settings)
        self._refresh_tray()
        self._refresh_topbar()
        if self.settings.get("indicator", True):
            self._show_indicator(mode)
        win = self._windows.get("settings")
        if win is not None and win.winfo_exists() and hasattr(win, "_mode_var"):
            win._mode_var.set(mode)

    # -- floating mode indicator ----------------------------------------------
    def _show_indicator(self, mode):
        tk = self.tk
        if self._indicator is None or not self._indicator.winfo_exists():
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            label = tk.Label(win, text="", font=("Nirmala UI", 13, "bold"),
                             fg="white", padx=18, pady=8)
            label.pack()
            win._label = label
            self._indicator = win
            self._make_no_activate(win)
        win = self._indicator
        color = "#%02x%02x%02x" % MODE_COLORS[mode]
        win.configure(bg=color)
        win._label.configure(bg=color, text=MODE_LABELS_BN[mode])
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
        self._refresh_tray()
        win = self._windows.get("settings")
        if win is not None and win.winfo_exists() and hasattr(win, "_topbar_var"):
            win._topbar_var.set(bool(visible))

    def _show_topbar(self):
        if self._topbar is None or not self._topbar.winfo_exists():
            self._build_topbar()
        self._refresh_topbar()
        self._topbar.deiconify()
        self._topbar.lift()

    def _build_topbar(self):
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#d0d3e8")  # 1px border via padding below
        bar = tk.Frame(win, bg="white", padx=6, pady=4)
        bar.pack(fill="both", expand=True, padx=1, pady=1)

        logo = tk.Label(bar, text="ক", font=("Nirmala UI", 14, "bold"),
                        fg="white", bg="#3f3ab7", padx=8, pady=1)
        logo.pack(side="left")
        name = tk.Label(bar, text="কলম", font=("Nirmala UI", 11, "bold"),
                        fg="#1e1b4b", bg="white", padx=6)
        name.pack(side="left")

        self._topbar_buttons = {}
        for mode in MODES:
            btn = tk.Button(
                bar, text=TOPBAR_LABELS[mode],
                font=("Nirmala UI", 10), relief="flat", bd=0,
                padx=9, pady=4, takefocus=0, cursor="hand2",
                command=(lambda m: lambda: self._topbar_choose(m))(mode))
            btn.pack(side="left", padx=1)
            self._topbar_buttons[mode] = btn

        for text, action in (("কনভার্টার", "converter"),
                             ("চার্ট", "chart"),
                             ("সেটিংস", "settings")):
            tk.Button(bar, text=text, font=("Nirmala UI", 10),
                      relief="flat", bd=0, padx=8, pady=4, takefocus=0,
                      cursor="hand2", bg="white", fg="#3f3ab7",
                      activebackground="#eef0fa",
                      command=(lambda a: lambda: self._open_window(a))(action)
                      ).pack(side="left", padx=1)
        tk.Button(bar, text="—", font=("Nirmala UI", 11, "bold"),
                  relief="flat", bd=0, padx=8, pady=4, takefocus=0,
                  cursor="hand2", bg="white", fg="#555555",
                  activebackground="#eef0fa",
                  command=lambda: self._set_topbar_visible(False)
                  ).pack(side="left", padx=1)

        # Drag by the logo / name / bar background; position is remembered.
        for widget in (bar, logo, name):
            widget.bind("<ButtonPress-1>", self._topbar_drag_start)
            widget.bind("<B1-Motion>", self._topbar_drag_move)
            widget.bind("<ButtonRelease-1>", self._topbar_drag_end)

        win.update_idletasks()
        x, y = self.settings.get("topbar_x"), self.settings.get("topbar_y")
        if not isinstance(x, int) or not isinstance(y, int):
            x = max(0, (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2)
            y = 8
        win.geometry(f"+{x}+{y}")
        self._topbar = win
        # Clicking the bar must never steal focus from Word/Chrome.
        self._make_no_activate(win)

    def _topbar_choose(self, mode):
        self.controller.set_mode(mode)
        self._on_mode_changed(mode)

    def _refresh_topbar(self):
        if self._topbar is None or not self._topbar.winfo_exists():
            return
        for mode, btn in self._topbar_buttons.items():
            if mode == self.controller.mode:
                color = "#%02x%02x%02x" % MODE_COLORS[mode]
                btn.configure(bg=color, fg="white",
                              activebackground=color, activeforeground="white",
                              font=("Nirmala UI", 10, "bold"))
            else:
                btn.configure(bg="#eef0fa", fg="#222222",
                              activebackground="#e2e5f5",
                              activeforeground="#222222",
                              font=("Nirmala UI", 10))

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
        try:
            win.iconbitmap(self._icon_path())
        except Exception:
            pass
        return win

    def _build_settings(self):
        tk = self.tk
        win = self._new_window(f"{APP_NAME_BN} — সেটিংস", "460x640")
        frame = tk.Frame(win, padx=18, pady=14)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text=f"{APP_NAME_BN}  v{APP_VERSION}",
                 font=("Nirmala UI", 16, "bold")).pack(anchor="w")
        tk.Label(frame, text="টাইপিং মোড বেছে নিন (F12 দিয়ে যেকোনো সময় বদলানো যায়):",
                 font=("Nirmala UI", 10)).pack(anchor="w", pady=(10, 4))
        mode_var = tk.StringVar(value=self.controller.mode)
        win._mode_var = mode_var

        def choose():
            self.controller.set_mode(mode_var.get())
            self._on_mode_changed(mode_var.get())

        for mode in MODES:
            tk.Radiobutton(frame, text=MODE_LABELS_BN[mode], value=mode,
                           variable=mode_var, command=choose,
                           font=("Nirmala UI", 11)).pack(anchor="w")

        indicator_var = tk.BooleanVar(value=self.settings.get("indicator", True))

        def toggle_indicator():
            self.settings["indicator"] = indicator_var.get()
            save_settings(self.settings)

        tk.Checkbutton(frame, text="মোড বদলালে স্ক্রিনে ছোট নির্দেশক দেখাও",
                       variable=indicator_var, command=toggle_indicator,
                       font=("Nirmala UI", 10)).pack(anchor="w", pady=(10, 0))
        topbar_var = tk.BooleanVar(value=self.settings.get("topbar", True))
        win._topbar_var = topbar_var
        tk.Checkbutton(frame, text="স্ক্রিনের উপরে টপ বার দেখাও",
                       variable=topbar_var,
                       command=lambda: self._set_topbar_visible(topbar_var.get()),
                       font=("Nirmala UI", 10)).pack(anchor="w")
        autostart_var = tk.BooleanVar(value=autostart_enabled())

        def toggle_autostart():
            set_autostart(autostart_var.get())
            self._refresh_tray()

        tk.Checkbutton(frame, text="Windows চালুর সঙ্গে অটো-স্টার্ট",
                       variable=autostart_var, command=toggle_autostart,
                       font=("Nirmala UI", 10)).pack(anchor="w")

        tk.Label(frame, text="এখানে ক্লিক করে টাইপ করে টেস্ট করুন:",
                 font=("Nirmala UI", 11, "bold")).pack(anchor="w", pady=(14, 2))
        test_box = tk.Text(frame, height=2, font=("Nirmala UI", 13),
                           wrap="word")
        test_box.pack(fill="x")
        tk.Label(frame, text="বিজয় মোডে g f m f v চাপলে ‘আমার’ আসার কথা। "
                             "না এলে ট্রে আইকন থেকে মোড বদলে আবার দেখুন।",
                 font=("Nirmala UI", 9), fg="#555555").pack(anchor="w",
                                                            pady=(2, 0))
        tk.Label(frame, text="শর্টকাট:", font=("Nirmala UI", 11, "bold")
                 ).pack(anchor="w", pady=(14, 2))
        tk.Label(frame, text=SHORTCUTS_TEXT, font=("Nirmala UI", 10),
                 justify="left").pack(anchor="w")
        tk.Label(frame, text=ANSI_FONT_NOTE, font=("Nirmala UI", 9),
                 wraplength=420, justify="left", fg="#555555"
                 ).pack(anchor="w", pady=(12, 0))
        link = tk.Label(frame, text=f"ডেভেলপার: {DEVELOPER_NAME} — {DEVELOPER_URL}",
                        font=("Nirmala UI", 10, "underline"), fg="#3f3ab7",
                        cursor="hand2")
        link.pack(anchor="w", pady=(14, 0))
        link.bind("<Button-1>", lambda e: webbrowser.open(DEVELOPER_URL))
        return win

    def _build_chart(self):
        tk = self.tk
        from chart_text import CHART_TEXT
        win = self._new_window(f"{APP_NAME_BN} — লেআউট চার্ট", "640x620")
        text = tk.Text(win, font=("Consolas", 11), wrap="none",
                       padx=14, pady=12)
        text.insert("1.0", CHART_TEXT)
        text.configure(state="disabled")
        scroll = tk.Scrollbar(win, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        return win

    def _build_converter(self):
        tk = self.tk
        from converter import unicode_to_bijoy, bijoy_to_unicode
        win = self._new_window(f"{APP_NAME_BN} — কনভার্টার", "640x560")
        frame = tk.Frame(win, padx=16, pady=12)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="ইউনিকোড বাংলা:", font=("Nirmala UI", 11, "bold")
                 ).pack(anchor="w")
        uni = tk.Text(frame, height=7, font=("Nirmala UI", 12), wrap="word")
        uni.pack(fill="x", pady=(2, 8))
        tk.Label(frame, text="বিজয় ANSI (SutonnyMJ):",
                 font=("Nirmala UI", 11, "bold")).pack(anchor="w")
        ansi = tk.Text(frame, height=7, font=("SutonnyMJ", 14), wrap="word")
        ansi.pack(fill="x", pady=(2, 8))

        def to_ansi():
            ansi.delete("1.0", "end")
            ansi.insert("1.0", unicode_to_bijoy(uni.get("1.0", "end-1c")))

        def to_unicode():
            uni.delete("1.0", "end")
            uni.insert("1.0", bijoy_to_unicode(ansi.get("1.0", "end-1c")))

        def copy(widget):
            win.clipboard_clear()
            win.clipboard_append(widget.get("1.0", "end-1c"))

        row = tk.Frame(frame)
        row.pack(fill="x")
        tk.Button(row, text="ইউনিকোড → বিজয় ANSI", command=to_ansi,
                  font=("Nirmala UI", 10)).pack(side="left", padx=(0, 6))
        tk.Button(row, text="বিজয় ANSI → ইউনিকোড", command=to_unicode,
                  font=("Nirmala UI", 10)).pack(side="left", padx=(0, 6))
        tk.Button(row, text="ANSI কপি", command=lambda: copy(ansi),
                  font=("Nirmala UI", 10)).pack(side="left", padx=(0, 6))
        tk.Button(row, text="ইউনিকোড কপি", command=lambda: copy(uni),
                  font=("Nirmala UI", 10)).pack(side="left")
        tk.Label(frame, text=ANSI_FONT_NOTE, font=("Nirmala UI", 9),
                 wraplength=600, justify="left", fg="#555555"
                 ).pack(anchor="w", pady=(12, 0))
        return win


_mutex_handle = None  # kept alive for the life of the process


def _single_instance():
    """True if we are the first instance (Windows named mutex)."""
    global _mutex_handle
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                          wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        _mutex_handle = kernel32.CreateMutexW(
            None, False, "KolomKeyboardSingleInstance")
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def main():
    if sys.platform != "win32":
        print("Kolom Keyboard is a Windows app. "
              "Run the tests (python -m unittest) to check the engine.")
        return 1
    if not _single_instance():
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
    except Exception:
        # Never die silently: log it and tell the user where the log is.
        import traceback
        log_path = os.path.join(os.path.dirname(settings_path()),
                                "kolom-error.log")
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(traceback.format_exc() + "\n")
        except Exception:
            pass
        try:
            import ctypes
            ctypes.WinDLL("user32").MessageBoxW(
                None,
                "কলম Keyboard চালু হতে পারেনি।\n"
                f"এরর লগ: {log_path}\n"
                "এই ফাইলটা ডেভেলপারকে পাঠান।",
                APP_NAME_BN, 0x10)
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

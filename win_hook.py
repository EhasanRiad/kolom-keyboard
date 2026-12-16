"""Windows global keyboard/mouse hook + synthesized input (ctypes).

Windows-only module; imported lazily by app.py so the engine and
controller stay importable (and testable) on Linux.

Design notes:
- WH_KEYBOARD_LL + WH_MOUSE_LL in one thread with a message loop.
- Injected events (LLKHF_INJECTED) are ignored, so our own
  synthesized output never feeds back into the engine.
- All output goes through a worker queue executed in order; the
  controller suppresses physical keys whose output is queued, so a
  fast Space/Enter can never overtake the word being composed.
- Text is sent with SendInput + KEYEVENTF_UNICODE (works in Word,
  Chrome, Notepad...); backspaces and Enter/Tab as virtual keys.
"""

import ctypes
import os
import queue
import threading
from ctypes import wintypes

import fast_insert

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0104, 0x0105
WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN = 0x0201, 0x0204, 0x0207
LLKHF_INJECTED = 0x10
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_SHIFT, VK_CONTROL, VK_MENU, VK_CAPITAL = 0x10, 0x11, 0x12, 0x14
VK_BACK = 0x08


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("hwnd", wintypes.HWND),
                ("wHitTestCode", wintypes.UINT),
                ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT),
                ("padding", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                              wintypes.WPARAM, wintypes.LPARAM)

user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC,
                                     wintypes.HINSTANCE, wintypes.DWORD]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG),
                               wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetKeyState.argtypes = [ctypes.c_int]
user32.GetKeyState.restype = ctypes.c_short
# 64-bit handles must never pass through ctypes' default int return:
# a truncated HMODULE makes SetWindowsHookExW fail silently, and then
# no key is ever intercepted (the v1.0.0 bug).
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                            ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.ClientToScreen.argtypes = [wintypes.HWND,
                                  ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND),
                ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND),
                ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]


user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD,
                                    ctypes.POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT,
                                         ctypes.c_void_p, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL


def caret_screen_pos():
    """(x, y) just below the text caret in the foreground app, or
    None when the app exposes no caret (some Chrome fields)."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        thread_id = user32.GetWindowThreadProcessId(hwnd, None)
        info = GUITHREADINFO()
        info.cbSize = ctypes.sizeof(GUITHREADINFO)
        if not user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
            return None
        if not info.hwndCaret:
            return None
        rect = info.rcCaret
        if rect.right - rect.left <= 0 and rect.bottom - rect.top <= 0:
            return None
        point = wintypes.POINT(rect.left, rect.bottom)
        if not user32.ClientToScreen(info.hwndCaret, ctypes.byref(point)):
            return None
        top = point.y - max(rect.bottom - rect.top, 1)
        return point.x, point.y, top
    except Exception:
        return None


def work_area():
    """(left, top, right, bottom) of the screen work area --
    excludes the taskbar, so popups never clip under it."""
    try:
        rect = wintypes.RECT()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                 wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


_exe_cache = [None, ""]     # [hwnd, exe]: skip OpenProcess if unchanged


def boost_current_thread():
    """Slightly raise the calling thread's priority so key handling
    stays instant even when the PC is busy.  Best effort."""
    try:
        kernel32.GetCurrentThread.restype = wintypes.HANDLE
        kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 1)
    except Exception:
        pass


def foreground_exe_name():
    """Lowercase exe basename of the foreground window's process
    (e.g. "winword.exe"), or "" when it cannot be determined.
    Drives per-app mode memory (v1.8.0); polled, never hooked."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        if _exe_cache[0] == hwnd and _exe_cache[1]:
            return _exe_cache[1]
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        # PROCESS_QUERY_LIMITED_INFORMATION: works across integrity
        # levels for the image name, no admin needed.
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if not kernel32.QueryFullProcessImageNameW(
                    handle, 0, buf, ctypes.byref(size)):
                return ""
            path = buf.value
        finally:
            kernel32.CloseHandle(handle)
        exe = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
        _exe_cache[0], _exe_cache[1] = hwnd, exe
        return exe
    except Exception:
        return ""


def _send_inputs(inputs):
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _key_input(vk, scan, flags):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = vk
    inp.union.ki.wScan = scan
    inp.union.ki.dwFlags = flags
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = 0
    return inp


def send_text(text):
    inputs = []
    for ch in text:
        code = ord(ch)
        if code > 0xFFFF:  # surrogate pair
            code -= 0x10000
            units = [0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)]
        else:
            units = [code]
        for unit in units:
            inputs.append(_key_input(0, unit, KEYEVENTF_UNICODE))
            inputs.append(_key_input(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    _send_inputs(inputs)


def send_backspaces(count):
    inputs = []
    for _ in range(count):
        inputs.append(_key_input(VK_BACK, 0, 0))
        inputs.append(_key_input(VK_BACK, 0, KEYEVENTF_KEYUP))
    _send_inputs(inputs)


def send_vk(vk):
    _send_inputs([_key_input(vk, 0, 0), _key_input(vk, 0, KEYEVENTF_KEYUP)])


VK_RETURN = 0x0D


VK_V = 0x56


def send_ctrl_v():
    _send_inputs([
        _key_input(VK_CONTROL, 0, 0),
        _key_input(VK_V, 0, 0),
        _key_input(VK_V, 0, KEYEVENTF_KEYUP),
        _key_input(VK_CONTROL, 0, KEYEVENTF_KEYUP),
    ])


def _insert_log(message):
    try:
        base = os.path.join(os.environ.get("APPDATA", ""),
                            "KolomKeyboard")
        os.makedirs(base, exist_ok=True)
        with open(os.path.join(base, "insert.log"), "a",
                  encoding="utf-8") as fh:
            fh.write(message + "\n")
    except Exception:
        pass


def send_paste(backspaces, text):
    """Delete the typed word, insert the saved message in one
    shot: clipboard Ctrl+V, batched SendInput fallback."""
    if backspaces:
        send_backspaces(backspaces)
    fast_insert.insert_text_fast(
        text, send_paste=send_ctrl_v,
        send_batch=lambda events: _send_inputs(
            [_key_input(vk, scan, flags) for vk, scan, flags in events]),
        log=_insert_log)


def send_shift_enter():
    """Shift+Enter: line break inside a saved custom message
    (v2.1.0) without sending it in a chat box."""
    _send_inputs([
        _key_input(VK_SHIFT, 0, 0),
        _key_input(VK_RETURN, 0, 0),
        _key_input(VK_RETURN, 0, KEYEVENTF_KEYUP),
        _key_input(VK_SHIFT, 0, KEYEVENTF_KEYUP),
    ])


class HookService:
    """Owns the hook thread + output worker thread.

    controller: KeyboardController
    on_mode_change(mode): called (from hook thread) after a switch;
        the app marshals it to the UI thread via its own queue.
    """

    def __init__(self, controller, on_mode_change, on_error=None,
                 on_suggestions=None, on_commit=None, on_mouse_click=None,
                 on_voice_toggle=None, on_voice_cancel=None):
        self.controller = controller
        self.on_mode_change = on_mode_change
        self.on_error = on_error
        self.on_suggestions = on_suggestions
        self.on_commit = on_commit
        self.on_mouse_click = on_mouse_click
        self.on_voice_toggle = on_voice_toggle
        self.on_voice_cancel = on_voice_cancel
        # App sets this: callable() -> (x1, y1, x2, y2) | None.
        # Clicks inside (suggestion pill) must not reset composition.
        self.suggestion_bounds = None
        self.voice_bounds = None   # recording pill (stop button clicks)
        self.hook_ok = None  # None = not tried yet, True/False after start
        self.jobs = queue.Queue()
        self._suppressed_down = set()
        self._thread_id = None
        self._kb_hook = None
        self._mouse_hook = None
        # keep callback objects alive for the life of the hooks
        self._kb_proc = HOOKPROC(self._kb_callback)
        self._mouse_proc = HOOKPROC(self._mouse_callback)

    # -- output worker ------------------------------------------------------
    def _worker(self):
        boost_current_thread()
        while True:
            job = self.jobs.get()
            if job is None:
                return
            kind, payload = job
            try:
                if kind == "text":
                    send_text(payload)
                elif kind == "backspace":
                    send_backspaces(payload)
                elif kind == "key":
                    send_vk(payload)
                elif kind == "shift_enter":
                    send_shift_enter()
                elif kind == "paste":
                    send_paste(*payload)
                elif kind == "sequence":
                    for sub_kind, sub_payload in payload:
                        if sub_kind == "text":
                            send_text(sub_payload)
                        elif sub_kind == "backspace":
                            send_backspaces(sub_payload)
                        elif sub_kind == "key":
                            send_vk(sub_payload)
                        elif sub_kind == "shift_enter":
                            send_shift_enter()
                        elif sub_kind == "paste":
                            send_paste(*sub_payload)
            except Exception:
                pass  # never let the worker die on a bad job

    # -- hook callbacks -------------------------------------------------------
    def _kb_callback(self, n_code, w_param, l_param):
        if n_code >= 0:
            info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if not (info.flags & LLKHF_INJECTED):
                vk = info.vkCode
                if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                    ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                    alt = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                    caps = bool(user32.GetKeyState(VK_CAPITAL) & 0x0001)
                    try:
                        decision = self.controller.handle_key(
                            vk, shift=shift, caps=caps, ctrl=ctrl, alt=alt)
                    except Exception:
                        decision = {"suppress": False, "jobs": [],
                                    "mode": None, "suggestions": [],
                                    "suggestion_highlight": 0,
                                    "committed": None,
                                    "voice_toggle": False,
                                    "voice_cancel": False}
                    for job in decision["jobs"]:
                        self.jobs.put(job)
                    if decision.get("committed") and self.on_commit:
                        self.on_commit(decision["committed"])
                    if self.on_suggestions is not None:
                        self.on_suggestions(
                            decision.get("suggestions") or [],
                            decision.get("suggestion_highlight", 0))
                    if decision["mode"]:
                        self.on_mode_change(decision["mode"])
                    if decision.get("voice_toggle") and self.on_voice_toggle:
                        self.on_voice_toggle()
                    if decision.get("voice_cancel") and self.on_voice_cancel:
                        self.on_voice_cancel()
                    if decision["suppress"]:
                        self._suppressed_down.add(vk)
                        return 1
                elif w_param in (WM_KEYUP, WM_SYSKEYUP):
                    if vk in self._suppressed_down:
                        self._suppressed_down.discard(vk)
                        return 1
        return user32.CallNextHookEx(self._kb_hook, n_code, w_param, l_param)

    def _mouse_callback(self, n_code, w_param, l_param):
        if n_code >= 0 and w_param in (WM_LBUTTONDOWN, WM_RBUTTONDOWN,
                                       WM_MBUTTONDOWN):
            info = ctypes.cast(
                l_param, ctypes.POINTER(MOUSEHOOKSTRUCT)).contents
            x, y = info.pt.x, info.pt.y
            inside_pill = False
            for bounds_fn in (self.suggestion_bounds, self.voice_bounds):
                if bounds_fn is None:
                    continue
                try:
                    bounds = bounds_fn()
                except Exception:
                    bounds = None
                if (bounds is not None
                        and bounds[0] <= x <= bounds[2]
                        and bounds[1] <= y <= bounds[3]):
                    inside_pill = True
                    break
            if not inside_pill:
                # Clicking elsewhere commits whatever was being composed.
                self.controller.reset_buffer()
                if self.on_suggestions is not None:
                    self.on_suggestions([])
            if self.on_mouse_click is not None:
                self.on_mouse_click(x, y)
        return user32.CallNextHookEx(self._mouse_hook, n_code, w_param, l_param)

    def enqueue(self, decision):
        """Queue output jobs from outside the hook (suggestion click)."""
        for job in decision.get("jobs", []):
            self.jobs.put(job)

    # -- lifecycle ------------------------------------------------------------
    def start(self):
        threading.Thread(target=self._worker, daemon=True,
                         name="kolom-output").start()
        threading.Thread(target=self._run, daemon=True,
                         name="kolom-hook").start()

    def _run(self):
        boost_current_thread()
        self._thread_id = kernel32.GetCurrentThreadId()
        module = kernel32.GetModuleHandleW(None)
        self._kb_hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._kb_proc, module, 0)
        if not self._kb_hook:  # retry with NULL module handle
            self._kb_hook = user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, self._kb_proc, None, 0)
        self._mouse_hook = user32.SetWindowsHookExW(
            WH_MOUSE_LL, self._mouse_proc, module, 0)
        if not self._mouse_hook:
            self._mouse_hook = user32.SetWindowsHookExW(
                WH_MOUSE_LL, self._mouse_proc, None, 0)
        self.hook_ok = bool(self._kb_hook)
        if not self.hook_ok and self.on_error:
            err = ctypes.get_last_error()
            self.on_error(f"কিবোর্ড হুক চালু হয়নি (Windows error {err})। "
                          "অ্যাপটি বন্ধ করে আবার চালান, প্রয়োজনে "
                          "Run as administrator দিয়ে দেখুন।")
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if self._kb_hook:
            user32.UnhookWindowsHookEx(self._kb_hook)
        if self._mouse_hook:
            user32.UnhookWindowsHookEx(self._mouse_hook)

    def stop(self):
        self.jobs.put(None)
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT

"""Find the text caret of the focused app, in physical screen pixels.

Order (cheapest / most reliable first):
  1. Classic Win32 caret (GetGUIThreadInfo)  - Notepad, old apps, Office dialogs
  2. MSAA caret object (OBJID_CARET)         - Word, Chrome/Edge/Electron,
                                               Firefox, VS Code, most modern apps
  3. None -> caller falls back to the mouse pointer

locate() returns (x, bottom, top, method) or None.  Never raises.
A failing method is skipped for a short time per window so a hung app
can never slow typing down.
"""

import sys
import time

IS_WIN = sys.platform == "win32"
_fail_until = {}            # (hwnd, method) -> monotonic time
_last_method = ""

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.ClientToScreen.argtypes = [wintypes.HWND,
                                      ctypes.POINTER(wintypes.POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("hwndActive", wintypes.HWND),
                    ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND),
                    ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND),
                    ("hwndCaret", wintypes.HWND),
                    ("rcCaret", wintypes.RECT)]

    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD,
                                        ctypes.POINTER(GUITHREADINFO)]
    user32.GetGUIThreadInfo.restype = wintypes.BOOL

    # ---- MSAA (oleacc) --------------------------------------------------
    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                    ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    IID_IAccessible = GUID(0x618736E0, 0x3C3D, 0x11CF,
                           (ctypes.c_ubyte * 8)(0x81, 0x0C, 0x00, 0xAA,
                                                0x00, 0x38, 0x9B, 0x71))
    OBJID_CARET = 0xFFFFFFF8

    class _VarUnion(ctypes.Union):
        _fields_ = [("lVal", ctypes.c_long), ("pad", ctypes.c_ulonglong)]

    class VARIANT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort),
                    ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                    ("u", _VarUnion), ("pad2", ctypes.c_ulonglong)]

    try:
        oleacc = ctypes.WinDLL("oleacc")
        oleacc.AccessibleObjectFromWindow.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p)]
        oleacc.AccessibleObjectFromWindow.restype = ctypes.c_long
    except OSError:
        oleacc = None

    _RELEASE = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    _ACC_LOCATION = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_long), ctypes.POINTER(ctypes.c_long),
        ctypes.POINTER(ctypes.c_long), ctypes.POINTER(ctypes.c_long),
        VARIANT)


def _skip(hwnd, method):
    return _fail_until.get((hwnd, method), 0) > time.monotonic()


def _mark_fail(hwnd, method, seconds):
    _fail_until[(hwnd, method)] = time.monotonic() + seconds
    if len(_fail_until) > 64:
        _fail_until.clear()


def _classic(info):
    if not info.hwndCaret:
        return None
    rect = info.rcCaret
    if rect.right - rect.left <= 0 and rect.bottom - rect.top <= 0:
        return None
    pt = wintypes.POINT(rect.left, rect.bottom)
    if not user32.ClientToScreen(info.hwndCaret, ctypes.byref(pt)):
        return None
    height = max(rect.bottom - rect.top, 1)
    return pt.x, pt.y, pt.y - height


def _msaa(hwnd):
    """IAccessible::accLocation on the window's caret object."""
    if oleacc is None or not hwnd:
        return None
    ptr = ctypes.c_void_p()
    hr = oleacc.AccessibleObjectFromWindow(
        hwnd, OBJID_CARET, ctypes.byref(IID_IAccessible), ctypes.byref(ptr))
    if hr != 0 or not ptr.value:
        return None
    try:
        vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(
            ctypes.c_void_p))).contents
        loc = _ACC_LOCATION(vtbl[22])
        left, top = ctypes.c_long(), ctypes.c_long()
        width, height = ctypes.c_long(), ctypes.c_long()
        var = VARIANT()
        var.vt = 3          # VT_I4
        var.lVal = 0        # CHILDID_SELF
        hr = loc(ptr, ctypes.byref(left), ctypes.byref(top),
                 ctypes.byref(width), ctypes.byref(height), var)
        if hr != 0:
            return None
        if width.value == 0 and height.value == 0 and \
                left.value == 0 and top.value == 0:
            return None
        h = max(height.value, 1)
        return left.value, top.value + h, top.value
    finally:
        try:
            _RELEASE(vtbl[2])(ptr)
        except Exception:
            pass


def _debug(msg):
    import os
    if os.environ.get("KOLOM_DEBUG_CARET"):
        try:
            path = os.path.join(os.environ.get("APPDATA", "."), "KolomKeyboard",
                                "caret-debug.log")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        except Exception:
            pass


def locate():
    global _last_method
    if not IS_WIN:
        return None
    try:
        fg = user32.GetForegroundWindow()
        if not fg:
            return None
        tid = user32.GetWindowThreadProcessId(fg, None)
        info = GUITHREADINFO()
        info.cbSize = ctypes.sizeof(GUITHREADINFO)
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return None
        pos = _classic(info)
        if pos:
            _last_method = "classic"
            _debug(f"classic {pos}")
            return pos + ("classic",)
        target = info.hwndFocus or info.hwndActive or fg
        if not _skip(target, "msaa"):
            try:
                pos = _msaa(target)
            except Exception:
                pos = None
            if pos:
                _last_method = "msaa"
                _debug(f"msaa {pos}")
                return pos + ("msaa",)
            _mark_fail(target, "msaa", 1.5)
            _debug("no caret -> fallback")
    except Exception as exc:
        _debug(f"locate failed: {exc!r}")
    return None

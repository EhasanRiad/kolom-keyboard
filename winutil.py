"""Small Win32 helpers for the Qt UI (all best-effort; no-ops off Windows).

Everything here works in PHYSICAL screen pixels: the Qt app is Per-Monitor
DPI aware, so caret / mouse / monitor rectangles all share one space.
"""

import sys

IS_WIN = sys.platform == "win32"

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        shcore = ctypes.WinDLL("shcore")
    except OSError:
        shcore = None

    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int,
                                         ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                    ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int,
                                    wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0001, 0x0010, 0x0040


def make_no_activate(hwnd):
    """Never steal focus, never appear in the taskbar / Alt-Tab."""
    if not IS_WIN:
        return
    try:
        style = user32.GetWindowLongPtrW(int(hwnd), GWL_EXSTYLE)
        user32.SetWindowLongPtrW(int(hwnd), GWL_EXSTYLE,
                                 style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


def move_window(hwnd, x, y):
    """Move (no resize, no activation, keep topmost). Physical px."""
    if not IS_WIN:
        return False
    try:
        return bool(user32.SetWindowPos(
            int(hwnd), HWND_TOPMOST, int(x), int(y), 0, 0,
            SWP_NOSIZE | SWP_NOACTIVATE))
    except Exception:
        return False


def monitor_info(x, y):
    """(work_left, work_top, work_right, work_bottom, scale) of the
    monitor containing physical point (x, y); None if unknown."""
    if not IS_WIN:
        return None
    try:
        hmon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return None
        scale = 1.0
        if shcore is not None:
            dx, dy = ctypes.c_uint(96), ctypes.c_uint(96)
            if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx),
                                       ctypes.byref(dy)) == 0:
                scale = dx.value / 96.0
        w = info.rcWork
        return w.left, w.top, w.right, w.bottom, scale
    except Exception:
        return None


def cursor_pos():
    if not IS_WIN:
        return None
    try:
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            return pt.x, pt.y
    except Exception:
        pass
    return None

"""Fast insertion of a whole saved custom message (v2.1.1).

Char-by-char SendInput + Shift+Enter per line took seconds for a
long saved message.  Instead: put the full text on the clipboard
and send one Ctrl+V (instant in chat boxes, Word, Notepad), then
restore the user's previous clipboard text.  If anything about
the clipboard fails, fall back to ONE batched SendInput call with
every event (unicode down/up, Shift+Enter for line breaks so a
chat box never sends line by line).

Pure logic here is platform-free and unit-tested with mocks; the
Win32 clipboard calls load lazily so Linux tests can import this.
"""

import threading
import time

import clipboard_guard

VK_SHIFT = 0x10
VK_RETURN = 0x0D
VK_TAB = 0x09
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

RESTORE_DELAY = 0.35      # let the target app consume the paste


def normalize(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def build_batch_events(text):
    """[(vk, scan, flags), ...] for ONE SendInput call carrying
    the whole message.  Newline = Shift+Enter (chat-safe)."""
    events = []
    for ch in normalize(text):
        if ch == "\n":
            events += [(VK_SHIFT, 0, 0), (VK_RETURN, 0, 0),
                       (VK_RETURN, 0, KEYEVENTF_KEYUP),
                       (VK_SHIFT, 0, KEYEVENTF_KEYUP)]
        elif ch == "\t":
            events += [(VK_TAB, 0, 0), (VK_TAB, 0, KEYEVENTF_KEYUP)]
        else:
            code = ord(ch)
            if code > 0xFFFF:
                code -= 0x10000
                units = [0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)]
            else:
                units = [code]
            for unit in units:
                events.append((0, unit, KEYEVENTF_UNICODE))
                events.append((0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    return events


class Win32Clipboard:
    """CF_UNICODETEXT get/set via ctypes (Windows only)."""

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u, k = self.user32, self.kernel32
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.CloseClipboard.restype = wintypes.BOOL
        u.EmptyClipboard.restype = wintypes.BOOL
        u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        u.IsClipboardFormatAvailable.restype = wintypes.BOOL
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = wintypes.HANDLE
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE
        k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = wintypes.HANDLE
        k.GlobalLock.argtypes = [wintypes.HANDLE]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = [wintypes.HANDLE]
        k.GlobalUnlock.restype = wintypes.BOOL
        k.GlobalFree.argtypes = [wintypes.HANDLE]
        k.GlobalFree.restype = wintypes.HANDLE

    def _open(self):
        for _ in range(10):           # another app may hold it briefly
            if self.user32.OpenClipboard(None):
                return True
            time.sleep(0.01)
        return False

    def get_text(self):
        """Current clipboard text, or None (empty / not text)."""
        if not self.user32.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
            return None
        if not self._open():
            raise OSError("OpenClipboard failed")
        try:
            handle = self.user32.GetClipboardData(self.CF_UNICODETEXT)
            if not handle:
                return None
            ptr = self.kernel32.GlobalLock(handle)
            if not ptr:
                raise OSError("GlobalLock failed")
            try:
                return self._ctypes.wstring_at(ptr)
            finally:
                self.kernel32.GlobalUnlock(handle)
        finally:
            self.user32.CloseClipboard()

    def set_text(self, text):
        if not self._open():
            raise OSError("OpenClipboard failed")
        try:
            if not self.user32.EmptyClipboard():
                raise OSError("EmptyClipboard failed")
            data = (text + "\0").encode("utf-16-le")
            handle = self.kernel32.GlobalAlloc(self.GMEM_MOVEABLE, len(data))
            if not handle:
                raise OSError("GlobalAlloc failed")
            ptr = self.kernel32.GlobalLock(handle)
            if not ptr:
                self.kernel32.GlobalFree(handle)
                raise OSError("GlobalLock failed")
            self._ctypes.memmove(ptr, data, len(data))
            self.kernel32.GlobalUnlock(handle)
            if not self.user32.SetClipboardData(self.CF_UNICODETEXT, handle):
                self.kernel32.GlobalFree(handle)
                raise OSError("SetClipboardData failed")
            # system owns the handle now; do not free it
        finally:
            self.user32.CloseClipboard()


def insert_text_fast(text, clipboard=None, send_paste=None,
                     send_batch=None, restore_delay=RESTORE_DELAY,
                     timer_factory=threading.Timer, log=None):
    """Insert `text` in one shot.  Returns "clipboard" or "batch".

    clipboard: object with get_text()/set_text() (Win32Clipboard).
    send_paste: callable() sending Ctrl+V.
    send_batch: callable(events) doing one SendInput.
    """
    text = normalize(text)
    started = time.perf_counter()
    path = "batch"
    try:
        if clipboard is None:
            clipboard = Win32Clipboard()
        previous = clipboard.get_text()
        # v2.1.8: gate BOTH own writes before they land, so the
        # copied-text watcher never treats the saved message — or
        # the restore of the previous clipboard (which may hold
        # the customer's phone number) — as a fresh user copy.
        clipboard_guard.note_own_write(text)
        clipboard_guard.note_own_write(previous or "")
        clipboard.set_text(text)
        send_paste()

        def restore():
            try:
                # Only restore if nobody copied something else since.
                if clipboard.get_text() == text:
                    clipboard_guard.note_own_write(previous or "")
                    clipboard.set_text(previous or "")
            except Exception:
                pass

        timer = timer_factory(restore_delay, restore)
        timer.daemon = True
        timer.start()
        path = "clipboard"
    except Exception:
        send_batch(build_batch_events(text))
        path = "batch"
    if log is not None:
        log("custom insert via %s: %d chars in %.1f ms"
            % (path, len(text), (time.perf_counter() - started) * 1000))
    return path

"""Own-clipboard-write registry (v2.1.8 re-trigger fix).

Kolom writes to the clipboard itself in several places:
auto-copied phone number, popup order-ID copy, converter copy,
and fast_insert's saved-message paste + restore of the previous
clipboard.  The copied-text watcher must never treat those writes
as a fresh user copy — restoring a previous clipboard that holds
a phone number used to re-publish it and re-run the status search
every time a saved message was inserted and sent with Enter.

Every own write is noted here (hash only, short TTL) BEFORE the
clipboard changes, from whichever thread performs it; the watcher
asks is_own_write() before acting.  Pure logic, unit-tested.
"""

import hashlib
import threading
import time

TTL_SECONDS = 180.0     # restore fires in 0.35s; 3 min is generous
_MAX_ENTRIES = 64


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class OwnClipboardWrites:
    """Thread-safe set of texts Kolom itself put on the clipboard."""

    def __init__(self, clock=time.monotonic, ttl=TTL_SECONDS):
        self._clock = clock
        self._ttl = ttl
        self._lock = threading.Lock()
        self._entries = {}          # digest -> expiry (monotonic)

    def note(self, text):
        if text is None:
            text = ""
        now = self._clock()
        with self._lock:
            self._prune(now)
            self._entries[_digest(text)] = now + self._ttl
            while len(self._entries) > _MAX_ENTRIES:
                oldest = min(self._entries, key=self._entries.get)
                del self._entries[oldest]

    def is_own(self, text):
        if text is None:
            return False
        now = self._clock()
        with self._lock:
            self._prune(now)
            return _digest(text) in self._entries

    def _prune(self, now):
        expired = [d for d, exp in self._entries.items() if exp <= now]
        for d in expired:
            del self._entries[d]


# One registry for the whole process: fast_insert runs on the hook
# worker thread, the watcher on the Qt UI thread.
OWN_WRITES = OwnClipboardWrites()


def note_own_write(text):
    OWN_WRITES.note(text)


def is_own_write(text):
    return OWN_WRITES.is_own(text)

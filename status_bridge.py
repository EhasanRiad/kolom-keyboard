"""স্ট্যাটাস স্ক্রিপ্ট সংযোগ (v2.1.7; re-trigger fix v2.1.8) — localhost phone bridge.

When Kolom finds a customer phone number (screenshot OCR or
copied text), it publishes {phone, order_id, ts, id, source}
on http://127.0.0.1:17321/latest-phone so the user's
Tampermonkey script on the Believers admin page can poll it,
search the order in the background, and show the status card
inside iDesk.  Loopback only, GET only, two endpoints
(/latest-phone, /health), no data leaves the PC.  A port
conflict (another Kolom copy already serving) is logged and
the app carries on without the bridge.

Pure logic (payload store, copied-text gate) is platform-free
and unit-tested; the HTTP server is stdlib http.server in a
daemon thread.
"""

import hashlib
import json
import socket
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import clipboard_guard
import phone_ocr

HOST = "127.0.0.1"
PORT = 17321
MAX_TEXT_LEN = 500     # longer copies are documents, not a number


def phone_from_copied_text(text, max_len=MAX_TEXT_LEN):
    """BD phone in short copied text, or None.

    Long copies (articles, whole messages) never trigger: the
    user copying a document that happens to contain a number
    must not pop up / start a status search."""
    if not text or len(text) > max_len:
        return None
    return phone_ocr.extract_phone(text)


TEXT_REPUBLISH_SUPPRESS = 120.0   # same phone via text: 2 min


class ClipboardTextGate:
    """Decide whether a clipboard TEXT change is a new user copy
    carrying a phone number.

    Ignored: Kolom's own writes (clipboard_guard registry:
    auto-copied number, order-ID copy, converter copy, and
    fast_insert's saved-message paste AND its restore of the
    previous clipboard), texts passed in as `ignore` (saved
    messages), the same text twice in a row, long text, and —
    v2.1.8 — the same phone again within 2 minutes from the
    text-copy source, however it reappears.  (Inserting a saved
    message puts that message on the clipboard, then restores
    the old clipboard holding the number: the intermediate text
    re-armed the old consecutive-duplicate check, so the restore
    looked like a fresh copy and re-ran the status search on
    every Enter.)  Image copies bypass this gate entirely and
    always publish; note_published() only records the phone so
    a following text/restore of it stays quiet."""

    def __init__(self, clock=time.monotonic,
                 suppress=TEXT_REPUBLISH_SUPPRESS, own_writes=None):
        self._clock = clock
        self._suppress = suppress
        self._own = own_writes or clipboard_guard.OWN_WRITES
        self._last_hash = None
        self._phone_seen = {}       # phone -> monotonic time

    def note_published(self, phone):
        """Record a phone published from any source (image/text)
        so the text path will not republish it within the window."""
        if phone:
            self._phone_seen[phone] = self._clock()

    def accept(self, text, ignore=()):
        """Phone to act on, or None."""
        if not text:
            self._last_hash = None
            return None
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        same_as_last = digest == self._last_hash
        self._last_hash = digest
        if same_as_last:
            return None
        if text in ignore or self._own.is_own(text):
            return None
        phone = phone_from_copied_text(text)
        if not phone:
            return None
        now = self._clock()
        last = self._phone_seen.get(phone)
        if last is not None and now - last < self._suppress:
            return None
        self._phone_seen[phone] = now
        # keep the map small
        if len(self._phone_seen) > 64:
            cutoff = now - self._suppress
            self._phone_seen = {p: t for p, t in
                                self._phone_seen.items() if t > cutoff}
        return phone

    def note_other(self):
        """Clipboard holds an image/other: next text is new.
        (The 2-minute phone suppression is NOT reset.)"""
        self._last_hash = None


class LatestPhoneStore:
    """Thread-safe latest {phone, order_id, ts, id, source}."""

    def __init__(self, clock=time.time, id_factory=None):
        self._lock = threading.Lock()
        self._clock = clock
        self._id_factory = id_factory or (lambda: uuid.uuid4().hex[:16])
        self._payload = None

    def publish(self, phone, order_id=None, source="image"):
        if not phone:
            return None
        payload = {
            "phone": phone,
            "order_id": order_id or None,
            "ts": int(self._clock() * 1000),
            "id": self._id_factory(),
            "source": source,
        }
        with self._lock:
            self._payload = payload
        return dict(payload)

    def latest(self):
        with self._lock:
            return dict(self._payload) if self._payload else None


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):      # keep stderr clean
            pass

        def _send_json(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type",
                             "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            # GM_xmlhttpRequest does not need CORS, but a plain
            # fetch from the admin page would; loopback-only
            # server, read-only payload, so * is safe here.
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/latest-phone":
                self._send_json(200, store.latest() or
                                {"phone": None, "order_id": None,
                                 "ts": 0, "id": None, "source": None})
            elif path == "/health":
                self._send_json(200, {"ok": True, "app": "kolom"})
            else:
                self._send_json(404, {"error": "not found"})

        # Read-only bridge: nothing may write to it.
        def do_POST(self):
            self._send_json(405, {"error": "method not allowed"})

        do_PUT = do_POST
        do_DELETE = do_POST
        do_PATCH = do_POST

    return Handler


class _BridgeHTTPServer(ThreadingHTTPServer):
    """Exclusive bind: a second copy must fail, not share the port.

    http.server defaults allow_reuse_address=1, which sets
    SO_REUSEADDR.  On Linux that only skips TIME_WAIT, but on
    Windows SO_REUSEADDR lets a second process bind the SAME
    address:port and steal connections (CI run #41:
    test_port_conflict_graceful got start() == True).  Turning
    reuse off plus SO_EXCLUSIVEADDRUSE on win32 makes the
    duplicate bind raise OSError on both platforms, which
    start() already turns into a graceful log + False."""

    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if sys.platform == "win32" and hasattr(
                socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(
                    socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


class StatusBridgeServer:
    """Tiny loopback HTTP server in a daemon thread.

    start() returns True when serving; a port conflict logs and
    returns False (app keeps working, script just gets nothing
    until the other copy exits)."""

    def __init__(self, store=None, host=HOST, port=PORT, log=None):
        self.store = store or LatestPhoneStore()
        self.host = host
        self.port = port
        self._log = log or (lambda msg: None)
        self._server = None
        self._thread = None

    @property
    def running(self):
        return self._server is not None

    def publish(self, phone, order_id=None, source="image"):
        return self.store.publish(phone, order_id=order_id,
                                  source=source)

    def start(self):
        if self._server is not None:
            return True
        try:
            server = _BridgeHTTPServer(
                (self.host, self.port), make_handler(self.store))
        except OSError as exc:
            self._log(f"status bridge port {self.port} unavailable: "
                      f"{exc} (another Kolom copy may be serving)")
            return False
        server.daemon_threads = True
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.25},
            daemon=True, name="kolom-status-bridge")
        self._thread.start()
        self._log(f"status bridge serving http://{self.host}:"
                  f"{self.port}/latest-phone")
        return True

    def stop(self):
        server, self._server = self._server, None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        self._thread = None

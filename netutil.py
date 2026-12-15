"""Shared HTTPS helpers: certifi CA bundle + classified errors.

Frozen PyInstaller apps on some Windows PCs fail urllib's default
SSL verification (missing/odd system CA store), which surfaced only
as a generic "check failed" popup.  Every network call in the app
(updater API, installer download, voice-model download) goes through
here with an explicit certifi-backed context, and every failure is
classified into a specific Bengali reason plus the raw detail.
"""

import socket
import ssl
import urllib.error
import urllib.request

_context = None


def ssl_context():
    """SSL context backed by the bundled certifi CA file.

    Falls back to the platform default context if certifi is somehow
    unavailable, so a missing bundle never breaks networking outright.
    """
    global _context
    if _context is not None:
        return _context
    try:
        import certifi
        _context = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        _context = ssl.create_default_context()
    return _context


def open_url(request, timeout=30):
    """urlopen with the certifi context.  ``request`` may be a
    urllib.request.Request or a plain URL string."""
    return urllib.request.urlopen(request, timeout=timeout,
                                  context=ssl_context())


def short_exception(exc, limit=320):
    if exc is None:
        return ""
    text = " ".join(f"{type(exc).__name__}: {exc}".split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _is_rate_limited(exc):
    headers = getattr(exc, "headers", None) or getattr(exc, "hdrs", None)
    try:
        if headers is not None and str(
                headers.get("X-RateLimit-Remaining")) == "0":
            return True
    except Exception:
        pass
    return "rate limit" in str(exc).lower()


def classify_error(exc):
    """Specific Bengali reason for a network exception, with detail.

    Distinguishes GitHub rate-limit (403), other HTTP codes, SSL
    certificate failure, timeout and DNS so the popup (and the log)
    say what actually happened instead of one generic sentence.
    """
    detail = short_exception(exc)
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 403 and _is_rate_limited(exc):
            reason = ("GitHub-এর অনুরোধের সীমা (rate limit) শেষ হয়ে "
                      "গেছে (HTTP 403)। কিছুক্ষণ পরে আবার চেষ্টা করুন।")
        elif exc.code == 403:
            reason = "GitHub অনুরোধটি গ্রহণ করেনি (HTTP 403)।"
        elif exc.code == 404:
            reason = ("GitHub-এ রিলিজ পাওয়া যায়নি (HTTP 404)। "
                      "রিপোজিটরি/রিলিজ আছে কিনা দেখুন।")
        elif 500 <= exc.code < 600:
            reason = f"GitHub সার্ভারে সমস্যা (HTTP {exc.code})। পরে আবার চেষ্টা করুন।"
        else:
            reason = f"GitHub থেকে উত্তর আসেনি (HTTP {exc.code} {exc.reason})।"
        return f"{reason} [{detail}]"
    reason_obj = getattr(exc, "reason", None)
    probe = reason_obj if reason_obj is not None else exc
    text = f"{type(probe).__name__}: {probe}".lower()
    if isinstance(probe, ssl.SSLError) or "certificate" in text \
            or "ssl" in text:
        return ("নিরাপদ সংযোগ (SSL সার্টিফিকেট) যাচাই ব্যর্থ হয়েছে। "
                "PC-র তারিখ/সময় ঠিক আছে কিনা দেখুন। "
                f"[{detail}]")
    if isinstance(probe, (socket.timeout, TimeoutError)) \
            or "timed out" in text or "timeout" in text:
        return f"সংযোগে সময় শেষ হয়ে গেছে (timeout)। ইন্টারনেট ধীর হতে পারে। [{detail}]"
    if isinstance(probe, socket.gaierror) or "getaddrinfo" in text \
            or "name or service not known" in text \
            or "nodename nor servname" in text:
        return ("ইন্টারনেটের ঠিকানা খুঁজে পাওয়া যায়নি (DNS সমস্যা)। "
                f"ইন্টারনেট সংযোগ দেখুন। [{detail}]")
    if isinstance(probe, ConnectionRefusedError) \
            or "connection refused" in text:
        return f"সার্ভার সংযোগ নেয়নি (connection refused)। [{detail}]"
    if isinstance(exc, urllib.error.URLError):
        return f"ইন্টারনেটে সংযোগ করা যায়নি। সংযোগ দেখে আবার চেষ্টা করুন। [{detail}]"
    return f"নেটওয়ার্কে সমস্যা হয়েছে। [{detail}]"

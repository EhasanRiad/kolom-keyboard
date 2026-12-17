"""আমার নিজের সাজেশন (custom snippets) for Kolom Keyboard v2.1.0, seed migration v2.1.1.

Pure Python, no platform/Qt imports: entries are {name, text} pairs --
a short trigger name the user types, and the big saved message under
it that gets inserted when the suggestion is chosen.

Storage: %APPDATA%\\KolomKeyboard\\custom_suggestions.json (the app
passes the path).  On first run, when the user file does not exist
yet, the bundled custom_seed.json is loaded and copied into the user
file, so the shipped examples (or the owner's saved messages dropped
into the seed before a build) are editable/deletable like any entry
and are never re-seeded over the user's own list afterwards --
except a seed-version migration: v2.1.0 shipped a collapsed-
formatting seed (Mine+Admin); v2.1.1 seed_version 2 is Mine-only
with exact formatting.  On upgrade, entries still identical to
the old seed are replaced by the new seed, while user-added or
user-edited entries are preserved (edited same-name entries win
over the new seed text).

File format (user file, seed file, export file all share it):

    {"app": "Kolom Keyboard", "kind": "kolom-custom-suggestions",
     "version": "2.1.0",
     "entries": [{"name": "দাম", "text": "আসসালামু আলাইকুম...\\n..."},
                 ...]}

Import also accepts a bare list of {name, text} objects and a plain
{"নাম": "লেখা", ...} mapping, so hand-made files still load.
"""

import functools
import hashlib
import json
import re
import os
import sys
import time

from suggestions import normalize

KIND = "kolom-custom-suggestions"
SEED_NAME = "custom_seed.json"
SEED_VERSION = 2

# v2.1.0 seed (170 entries, collapsed formatting): name -> sha256[:16]
# of the normalized text, so migration can tell untouched old-seed
# entries from ones the user added/edited.
OLD_SEED_HASHES = {
    'OEM বা 1:1': '659472b76348a9c8',
    'অফার বন্ধ': 'c7307ccf2a8d9d7b',
    'অর্ডার': 'b5a35e67c9316504',
    'অর্ডার ইডিট': 'ea08de449c2f8023',
    'অর্ডার করতে তথ্য দিন': 'cb5d18f1c2268b01',
    'অর্ডার স্ট্যাটাস': 'fa998e78c80d54c1',
    'অর্ডার ১': 'dcf82d20c1d75360',
    'অর্ডার ২': '41bc96ce5d14ed71',
    'অ্যাডভান্স': '9569e0e59c73ad33',
    'অ্যালকোহল': '24236804092cad6b',
    'আউট অফ স্টক': 'd6fe87feffba8300',
    'আউটলেট নাম্বার বন্ধ': '93e8b965bb5e1d80',
    'আউটলেট স্টক': 'a1e8acc384bcde41',
    'আতর': 'f114b2eff8b289c7',
    'আতর অরিজিনাল?': '479b4e3233a9772d',
    'আতরের লংজিভিটি': '7afe909f97ac3023',
    'আপনাকে সন্তুষ্ট করতে না পারায় আমরা ক্ষমাপ্রার্থী স্যার': 'bfab381581025b3b',
    'আমাদের কোনো হোয়াটসঅ্যাপ নাম্বার নেই': '5c2ff9ae87b4422f',
    'আর্জেন্ট': '4826c4062a06eed7',
    'আলাদাভাবে কুরিয়ার করা হবে': '79262c95eafc80eb',
    'ইনভয়েস': '510e72a0c70bc144',
    'উত্তরা': '56031d91ec6f7357',
    'এক্সচেঞ্জ ফরম': 'd84af57d02b8c7f3',
    'এফিলিয়েট পার্টনার': '349fc475e214bfa4',
    'এভেইলেবল প্রোডাক্ট': 'ba2551e1581a5f97',
    'এভেইলেভল নেই': 'ae692f0f144f6369',
    'ওয়াচ': '8a02dfeeb9c2f8aa',
    'ওয়ারী': '56aaad8b2184d34b',
    'ওয়ালাইকুম আসসালাম': '070c6e6ce86a97c8',
    'ওয়েবসাইট': '12fa8b452ba1ba6d',
    'ওয়েবসাইট ইস্যু': '6e5596683a931879',
    'ওয়েবসাইটে অর্ডার করলে কনফার্ম হয়ে যায়': 'c66301ca734a746b',
    'কক্সবাজার': '7ba6999fb7c77ca0',
    'কবে রিসিভ?': '411fd6f5d1017363',
    'কম্বো অফার': '1d160c42f36b0760',
    'কম্বো কাস্টমাইজ': 'da0056f0f5b4dd85',
    'কম্বো সিঙ্গেল': 'f0ef26407e7e3016',
    'কাস্টমার কেয়ার': '4f5d226408441af3',
    'কুপন ২০২৬': '1316c085089e7a62',
    'কুমিল্লা': 'dc98f549ff8dc075',
    'কুরিয়ার': '9f3b2bc317e3b206',
    'কুরিয়ার করতে দেরি হলে': '84ee2f0f7cbb7f08',
    'কুরিয়ার হয়ে গেলে': 'ab55f42c24a9f3d3',
    'কুষ্টিয়া': '4a4e500236b878ab',
    'কেউ ছবি দিলে': '9e3d2e023a928826',
    'কোটি': '084116a9e29d19e2',
    'কোন প্রোডাক্ট?': '6e4a931c9dd71e6d',
    'কোয়ালিটি কেমন?': 'b2be63d582d60f84',
    'ক্যান্সেল': 'a843c21e5d87d40f',
    'ক্যান্সেল নাম্বার': 'd71a43b14b68def0',
    'খিলগাও': 'd730dbf60cc67bbd',
    'খুলনা': '6034d0aa29634d05',
    'চট্টগ্রাম': '86f72c7ccc376537',
    'চেক করে নিতে পারবেন।': 'd0000ff22f7865eb',
    'ছবি দিন': 'ba4ae7f5c58f0988',
    'ছবি দেওয়া সম্ভব নয়': '920142e078cc06cd',
    'ছবি নেই': '4db4f976344e42fb',
    'ছবি পার্থক্য': 'd6cedf1d66ed38e4',
    'জ গি': '7ec70a960107fc45',
    'জাযাকাল্লাহু খাইরান': 'b712f1d9d2567c18',
    'জার্সি কম্বো': '7fa6dcede4479fb8',
    'জার্সি কালেকশন': 'b773229aad755a7b',
    'জ্যাকেট': '7f34f797676b8735',
    'ঝিনাইদহ': '7e3d53151643e8e1',
    'টি-শার্ট': 'c65ddb0a4e331b31',
    'টুপি': '26b4df80525c5cbb',
    'ট্রাউজার': '78e87bb37786bd24',
    'ডেলিভারি চার্জ': '3793a8456037a90a',
    'ডেলিভারি চার্জ (২)': '2f9f5b263adf4ddf',
    'ডেলিভারি চার্জ ১': '6878d86fde90fc3c',
    'ডেলিভারি চার্জ ২': '4342e7f42d42367c',
    'ডেলিভারি ফ্রি': 'c967c178ab4c7e2e',
    'ড্রপ শোল্ডার': 'faccfc2ac97a6b2f',
    'ঢাকা': '1712f5df355e0c12',
    'থোব': 'aedec9ffe3c6dcd0',
    'দাম জানতে চাইলে': '71d00bd7f93c3bce',
    'দাম ফিক্সড': '64b841f073eed921',
    'দাম ফিক্সড (২)': '74bd55c3ed41bad4',
    'দিনাজপুর': 'a63714481a75d27e',
    'দুঃখিত': 'b14193becd7e286b',
    'ধৌত': '614fc9bab46c22e6',
    'নতুন আউটলেট নিতে চাইলে': '73a0b510d15c80cb',
    'নরসিংদী': '2fae465d20af63c7',
    'নারায়ণগঞ্জ': '587305ce0fcc51bd',
    'নিয়োগ ইনবক্সে নাই': 'c37d7ca95fbb5843',
    'নিয়োগের জন্য ফরম': '004da0f28ca406f1',
    'নেগেটিভ কমেন্ট': '3e9e0f13a68b049b',
    'নোয়াখালি': '9d3b663252d70374',
    'পরামর্শ': 'bb4c56d90d617d2f',
    'পাইকারি': 'a3363d6070e711d8',
    'পাঞ্জাবি': 'c66f819717f8d556',
    'পার লং': '0aa799fd5ee1acf1',
    'পারফিউম': '27b88ffd90d78867',
    'পার্শিয়াল': 'd6aa8e222543aff8',
    'পোলো': 'b3ad6637cbcd655a',
    'প্যান্ট': '9501d006ceb3a5cb',
    'প্রসেসিং': 'c250b3feb07f48d7',
    'প্রাইস': 'd94321e6be6841a5',
    'প্রাইস (২)': 'ad59d4a6d290b284',
    'প্রাইস (৩)': '415f648005c40c0b',
    'প্রাইস ১': '18555ac075baa0b7',
    'প্রাইস ২': '672ae27f34be06d9',
    'প্রোডাক্ট সাজেস্ট': '4cb06df7718da3d6',
    'ফরম': '7576d8804ac4da93',
    'ফর্মের তথ্য': 'f774e48d3dc603ae',
    'ফুল প্রাইস': 'e4a8609ad91113cf',
    'ফ্রি গিফট অফার ক্লোজ': 'af170c040168ae2c',
    'ফ্ল্যাশ সেল': 'd6960962ca83eba2',
    'বগুড়া': 'f5d11143e8470ab1',
    'বরিশাল': '7be39504b985d059',
    'বসুন্ধরা': 'e771ecea1fb1c2d6',
    'বাখারাত': '1c6084ae02925b02',
    'বাচ্চাদের কাপড়': 'a903a77ab2a68ce9',
    'বিকাশ': 'a5827573b7f3027e',
    'বিকাশ পেমেন্ট': 'dfbd0870f0c1b7a6',
    'বিকাশ প্রাইস': '11b12e9b648502eb',
    'বিনিয়োগ করতে চাইলে': '2053575d7a47c949',
    'ব্রাহ্মণবাড়িয়া': 'ceb7a948390663bf',
    'ভ্যাম্পায়ার': '1c6084ae02925b02',
    'মন্তব্য': '3cfe5bb423382fdf',
    'মিরপুর-১০': '5fad7c48e9a2f31f',
    'ময়মনসিংহ': '41c5bb88b7368af5',
    'যশোর': 'c7f06d8726767a85',
    'রংপুর': '2bc99e3de16f16e9',
    'রাইডারের সামনে চেক করে নিতে হবে।': '39e565a3755141b8',
    'রাজশাহী': '6344d1fa64ad2c3c',
    'রায়পুর': '7701279f1a8772e6',
    'রায়েরবাগ': '66fe06ff2bf0f351',
    'রিটার্ন পলিসি': '6a8c74737c4a1044',
    'রিপ্লাই দিতে দেরি হলে': 'abfa33ca8d6b96f7',
    'রিফান্ড সময়': 'f0e4ed39f62aa626',
    'রিস্টক': '0c25ccfd6cddf645',
    'লাইভ ট্র্যাকিং': '04dddfa845ba989c',
    'শপ': '59a0fdd72aeb6ae5',
    'শপ অভিযোগ': '7ebe29575020b8f2',
    'শপ এড্রেস': 'd986f1671827eb3b',
    'শপ এড্রেস এর সাথে': 'b9fb4edd70a6d9ca',
    'শপ এড্রেস ১': 'fb1448313af07910',
    'শপ এড্রেস ২': '6f4515c84957c369',
    'শপ খোলা': 'dbb610f3e7b2d744',
    'শপ স্টক': '065f687fa7a94317',
    'শপ স্টক তথ্য': 'e39bb25e5330e132',
    'শাখা নেই': '4019f48a27c60031',
    'শার্ট': '71c6369dd2f2b6b3',
    'শিপিং': '767541de502d7547',
    'সকল শপ ১': '33b1579edfb5e119',
    'সকল শপ ২': 'ec909452a3d6299d',
    'সন্তুষ্ট করতে পারি নি': 'fa0763e78bec5bf7',
    'সন্তুষ্ট হয়ে রিভিউ দিলে': 'de9c0c4ee64cb84e',
    'সব প্রোডাক্ট': '2cf3e3358238fbb1',
    'সব শপ কমেন্ট': 'fcce85c6fbf8ef26',
    'সাইজ চার্ট': '818894d1343447b2',
    'সাইজ সাজেস্ট': '75780d3312d8b70e',
    'সাইজ স্টক আউট': '6e9b3426689c7485',
    'সাতক্ষীরা': '45175177b9408b60',
    'সাভার': '950d2bf88c187ca2',
    'সামার ফুড': '12b7e46f85fd21cf',
    'সালাম': 'ae5a3b75d656e73b',
    'সালামের উত্তর': 'bbdce43d417a0efb',
    'সিদ্ধিরগঞ্জ': '5f3e3c64cd9e27b0',
    'সিলেট': '582f7857310d0d8b',
    'সীতাকুণ্ড': '1c3afc8965d546e8',
    'স্টক থাকা সাপেক্ষে অফার চলবে': '8814ee1c0eaa60ec',
    'স্নিকার্স': 'b88a50981213ff6b',
    'স্মার্ট ওয়াচ': '37baeda07989ccd4',
    'হুডি': 'd7ee1ce7ff419326',
    '১১': 'b5f2e5a05decae6e',
    '৩': 'b411893f69f0e34a',
    '৬টি পেজ': '473f7e16a0158cc1',
    '৭ দিন': 'b0c4a54ea5991403',
}


def seed_path():
    """Locate the bundled custom_seed.json frozen or from source."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, SEED_NAME))
    candidates.append(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), SEED_NAME))
    candidates.append(os.path.join(os.getcwd(), SEED_NAME))
    for path in candidates:
        if os.path.exists(path):
            return path
    return candidates[0]


def clean_entry(name, text):
    """Validate one entry; returns {"name", "text"} or raises
    ValueError with a Bengali reason for the settings popup.

    The name is trimmed; the text is kept exactly as written except
    CRLF/CR line endings become LF (insertion uses Shift+Enter per
    line, so a stray \\r would double the break) and surrounding
    blank lines are trimmed -- inner lines/spaces are untouched."""
    name = str(name or "").strip()
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.strip("\n")
    if not name:
        raise ValueError("সাজেশনের নাম দিন — এই নাম লিখলেই সাজেশন আসবে।")
    if not text.strip():
        raise ValueError("সেভ করা লেখাটি দিন — সাজেশন বাছলে এটাই বসবে।")
    if "\n" in name or "\t" in name:
        raise ValueError("নাম এক লাইনের হতে হবে।")
    return {"name": name, "text": text}


def parse_entries(data):
    """Any accepted shape -> clean [{name, text}] (invalid rows are
    skipped, duplicate names keep the last text, order preserved)."""
    rows = []
    if isinstance(data, dict) and isinstance(data.get("entries"), list):
        rows = data["entries"]
    elif isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = [{"name": k, "text": v} for k, v in data.items()
                if isinstance(v, str)]
    entries = []
    seen = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            entry = clean_entry(row.get("name"), row.get("text"))
        except ValueError:
            continue
        key = entry["name"].casefold()
        if key in seen:
            entries[seen[key]] = entry
        else:
            seen[key] = len(entries)
            entries.append(entry)
    return entries


def load_entries_file(path):
    with open(path, encoding="utf-8") as fh:
        return parse_entries(json.load(fh))


def export_payload(entries, app_version="", seed_version=SEED_VERSION,
                   usage=None):
    payload = {"app": "Kolom Keyboard", "kind": KIND,
               "version": app_version, "seed_version": seed_version,
               "entries": [dict(e) for e in entries]}
    if usage:
        # v2.1.3 usage counts ride along in the user file only;
        # settings export calls without usage, so exported files
        # stay clean and older versions simply ignore the key.
        payload["usage"] = usage
    return payload


def parse_usage(data):
    """User-file usage metadata -> {name: {count, last}} (junk
    rows dropped; absent in old files -> {})."""
    raw = data.get("usage") if isinstance(data, dict) else None
    usage = {}
    if isinstance(raw, dict):
        for name, row in raw.items():
            if not isinstance(row, dict):
                continue
            try:
                count = int(row.get("count", 0))
                last = float(row.get("last", 0))
            except (TypeError, ValueError):
                continue
            if count > 0:
                usage[str(name)] = {"count": count, "last": last}
    return usage


def _text_hash(text):
    norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(norm.strip("\n").encode("utf-8")).hexdigest()[:16]


def migrate_entries(existing, new_seed, old_hashes=None):
    """Old-seed user list -> new seed, preserving user work.

    Untouched old-seed entries (name+text hash match) are dropped
    and replaced by the new seed in seed order.  User-added entries
    and edited entries (same name, different text) are kept: an
    edited entry whose name is in the new seed keeps the user's
    text at the seed position; other kept entries append after."""
    old_hashes = OLD_SEED_HASHES if old_hashes is None else old_hashes
    kept = {}
    extras = []
    for entry in parse_entries(existing):
        if old_hashes.get(entry["name"]) == _text_hash(entry["text"]):
            continue  # untouched old seed -> replaced below
        kept[entry["name"].casefold()] = entry
    result = []
    for entry in parse_entries(new_seed):
        result.append(kept.pop(entry["name"].casefold(), entry))
    extras = [e for e in parse_entries(existing)
              if e["name"].casefold() in kept]
    return result + extras


def parse_import(text):
    """Import file text -> entries, or ValueError (Bengali)."""
    try:
        data = json.loads(text)
    except Exception:
        raise ValueError("ফাইলটি পড়া যায়নি — এটি JSON ফাইল নয়।")
    entries = parse_entries(data)
    if not entries:
        raise ValueError("ফাইলে কোনো সাজেশন পাওয়া যায়নি। "
                         "প্রতিটিতে name ও text থাকতে হবে।")
    return entries


# -- price override (v2.1.2) ---------------------------------------------
# Typing "প্রাইস ২৮০০" inserts the saved প্রাইস message with ২৮০০ in
# place of the template's product price.  Only the amount that
# belongs to a price keyword is replaced: delivery charges
# (ডেলিভারি চার্জ ... ৭০/-), quantities (৩০ মিলি) and coupon amounts
# (৫০০ টাকা কুপন) never match, because the amount must follow a
# প্রাইস/প্রাইজ/মূল্য/দাম keyword and carry টাকা or /- itself.
_BN_DIGITS = "০১২৩৪৫৬৭৮৯"
_AMOUNT = r"[০-৯0-9][০-৯0-9,]*"
_PRICE_RE = re.compile(
    r"(?:প্রাইস|প্রাইজ|মূল্য|দাম|price|rate)"
    r"(?:[^\n০-৯0-9]{0,12}|\s*" + _AMOUNT + r"\s*(?:মিলি|ml|গ্রাম|কেজি|পিস|টি)\s*)"
    r"[:\-–=]?\s*(" + _AMOUNT + r")\s*(?:/-|টাকা|৳|tk\b|taka\b)",
    re.IGNORECASE)


def to_bangla_digits(value):
    """2800 / '২,৮০০' -> '২৮০০' (plain Bangla digits, no commas)."""
    digits = "".join(
        str(_BN_DIGITS.index(ch)) if ch in _BN_DIGITS else ch
        for ch in str(value) if ch in _BN_DIGITS or ch.isdigit())
    return digits.translate(str.maketrans("0123456789", _BN_DIGITS))


def parse_amount(text):
    """Typed amount ('২৮০০', '2800', '২,৮০০') -> int, else None."""
    raw = str(text or "").strip().replace(",", "")
    if not raw or any(ch not in _BN_DIGITS + "0123456789" for ch in raw):
        return None
    digits = "".join(str(_BN_DIGITS.index(ch)) if ch in _BN_DIGITS
                     else ch for ch in raw)
    value = int(digits)
    return value if 0 < value < 10000000 else None


@functools.lru_cache(maxsize=512)
def find_price(text):
    """(start, end, amount_str) of the template's product price,
    or None when the saved text has no price pattern."""
    m = _PRICE_RE.search(str(text or ""))
    if not m:
        return None
    return m.start(1), m.end(1), m.group(1)


def has_price(text):
    return find_price(text) is not None


def apply_price_override(text, amount):
    """Template text with ONLY the product price replaced by
    `amount` in Bangla digits.  No price pattern / no amount ->
    the text unchanged (default template)."""
    if amount is None:
        return text
    found = find_price(text)
    if not found:
        return text
    start, end, _old = found
    return text[:start] + to_bangla_digits(amount) + text[end:]


class CustomSuggestions:
    """The user's own suggestion list, persisted as JSON.

    Every mutation saves immediately (the list is small -- hundreds
    of entries at most -- and settings edits must never be lost)."""

    def __init__(self, path=None, entries=None, seed_version=SEED_VERSION,
                 usage=None):
        self.path = path
        self.entries = parse_entries(entries or [])
        self.seed_version = seed_version
        self.usage = parse_usage({"usage": usage}) if usage else {}
        self._match_names = None  # cached normalized names (smoothness)

    @classmethod
    def load(cls, path, seed=None):
        """Load the user file; first run (no user file) seeds from
        the bundled seed file and writes the user file, so later
        edits/deletes stick and the seed never comes back.  A
        corrupt user file loads empty WITHOUT being overwritten
        until the user actually changes something."""
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
                entries = parse_entries(data)
                version = data.get("seed_version", 1) \
                    if isinstance(data, dict) else 1
                if not isinstance(version, int) or version < SEED_VERSION:
                    seed = seed if seed is not None else seed_path()
                    try:
                        new_seed = load_entries_file(seed) \
                            if seed and os.path.exists(seed) else []
                    except Exception:
                        new_seed = []
                    if new_seed:
                        store = cls(path, migrate_entries(entries, new_seed),
                                    usage=parse_usage(data))
                        store.save()
                        return store
                return cls(path, entries, usage=parse_usage(data))
            except Exception:
                return cls(path, [])
        store = cls(path, [])
        seed = seed if seed is not None else seed_path()
        try:
            if seed and os.path.exists(seed):
                store.entries = load_entries_file(seed)
        except Exception:
            store.entries = []
        if path:
            store.save()
        return store

    # -- persistence ---------------------------------------------------
    def save(self):
        if not self.path:
            return
        try:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(export_payload(self.entries,
                                     seed_version=self.seed_version,
                                     usage=self.usage), fh,
                          ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)  # atomic-ish
        except Exception:
            pass

    # -- CRUD (settings page) -------------------------------------------
    def _index_of(self, name, skip=None):
        key = str(name or "").strip().casefold()
        for i, entry in enumerate(self.entries):
            if i != skip and entry["name"].casefold() == key:
                return i
        return None

    def add(self, name, text):
        entry = clean_entry(name, text)
        if self._index_of(entry["name"]) is not None:
            raise ValueError(
                f"“{entry['name']}” নামে সাজেশন আগেই আছে — "
                "নাম বদলে দিন বা আগেরটি সম্পাদনা করুন।")
        self.entries.append(entry)
        self.save()
        return len(self.entries) - 1

    def update(self, index, name, text):
        if not (0 <= index < len(self.entries)):
            raise ValueError("আগে তালিকা থেকে একটি সাজেশন বাছুন।")
        entry = clean_entry(name, text)
        if self._index_of(entry["name"], skip=index) is not None:
            raise ValueError(
                f"“{entry['name']}” নামে সাজেশন আগেই আছে।")
        old_name = self.entries[index]["name"]
        if old_name != entry["name"] and old_name in self.usage:
            self.usage[entry["name"]] = self.usage.pop(old_name)
        self.entries[index] = entry
        self.save()
        return index

    def delete(self, index):
        if not (0 <= index < len(self.entries)):
            return False
        self.usage.pop(self.entries[index]["name"], None)
        del self.entries[index]
        self.save()
        return True

    def search(self, query):
        """[(index, entry)] whose name or text contains the query
        (settings list filter; empty query = everything)."""
        q = normalize(str(query or "").strip()).casefold()
        if not q:
            return list(enumerate(self.entries))
        return [(i, e) for i, e in enumerate(self.entries)
                if q in normalize(e["name"]).casefold()
                or q in normalize(e["text"]).casefold()]

    def import_entries(self, entries):
        """Merge imported entries: same name updates its text, new
        names append.  Returns (added, updated)."""
        added = updated = 0
        for entry in parse_entries(entries):
            at = self._index_of(entry["name"])
            if at is None:
                self.entries.append(entry)
                added += 1
            else:
                self.entries[at] = entry
                updated += 1
        if added or updated:
            self.save()
        return added, updated

    # -- usage ranking (v2.1.3) ------------------------------------------
    def record_use(self, name):
        """Count one insertion of a saved message (Tab/click).
        Persisted in the user file's usage metadata; frequently
        used messages then rank first in the popup."""
        key = str(name or "").strip()
        if not key:
            return
        row = self.usage.setdefault(key, {"count": 0, "last": 0.0})
        row["count"] += 1
        row["last"] = time.time()
        self.save()

    def usage_rank(self, name):
        """(count, last_used) for ranking; (0, 0.0) if never used."""
        row = self.usage.get(str(name or ""))
        if not row:
            return (0, 0.0)
        return (row.get("count", 0), row.get("last", 0.0))

    # -- popup matching ---------------------------------------------------
    def match(self, typed, raw="", limit=3):
        """Entries for the popup rows 3-5, best first.

        The typed Bangla text and the raw English keystrokes are
        both matched against entry names, so a Bangla name answers
        to its Bangla prefix and an English name to the keys as
        typed.  Ranking: name starts with typed/raw, then a word
        inside the name starts with it, then it appears anywhere
        in the name.  Original list order breaks ties (the order
        the user arranged in settings)."""
        queries = []
        for q in (normalize(str(typed or "")).strip(),
                  str(raw or "").strip()):
            q = q.casefold()
            if q and q not in queries:
                queries.append(q)
        if not queries or limit <= 0:
            return []
        # Normalized names are cached (rebuilt only when the
        # name list changes) so each keystroke stays cheap.
        names_key = tuple(e["name"] for e in self.entries)
        if self._match_names is None \
                or self._match_names[0] != names_key:
            prepared = []
            for entry in self.entries:
                name = normalize(entry["name"]).casefold()
                words = name.replace("-", " ").replace("_", " ").split()
                prepared.append((name, words))
            self._match_names = (names_key, prepared)
        scored = []
        for order, entry in enumerate(self.entries):
            name, words = self._match_names[1][order]
            best = None
            for q in queries:
                if name.startswith(q):
                    rank = 0
                elif any(w.startswith(q) for w in words):
                    rank = 1
                elif q in name:
                    rank = 2
                else:
                    continue
                best = rank if best is None else min(best, rank)
            if best is not None:
                count, last = self.usage_rank(entry["name"])
                scored.append((best, -count, -last, order, entry))
        scored.sort(key=lambda item: item[:4])
        return [entry for *_key, entry in scored[:limit]]

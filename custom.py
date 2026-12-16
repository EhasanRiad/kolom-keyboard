"""আমার নিজের সাজেশন (custom snippets) for Kolom Keyboard v2.1.0.

Pure Python, no platform/Qt imports: entries are {name, text} pairs --
a short trigger name the user types, and the big saved message under
it that gets inserted when the suggestion is chosen.

Storage: %APPDATA%\\KolomKeyboard\\custom_suggestions.json (the app
passes the path).  On first run, when the user file does not exist
yet, the bundled custom_seed.json is loaded and copied into the user
file, so the shipped examples (or the owner's saved messages dropped
into the seed before a build) are editable/deletable like any entry
and are never re-seeded over the user's own list afterwards.

File format (user file, seed file, export file all share it):

    {"app": "Kolom Keyboard", "kind": "kolom-custom-suggestions",
     "version": "2.1.0",
     "entries": [{"name": "দাম", "text": "আসসালামু আলাইকুম...\\n..."},
                 ...]}

Import also accepts a bare list of {name, text} objects and a plain
{"নাম": "লেখা", ...} mapping, so hand-made files still load.
"""

import json
import os
import sys

from suggestions import normalize

KIND = "kolom-custom-suggestions"
SEED_NAME = "custom_seed.json"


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


def export_payload(entries, app_version=""):
    return {"app": "Kolom Keyboard", "kind": KIND,
            "version": app_version,
            "entries": [dict(e) for e in entries]}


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


class CustomSuggestions:
    """The user's own suggestion list, persisted as JSON.

    Every mutation saves immediately (the list is small -- hundreds
    of entries at most -- and settings edits must never be lost)."""

    def __init__(self, path=None, entries=None):
        self.path = path
        self.entries = parse_entries(entries or [])

    @classmethod
    def load(cls, path, seed=None):
        """Load the user file; first run (no user file) seeds from
        the bundled seed file and writes the user file, so later
        edits/deletes stick and the seed never comes back.  A
        corrupt user file loads empty WITHOUT being overwritten
        until the user actually changes something."""
        if path and os.path.exists(path):
            try:
                return cls(path, load_entries_file(path))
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
                json.dump(export_payload(self.entries), fh,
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
        self.entries[index] = entry
        self.save()
        return index

    def delete(self, index):
        if not (0 <= index < len(self.entries)):
            return False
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
        scored = []
        for order, entry in enumerate(self.entries):
            name = normalize(entry["name"]).casefold()
            words = name.replace("-", " ").replace("_", " ").split()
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
                scored.append((best, order, entry))
        scored.sort(key=lambda item: (item[0], item[1]))
        return [entry for _rank, _order, entry in scored[:limit]]

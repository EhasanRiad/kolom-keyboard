"""Automatic Bengali word suggestions for Kolom Keyboard.

Pure Python, no platform imports: the dictionary is a frequency-ordered
word list (words_bn.txt, see its header for source/licence), prefix
lookup is a bisect over a sorted copy, and words the user commits are
learned into a small JSON file and ranked above the dictionary.
"""

import bisect
import heapq
import json
import threading
import os
import re
import sys
import time

# য+় / ড+় / ঢ+় (two codepoints, as in many corpora) -> single codepoint
# forms the keyboard itself produces, so prefix matching lines up.
_NUKTA = {"\u09af\u09bc": "\u09df", "\u09a1\u09bc": "\u09dc", "\u09a2\u09bc": "\u09dd"}


def normalize(word):
    for decomposed, composed in _NUKTA.items():
        word = word.replace(decomposed, composed)
    return word


def words_path():
    """Locate words_bn.txt frozen (PyInstaller) or from source."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "words_bn.txt"))
    candidates.append(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "words_bn.txt"))
    candidates.append(os.path.join(os.getcwd(), "words_bn.txt"))
    for path in candidates:
        if os.path.exists(path):
            return path
    return candidates[0]


def load_words(path=None):
    words = []
    seen = set()
    try:
        with open(path or words_path(), encoding="utf-8") as fh:
            for line in fh:
                word = normalize(line.strip())
                if not word or word.startswith("#") or word in seen:
                    continue
                seen.add(word)
                words.append(word)
    except OSError:
        pass
    return words


def is_bengali_word(word):
    """Learnable/suggestible: Bengali letters only, no digits.
    Two codepoints minimum so কি/না/তো-type short words learn too."""
    if len(word) < 2:
        return False
    return all("\u0980" <= ch <= "\u09ff" and not ("\u09e6" <= ch <= "\u09ef")
               for ch in word)


class UserWords:
    """Committed-word counts persisted as JSON (corruption-tolerant)."""

    MAX_WORDS = 5000

    def __init__(self, path=None, counts=None):
        self.path = path
        # counts: word -> {"c": count, "t": last-used epoch}
        self.counts = {}
        for k, v in dict(counts or {}).items():
            if isinstance(v, dict):
                self.counts[k] = {"c": int(v.get("c", 0)),
                                  "t": float(v.get("t", 0))}
            else:
                self.counts[k] = {"c": int(v), "t": 0.0}

    @classmethod
    def load(cls, path):
        counts = {}
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                counts = {normalize(str(k)): v
                          for k, v in data.items()
                          if (isinstance(v, (int, float)) and v > 0)
                          or (isinstance(v, dict) and v.get("c", 0) > 0)}
        except Exception:
            counts = {}
        return cls(path, counts)

    def learn(self, word):
        word = normalize(word.strip())
        if not is_bengali_word(word):
            return False
        entry = self.counts.get(word, {"c": 0, "t": 0.0})
        entry["c"] += 1
        entry["t"] = time.time()
        self.counts[word] = entry
        if len(self.counts) > self.MAX_WORDS:
            keep = {k for k, _v in sorted(
                self.counts.items(),
                key=lambda kv: (kv[1]["c"], kv[1]["t"]),
                reverse=True)[:self.MAX_WORDS]}
            for k in list(self.counts):  # in-place: engine holds ref
                if k not in keep:
                    del self.counts[k]
        self.save()
        return True

    def is_learned(self, word):
        return normalize(word.strip()) in self.counts

    def sorted_words(self):
        """[(word, count), ...] most-used first (settings list)."""
        return sorted(
            ((w, v.get("c", 0)) for w, v in self.counts.items()),
            key=lambda kv: (-kv[1], kv[0]))

    def delete(self, word):
        """Forget one learned word (in place: the suggestion
        engine holds a reference to self.counts)."""
        word = normalize(word.strip())
        if word not in self.counts:
            return False
        del self.counts[word]
        self.save()
        return True

    def clear(self):
        count = len(self.counts)
        self.counts.clear()     # in place, see delete()
        self.save()
        return count

    # Smooth typing: when deferred_save is on, learn()/delete() only
    # mark the file dirty and one timer writes it ~2 s after the last
    # change, so a word commit never waits on the disk.  flush() is
    # called on exit.  Default off keeps the original immediate save.
    deferred_save = False
    _timer = None
    _lock = threading.Lock()

    def save(self):
        if not self.path:
            return
        if self.deferred_save:
            with self._lock:
                if self._timer is None:
                    t = threading.Timer(2.0, self.flush)
                    t.daemon = True
                    self._timer = t
                    t.start()
            return
        self._write()

    def flush(self):
        """Write now (cancels a pending deferred write)."""
        with self._lock:
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
        self._write()

    def _write(self):
        if not self.path:
            return
        try:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.counts, fh, ensure_ascii=False)
            os.replace(tmp, self.path)  # atomic-ish
        except Exception:
            pass


class SuggestionEngine:
    """Prefix suggestions: learned words first, then dictionary
    frequency order, shorter word as tiebreak."""

    def __init__(self, words, user_counts=None):
        self.words = list(words)               # frequency order
        self.rank = {w: i for i, w in enumerate(self.words)}
        self.sorted_words = sorted(self.words)  # for bisect prefix scan
        self.user_counts = user_counts if user_counts is not None else {}
        self._cache = {}

    def suggest(self, prefix, limit=8):
        prefix = normalize(prefix)
        sig = tuple(sorted(
            (w, str(v)) for w, v in self.user_counts.items()
            if w.startswith(prefix)))
        key = (prefix, limit, sig)
        if key in self._cache:
            return list(self._cache[key])
        result = self._suggest(prefix, limit)
        if len(self._cache) > 2000:
            self._cache.clear()
        self._cache[key] = list(result)
        return result

    def _suggest(self, prefix, limit=8):
        if len(prefix) < 1:
            return []
        def _ct(w):
            v = self.user_counts.get(w, 0)
            if isinstance(v, dict):
                return v.get("c", 0), v.get("t", 0)
            return v, 0
        learned = [w for w in self.user_counts
                   if w.startswith(prefix) and w != prefix]
        learned.sort(key=lambda w: (-_ct(w)[0], -_ct(w)[1], len(w), w))
        result = learned[:limit]
        if len(result) >= limit:
            return result
        lo = bisect.bisect_left(self.sorted_words, prefix)
        hi = bisect.bisect_left(self.sorted_words, prefix + "\uffff")
        candidates = []
        for word in self.sorted_words[lo:hi]:
            if word != prefix and word not in self.user_counts:
                candidates.append(word)
            # 1-letter prefixes (v1.6.8 popup from first letter)
            # match thousands of words; scan them all so frequency
            # order, not alphabetical order, picks the best.
            if len(candidates) > 20000:
                break
        need = limit - len(result)
        if len(candidates) > need * 20:
            best = heapq.nsmallest(
                need, candidates, key=lambda w: (self.rank[w], len(w)))
        else:
            candidates.sort(key=lambda w: (self.rank[w], len(w)))
            best = candidates[:need]
        result.extend(best)
        return result


_BOUNDARIES = " \n\t"
_PUNCT = "।,.;:!?()[]{}\"'`~@#$%^&*+=<>|/\\-–—…"
_SEGMENT_RE = re.compile(r"[^ \n\t" + re.escape(_PUNCT) + r"]*$")


def current_segment(emitted, mode):
    """(rendered_segment, unicode_prefix) for the word being typed.

    rendered_segment is the tail of `emitted` that accepting a
    suggestion would replace; unicode_prefix is what dictionary
    matching runs on (ANSI decoded, provisional ◌ stripped)."""
    if not emitted or emitted[-1] in _BOUNDARIES:
        return "", ""
    if mode == "bijoy_ansi":
        segment = re.split(r"[ \n\t]", emitted)[-1]
        from converter import bijoy_to_unicode
        prefix = bijoy_to_unicode(segment)
        prefix = _SEGMENT_RE.search(prefix).group(0)
        return segment, normalize(prefix)
    segment = _SEGMENT_RE.search(emitted).group(0)
    prefix = segment
    # A pending pre-kar/hasant shows as ◌ি / ◌ে / ◌্ at the cursor:
    # that kar belongs to a consonant that has not arrived yet, so it
    # is not part of the prefix yet (আ◌ি -> prefix আ, no suggestions).
    prefix = re.sub(r"◌[ািীুূৃেৈোৌৗ্]?$", "", prefix)
    prefix = prefix.replace("◌", "")
    return segment, normalize(prefix)

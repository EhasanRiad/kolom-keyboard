"""Key-decision logic: which keys to suppress, what to synthesize.

No platform imports -- the Windows hook (win_hook.py) translates real
key events into calls here and executes the returned jobs in order
through a worker queue, so synthesized text can never be overtaken
by a later physical key (e.g. Space committing a word).

A decision is a dict:
    suppress: bool            swallow the physical key?
    jobs:     list of tuples  ("text", str) | ("backspace", n) | ("key", vk)
    mode:     str or None     new mode if a mode switch happened
    suggestions: list[str]    popup rows to show now (may be []), max 5
                              (v1.6.8, Ehasan's spec): row 1 = raw English
                              keystrokes typed ("rfv" for পার, even in
                              Unicode mode), row 2 = the exact Bangla word
                              being typed (always, even 1 letter), rows
                              3-5 = dictionary suggestions (learned words
                              first, exact word never duplicated).  Shows
                              from the first Bangla letter; rows 1-2 show
                              even with no dictionary match.  Pure-digit
                              input (v1.6.9) shows only 2 rows: row 1 =
                              English digits as typed ("123"), row 2 =
                              Bangla digits ("১২৩", selected); no
                              dictionary rows.  Digit keys always type
                              digits (v1.7.0: no number-key selection);
                              arrows/Tab/click select, Enter sends.
                              Symbol sequences (v1.8.1: (ঢ#০), #, পার,)
                              likewise show only rows 1-2 -- raw keys /
                              exact typed sequence -- never nothing.
                              Custom mode (v2.1.0, আমার নিজের সাজেশন):
                              dictionary rows OFF; rows 3-5 are the
                              user's own saved suggestions matching
                              the typed name.  Arrows only highlight
                              a custom row (big text is not live-
                              replaced); Tab/click inserts the full
                              saved text exactly, no trailing space.
                              Enter still sends the typed word as-is.
    suggestion_highlight: int highlighted row index (starts at row 2,
                              the typed word).  Arrow Up/Down moves it
                              AND live-replaces the word in the text with
                              the highlighted row (no confirm needed);
                              Enter sends whatever word is in the text.
    committed:   str or None  Bangla word just committed (for learning)
    voice_toggle: bool        Ctrl+Alt+V pressed (start/stop dictation)
    voice_cancel: bool        Esc pressed while dictating (discard)
"""

import re

from engine import CompositionEngine, MODES, BANGLA_MODES
import custom as _custom

# Virtual-key codes (Windows values, plain ints so this stays portable)
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR, VK_NEXT, VK_END, VK_HOME = 0x21, 0x22, 0x23, 0x24
VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 0x25, 0x26, 0x27, 0x28
VK_INSERT, VK_DELETE = 0x2D, 0x2E
VK_F1 = 0x70
VK_F12 = 0x7B

_RESET_KEYS = {
    VK_ESCAPE, VK_PRIOR, VK_NEXT, VK_END, VK_HOME,
    VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN, VK_INSERT, VK_DELETE,
    0x5B, 0x5C, 0x5D,  # LWin, RWin, Apps/Menu
} | set(range(VK_F1, VK_F12 + 1))

# OEM keys: vk -> (unshifted, shifted) on a US layout
_OEM = {
    0xBA: (";", ":"),    # VK_OEM_1
    0xBB: ("=", "+"),    # VK_OEM_PLUS
    0xBC: (",", "<"),    # VK_OEM_COMMA
    0xBD: ("-", "_"),    # VK_OEM_MINUS
    0xBE: (".", ">"),    # VK_OEM_PERIOD
    0xBF: ("/", "?"),    # VK_OEM_2
    0xC0: ("`", "~"),    # VK_OEM_3
    0xDB: ("[", "{"),    # VK_OEM_4
    0xDC: ("\\", "|"),   # VK_OEM_5
    0xDD: ("]", "}"),    # VK_OEM_6
    0xDE: ("'", '"'),    # VK_OEM_7
}
_DIGIT_SHIFT = ")!@#$%^&*("

# Ctrl+Alt+<key> mode switches
_MODE_KEYS = {
    ord("E"): "english",
    ord("U"): "bijoy_unicode",
    ord("B"): "bijoy_ansi",
    ord("P"): "probhat",
    ord("F"): "phonetic",
    ord("1"): "english",
    ord("2"): "bijoy_unicode",
    ord("3"): "bijoy_ansi",
    ord("4"): "probhat",
    ord("5"): "phonetic",
}

# Space/enter/tab are boundary tokens kept in the session history
# (engine.BOUNDARY_TOKENS): Backspace can delete them and continue
# into the previous word, deleting in typed/visual (Bijoy) order.
# Punctuation also stays in history -- nothing resets the buffer
# except mouse click, navigation/reset keys, Ctrl/Alt combos and
# mode switches.
_BOUNDARY_VK = {VK_SPACE: " ", VK_RETURN: "\n", VK_TAB: "\t"}

# Main 3 modes always visible; Probhat/Phonetic are opt-in from
# settings (Ehasan's v1.3.0 direction).
MAIN_MODES = ("english", "bijoy_unicode", "bijoy_ansi")
OPTIONAL_MODES = ("probhat", "phonetic")


def vk_to_token(vk, shift, caps):
    """Physical key -> character token, or None if not printable."""
    if 0x41 <= vk <= 0x5A:  # A-Z
        ch = chr(vk)
        return ch if (shift ^ caps) else ch.lower()
    if 0x30 <= vk <= 0x39:  # 0-9
        return _DIGIT_SHIFT[vk - 0x30] if shift else chr(vk)
    if 0x60 <= vk <= 0x69:  # numpad 0-9
        return str(vk - 0x60)
    if vk in (0x6A, 0x6B, 0x6D, 0x6E, 0x6F):  # numpad * + - . /
        return {0x6A: "*", 0x6B: "+", 0x6D: "-", 0x6E: ".", 0x6F: "/"}[vk]
    if vk in _OEM:
        return _OEM[vk][1] if shift else _OEM[vk][0]
    return None


def _has_bangla_letter(prefix):
    """Popup gate: at least one real Bangla letter typed (1 letter
    is enough, v1.6.8; bare kar/punctuation does not open)."""
    return any("\u0985" <= ch <= "\u09b9" or "\u09dc" <= ch <= "\u09e1"
               for ch in prefix)


_BANGLA_DIGITS = "০১২৩৪৫৬৭৮৯"

# Punctuation/symbols that end a dictionary word segment.  A typed
# chunk containing any of these is a symbol SEQUENCE (v1.8.1), not
# a pure word: popup shows rows 1-2 only, for the whole sequence.
_SEQUENCE_SYMBOLS = set("।॥,.;:!?()[]{}\"'`~@#$%^&*+=<>|/\\-–—…")


def _is_bangla_digits(prefix):
    """Pure-digit segment (v1.6.9): every char a Bangla digit.
    All Bangla modes already render typed digits as Bangla digits
    (ANSI stores them as ASCII glyphs, decoded back to Bangla), so
    the text on screen matches row 2, the selected row."""
    return bool(prefix) and all(ch in _BANGLA_DIGITS for ch in prefix)


def _pass():
    return {"suppress": False, "jobs": [], "mode": None,
            "suggestions": [], "suggestion_highlight": 0,
            "committed": None,
            "voice_toggle": False, "voice_cancel": False}


class KeyboardController:
    def __init__(self, mode="bijoy_unicode", enabled_modes=None,
                 suggester=None, suggestions_enabled=True,
                 custom_enabled=False, custom_store=None):
        # enabled_modes=None means all five (library/test default);
        # the app passes main 3 + whichever optional modes are on.
        self.enabled_modes = tuple(
            m for m in MODES
            if enabled_modes is None or m in enabled_modes or m in MAIN_MODES)
        if mode not in self.enabled_modes:
            mode = "bijoy_unicode"
        self.engine = CompositionEngine(mode)
        self.mode = mode
        self.last_bangla = mode if mode in BANGLA_MODES else "bijoy_unicode"
        self.suggester = suggester
        self.suggestions_enabled = suggestions_enabled
        # আমার নিজের সাজেশন (v2.1.0): custom_store is a
        # custom.CustomSuggestions (or anything with
        # match(typed, raw, limit) -> [{name, text}]).
        self.custom_enabled = bool(custom_enabled)
        self.custom_store = custom_store
        # Entries behind popup rows 3-5 in custom mode, parallel
        # to current_suggestions[2:]; [] in normal mode.
        self.current_custom = []
        # (amount, replace_chars) while the popup is a price-
        # override row set ("প্রাইস ২৮০০", v2.1.2), else None.
        self._custom_price = None
        # Internal rows: [raw English keys, exact typed word,
        # dictionary word, ...] -- Bangla rows stay Unicode;
        # display_suggestions() encodes for ANSI mode.
        self.current_suggestions = []
        self.suggestion_highlight = 0
        self._suggestions_dismissed = False
        # True while the popup is the 2-row symbol-sequence popup
        # ((ঢ#০) etc.): preview/accept replace the whole chunk.
        self._sequence_popup = False
        self.voice_recording = False   # app sets this while dictating

    # -- mode switching ---------------------------------------------------
    def set_mode(self, mode):
        if mode not in MODES or mode not in self.enabled_modes:
            return None
        self.mode = mode
        if mode in BANGLA_MODES:
            self.last_bangla = mode
        self.engine.set_mode(mode)
        self._clear_suggestions()
        return mode

    def set_enabled_modes(self, enabled_modes):
        """Apply the settings toggles.  Returns the new mode if the
        active optional mode was just disabled (switches to Bijoy
        Unicode immediately), else None."""
        self.enabled_modes = tuple(
            m for m in MODES if m in enabled_modes or m in MAIN_MODES)
        if self.last_bangla not in self.enabled_modes:
            self.last_bangla = "bijoy_unicode"
        if self.mode not in self.enabled_modes:
            return self.set_mode("bijoy_unicode")
        return None

    def cycle_mode(self):
        """Next enabled mode in order (toolbar mode-label click,
        v2.1.2): English -> Bijoy Unicode -> Bijoy ANSI ->
        Probhat/Phonetic when enabled -> wrap to English."""
        modes = self.enabled_modes
        if self.mode not in modes:
            return self.set_mode(modes[0])
        return self.set_mode(modes[(modes.index(self.mode) + 1)
                                   % len(modes)])

    def toggle(self):
        target = self.last_bangla
        if target not in self.enabled_modes:
            target = "bijoy_unicode"
        return self.set_mode(
            target if self.mode == "english" else "english")

    def reset_buffer(self):
        self.engine.reset()
        self._clear_suggestions()

    # -- word suggestions ---------------------------------------------------
    @property
    def _digit_popup(self):
        """True while the 2-row number popup (123 / ১২৩) shows."""
        rows = self.current_suggestions
        return (len(rows) == 2 and rows[0].isascii()
                and rows[0].isdigit() and _is_bangla_digits(rows[1]))

    def _clear_suggestions(self):
        self.current_suggestions = []
        self.current_custom = []
        self._custom_price = None
        self.suggestion_highlight = 0
        self._suggestions_dismissed = False
        self._sequence_popup = False

    def _custom_rows(self, typed, raw):
        """(names, entries) for rows 3-5 in custom mode."""
        if not self.custom_enabled or self.custom_store is None:
            return [], []
        try:
            entries = self.custom_store.match(typed, raw, limit=3)
        except Exception:
            entries = []
        return [e["name"] for e in entries], list(entries)

    def _price_rows(self, seq_rendered, seq_unicode, seq_raw):
        """Price-override popup rows, or None.

        Two typed forms name a saved entry that contains a
        product price and give the new amount:
          "প্রাইস ২৮০০" / "প্রাইস 2800"  (name, space, amount)
          "প্রা১২০০" / "প্রাইস1200"      (name prefix + amount,
                                          no space, v2.1.3)
        Rows: raw keys, exact typed text, then the matching
        saved messages hinted with the new price; the first
        saved row is highlighted so Tab inserts it with the
        price swapped.  Frequently used messages rank first
        (v2.1.3).  No amount / no priced match -> None, and the
        normal popup (rows 1-2 unconditional) takes over, so
        ordinary typing and digit rows are unaffected."""
        if not self.custom_enabled or self.custom_store is None:
            return None
        entries = getattr(self.custom_store, "entries", None) or []
        priced = [e for e in entries if _custom.has_price(e["text"])]
        if not priced:
            return None

        def rendered(name):
            if self.mode == "bijoy_ansi":
                from converter import unicode_to_bijoy
                return unicode_to_bijoy(name)
            return name

        def usage_key(item):
            entry, _n, exact_rank = item
            rank = getattr(self.custom_store, "usage_rank", None)
            count, last = rank(entry["name"]) if rank else (0, 0.0)
            return (exact_rank, -count, -last)

        amount = _custom.parse_amount(seq_unicode)
        found = []          # [(entry, replace_chars, exact_rank)]
        row2 = None
        if amount is not None:
            # "<name> <amount>": amount is the current chunk, the
            # word(s) before the space name the saved entry.
            emitted = self.engine.emitted
            if not emitted.endswith(seq_rendered):
                return None
            before = emitted[:-len(seq_rendered)]
            if not before.endswith(" "):
                return None
            before = before[:-1]
            for entry in priced:
                rend = rendered(entry["name"])
                if before == rend or before.endswith(" " + rend):
                    found.append((entry,
                                  len(rend) + 1 + len(seq_rendered), 0))
            if not found:
                # Typed name is a prefix of the saved name
                # ("সামার ১২০০" -> সামার ফুড, "প্রা ১২০০" -> প্রাইস).
                typed = before.rsplit(" ", 1)[-1] \
                    if " " in before else before
                if self.mode == "bijoy_ansi":
                    from converter import bijoy_to_unicode
                    typed_unicode = bijoy_to_unicode(typed)
                else:
                    typed_unicode = typed
                if len(typed_unicode) >= 2:
                    for entry in priced:
                        if entry["name"].startswith(typed_unicode) \
                                and entry["name"] != typed_unicode:
                            found.append(
                                (entry,
                                 len(typed) + 1 + len(seq_rendered), 1))
            row2 = _custom.to_bangla_digits(amount)
        else:
            # "<prefix><amount>" with no space (প্রা১২০০): the
            # whole chunk is name-prefix immediately followed by
            # digits.  Prefix needs at least 2 characters; only
            # priced entries match, so a digit suffix on an
            # ordinary word never hijacks the popup.
            m = re.match(r"^(.+?)([০-৯0-9][০-৯0-9,]*)$",
                         seq_unicode or "")
            if not m:
                return None
            prefix, digits = m.group(1), m.group(2)
            amount = _custom.parse_amount(digits)
            if amount is None or len(prefix) < 2 \
                    or prefix.endswith(" "):
                return None
            compact = prefix.replace(" ", "")
            for entry in priced:
                name = entry["name"]
                if name == prefix or name.replace(" ", "") == compact:
                    found.append((entry, len(seq_rendered), 0))
                elif name.startswith(prefix) \
                        or name.replace(" ", "").startswith(compact):
                    found.append((entry, len(seq_rendered), 1))
            if not found and seq_raw:
                # English-named entry typed by its raw keys
                # ("price1200" in a Bangla mode).
                m2 = re.match(r"^([A-Za-z][A-Za-z ]*?)([0-9][0-9,]*)$",
                              seq_raw)
                if m2 and len(m2.group(1).strip()) >= 2:
                    raw_prefix = m2.group(1).strip().casefold()
                    for entry in priced:
                        name = entry["name"].casefold()
                        if name == raw_prefix:
                            found.append((entry, len(seq_rendered), 0))
                        elif name.startswith(raw_prefix):
                            found.append((entry, len(seq_rendered), 1))
            row2 = seq_unicode
        if not found:
            return None
        found.sort(key=usage_key)
        found = found[:3]
        bangla = _custom.to_bangla_digits(amount)
        self.current_custom = [
            dict(entry, _price_amount=amount, _replace_chars=n)
            for entry, n, _r in found]
        self._custom_price = (amount, found[0][1])
        self.current_suggestions = [seq_raw or seq_unicode, row2] + [
            f"{entry['name']} — {bangla} টাকা"
            for entry, _n, _r in found]
        self.suggestion_highlight = 2
        self._sequence_popup = False
        return self.current_suggestions

    def _update_suggestions(self):
        """Rebuild the 5-row popup for the word being typed.

        Row 1 raw English keys, row 2 exact typed Bangla word
        (selected by default), rows 3-5 dictionary suggestions
        with learned words first and the exact word excluded.
        Rows 1-2 are UNCONDITIONAL while anything is being typed
        (Ehasan v1.8.0, completed v1.8.1): whatever he types --
        a word with no dictionary match, a lone kar/hasant
        (◌ি, ি, ৃ), digits, mixed letters+digits, or a symbol
        sequence like (ঢ#০) / # / পার, -- in Bijoy Unicode/ANSI,
        Probhat or Phonetic, row 1 shows the raw English keys
        and row 2 the exact typed text.  Rows 3-5 appear only
        for a pure word the dictionary actually matches; symbol
        sequences and pure digits show rows 1-2 only.  The popup
        closes only at a boundary (space/enter/tab), on Esc, or
        when the sequence is backspaced away entirely."""
        if (not self.suggestions_enabled
                or (self.suggester is None and not self.custom_enabled)
                or self.mode == "english" or self._suggestions_dismissed):
            dismissed = self._suggestions_dismissed
            self._clear_suggestions()
            self._suggestions_dismissed = dismissed
            return self.current_suggestions
        seq_rendered, seq_unicode, seq_raw = \
            self.engine.current_sequence()
        if not seq_rendered:
            # Nothing typed in this chunk (start / after boundary).
            self._clear_suggestions()
            return self.current_suggestions
        if self._price_rows(seq_rendered, seq_unicode, seq_raw):
            return self.current_suggestions
        self._custom_price = None
        segment, prefix = self.engine.current_word()
        # Symbol sequence?  The word segment stops at punctuation,
        # so any chunk whose segment is shorter than the whole
        # rendered sequence -- or whose text contains a symbol
        # (ANSI segment keeps glyphs, so check the decoded text)
        # -- is a sequence, not a pure word.  Root cause of the
        # (ঢ#০) bug: segment was "" (trailing ")"), so the old
        # code hid the popup entirely.
        if segment != seq_rendered or any(
                ch in _SEQUENCE_SYMBOLS
                or (ch.isascii() and ch.isalpha())
                for ch in seq_unicode):
            self._sequence_popup = True
            names, self.current_custom = self._custom_rows(
                seq_unicode, seq_raw)
            self.current_suggestions = [seq_raw or seq_unicode,
                                        seq_unicode] + names
            self.suggestion_highlight = 1   # typed sequence selected
            return self.current_suggestions
        self._sequence_popup = False
        if _is_bangla_digits(prefix):
            # Number system (Ehasan v1.6.9): no dictionary rows.
            # Row 1 = English digits as typed, row 2 = Bangla
            # digits (already in the text, selected by default).
            raw = self.engine.current_word_raw_keys()
            if not (raw and raw.isascii() and raw.isdigit()):
                raw = "".join(str(_BANGLA_DIGITS.index(ch))
                              for ch in prefix)
            names, self.current_custom = self._custom_rows(prefix, raw)
            self.current_suggestions = [raw, prefix] + names
            self.suggestion_highlight = 1
            return self.current_suggestions
        if not segment:
            # No active typed word (after space/punctuation):
            # nothing to show rows 1-2 for.
            self._clear_suggestions()
            return self.current_suggestions
        # The exact typed word for row 2.  Normally the Unicode
        # prefix; for a lone pending kar/hasant the prefix is
        # empty (◌ি strips to ""), so fall back to what is
        # actually on screen (ANSI: decode the glyph segment).
        typed = prefix
        if not typed:
            if self.mode == "bijoy_ansi":
                from converter import bijoy_to_unicode
                typed = bijoy_to_unicode(segment) or segment
            else:
                typed = segment
        raw = self.engine.current_word_raw_keys() or typed
        if self.custom_enabled:
            # Dictionary OFF (Ehasan v2.1.0): rows 3-5 are his own
            # saved suggestions matching the typed name.  Matching
            # runs on the typed Bangla AND the raw keys, and also
            # for a lone kar (typed fallback), so rows 1-2 plus a
            # match can show from the very first keystroke.
            names, self.current_custom = self._custom_rows(typed, raw)
            self.current_suggestions = [raw, typed] + names
        else:
            self.current_custom = []
            words = []
            if _has_bangla_letter(prefix):
                words = [w for w in self.suggester.suggest(prefix, limit=3)
                         if w != prefix]
            self.current_suggestions = [raw, typed] + words[:3]
        self.suggestion_highlight = 1   # typed word selected
        return self.current_suggestions

    def display_suggestions(self):
        """Popup rows as shown.  Row 1 is the raw English
        keystrokes in every mode (Kontho: "rfv" for পার even in
        Unicode mode; Phonetic "amar"; ANSI likewise the typed
        keys, not SutonnyMJ glyphs).  Rows 2-5 are Bangla,
        ANSI-encoded in Bijoy ANSI mode."""
        if not self.current_suggestions:
            return []
        if self.custom_enabled or self._digit_popup \
                or self._sequence_popup \
                or len(self.current_suggestions) == 2:
            # Custom mode rows show exactly as saved (names may be
            # English/mixed; ANSI-encoding them would corrupt the
            # name, and the inserted text is exact anyway).
            # Any 2-row popup (digits, symbol sequence, or a word
            # with no dictionary match): row 2 must SHOW the
            # Bangla text even in ANSI mode -- encoding (ঢ#০)
            # would give (X#0), looking like row 1, and the app
            # paints 2-row popups in the normal font, not
            # SutonnyMJ.  Accept/preview still encodes internally
            # for the document.  3-5 row ANSI popups keep glyph
            # rows (painted in SutonnyMJ).
            return list(self.current_suggestions)
        rows = [self.current_suggestions[0]]
        rest = self.current_suggestions[1:]
        if self.mode == "bijoy_ansi":
            from converter import unicode_to_bijoy
            rows.extend(unicode_to_bijoy(w) for w in rest)
        else:
            rows.extend(rest)
        return rows

    # Name used in the v1.6.4 row-1 display spec.
    suggestion_display = display_suggestions

    def set_suggestion_highlight(self, index):
        """Move the highlight only (no text change).  True if changed.
        Arrow keys use preview_suggestion() instead, which also
        live-replaces the word in the text.  Mouse hover does
        nothing (v1.7.0)."""
        if 0 <= index < len(self.current_suggestions) \
                and index != self.suggestion_highlight:
            self.suggestion_highlight = index
            return True
        return False

    def move_suggestion_highlight(self, delta):
        if self.current_suggestions:
            self.suggestion_highlight = (
                self.suggestion_highlight + delta) \
                % len(self.current_suggestions)
        return self.suggestion_highlight

    def preview_suggestion(self, index):
        """Highlight row `index` AND live-replace the word in the
        text with that row (Ehasan v1.6.8: arrow up/down puts the
        word in the writing automatically, no separate select).
        Row 1 preview inserts the raw English; row 2 restores the
        exact typed Bangla.  Returns a decision dict, or None."""
        if not (0 <= index < len(self.current_suggestions)):
            return None
        self.suggestion_highlight = index
        if self._custom_entry(index) is not None:
            # Custom row: highlight only.  Live-replacing the
            # typed word with a whole saved message on every
            # arrow press would thrash the document (and a chat
            # box); Tab/click inserts it.  Any row-1 preview on
            # screen is restored to the typed word first.
            jobs = []
            diff = self.engine.restore_preview()
            if diff and diff != (0, ""):
                jobs.append(_diff_job(diff))
            return self._decision(True, jobs)
        word = self.current_suggestions[index]
        diff = self.engine.preview_word(
            word, literal=(index == 0),
            whole_sequence=self._sequence_popup)
        jobs = [_diff_job(diff)] if diff and diff != (0, "") else []
        return self._decision(True, jobs)

    def dismiss_suggestions(self):
        """Esc: close popup, restore the exact typed word if a
        preview is on screen.  Typing again reopens the popup."""
        jobs = []
        diff = self.engine.restore_preview()
        if diff and diff != (0, ""):
            jobs.append(_diff_job(diff))
        self._clear_suggestions()
        self._suggestions_dismissed = True
        return self._decision(True, jobs)

    def _custom_entry(self, index):
        """Saved entry behind popup row `index`, else None."""
        if self.custom_enabled and index >= 2:
            at = index - 2
            if 0 <= at < len(self.current_custom):
                return self.current_custom[at]
        return None

    def set_custom_enabled(self, enabled):
        """Settings toggle for আমার নিজের সাজেশন.  Switching
        either way closes the popup (restoring any preview) so
        the next keystroke rebuilds rows in the new mode;
        returns a decision to enqueue (may be empty)."""
        self.custom_enabled = bool(enabled)
        jobs = []
        diff = self.engine.restore_preview()
        if diff and diff != (0, ""):
            jobs.append(_diff_job(diff))
        self._clear_suggestions()
        return self._decision(True, jobs)

    def set_suggestions_enabled(self, enabled):
        """Settings toggle.  Turning off mid-preview restores the
        typed word; returns a decision to enqueue (may be empty)."""
        self.suggestions_enabled = enabled
        if enabled:
            return self._decision(True, [])
        jobs = []
        diff = self.engine.restore_preview()
        if diff and diff != (0, ""):
            jobs.append(_diff_job(diff))
        self._clear_suggestions()
        return self._decision(True, jobs)

    def accept_suggestion(self, index=None):
        """Accept row `index` (None = highlighted row; Tab or
        click): word + trailing space.
        Returns a decision dict, or None."""
        if index is None:
            index = self.suggestion_highlight
        if not (0 <= index < len(self.current_suggestions)):
            return None
        entry = self._custom_entry(index)
        if entry is not None:
            # Insert the full saved text exactly (multiline
            # preserved, no forced trailing space -- a saved
            # message is finished text, and an extra space in a
            # chat box is the user's to add).  One paste job
            # inserts it instantly with line breaks intact, so
            # a chat app never SENDS it line by line.
            jobs = []
            if self.engine.preview_active:
                diff = self.engine.restore_preview()
                if diff and diff != (0, ""):
                    jobs.append(_diff_job(diff))
            text = entry["text"]
            replace_chars = None
            if entry.get("_price_amount") is not None \
                    and self._custom_price is not None:
                text = _custom.apply_price_override(
                    text, entry["_price_amount"])
                replace_chars = entry.get("_replace_chars",
                                          self._custom_price[1])
            diff = self.engine.accept_text_exact(
                text, whole_sequence=self._sequence_popup,
                replace_chars=replace_chars)
            if diff is not None:
                # Usage ranking (v2.1.3): count the insertion so
                # this message ranks first next time.
                record = getattr(self.custom_store, "record_use", None)
                if record is not None:
                    try:
                        record(entry["name"])
                    except Exception:
                        pass
            self._clear_suggestions()
            if diff is None:
                return None
            jobs.append(_exact_text_job(diff))
            return {"suppress": True, "jobs": jobs, "mode": None,
                    "suggestions": [], "suggestion_highlight": 0,
                    "committed": None,
                    "voice_toggle": False, "voice_cancel": False}
        # Row 1 is the raw English keystrokes; selecting it
        # inserts that English text (Ehasan: "প্রথম ইংলিশ
        # সাজেশন সিলেক্ট করলে ইংলিশই দেখাবে").
        word = self.current_suggestions[index]
        diff = self.engine.accept_word(
            word, literal=(index == 0),
            whole_sequence=self._sequence_popup)
        self._clear_suggestions()
        if diff is None:
            return None
        return {"suppress": True, "jobs": [_diff_job(diff)], "mode": None,
                "suggestions": [], "suggestion_highlight": 0,
                "committed": word,
                "voice_toggle": False, "voice_cancel": False}

    def _decision(self, suppress, jobs, mode=None, committed=None,
                  voice_toggle=False, voice_cancel=False):
        return {"suppress": suppress, "jobs": jobs, "mode": mode,
                "suggestions": self.display_suggestions(),
                "suggestion_highlight": self.suggestion_highlight,
                "committed": committed,
                "voice_toggle": voice_toggle,
                "voice_cancel": voice_cancel}

    # -- main entry ---------------------------------------------------------
    def handle_key(self, vk, shift=False, caps=False, ctrl=False, alt=False):
        # Mode switches work in every mode (disabled optional modes: no-op).
        if vk == VK_F12 and not ctrl and not alt:
            return self._decision(True, [], mode=self.toggle())
        if ctrl and alt and vk in _MODE_KEYS:
            return self._decision(True, [],
                                  mode=self.set_mode(_MODE_KEYS[vk]))
        # Voice typing toggle works in every mode (voice is Bangla).
        if ctrl and alt and vk == ord("V"):
            return self._decision(True, [], voice_toggle=True)
        # Esc cancels dictation (before suggestion-dismiss handling).
        if self.voice_recording and vk == VK_ESCAPE and not ctrl and not alt:
            return self._decision(True, [], voice_cancel=True)

        if self.mode == "english":
            return _pass()

        # Suggestion keys, only while the popup shows.
        if self.current_suggestions and not ctrl:
            if vk in (VK_UP, VK_DOWN) and not alt and not shift:
                # Arrow moves highlight AND live-replaces the word
                # in the text (v1.6.8); Enter then sends as-is.
                index = self.move_suggestion_highlight(
                    -1 if vk == VK_UP else 1)
                return self.preview_suggestion(index)
            if vk == VK_TAB and not alt and not shift:
                accepted = self.accept_suggestion()
                if accepted is not None:
                    return accepted
            # No number-key selection (v1.7.0, Ehasan): digit keys
            # never pick a row -- plain/numpad digits fall through
            # and type normally below.  Alt+digit is swallowed as
            # a no-op so it cannot reset the composition either.
            if alt and (ord("0") <= vk <= ord("9")
                        or 0x60 <= vk <= 0x69):
                return self._decision(True, [])
            if vk == VK_ESCAPE and not alt:
                # Esc closes and restores the exact typed word.
                return self.dismiss_suggestions()

        # Any other Ctrl/Alt combo (copy, paste, menus...) passes through.
        if ctrl or alt:
            self.reset_buffer()
            return _pass()

        if vk in _RESET_KEYS:
            self.reset_buffer()
            return _pass()

        if vk == VK_BACK:
            jobs = []
            if self.engine.preview_active:
                # Backspace acts on the typed word: preview first
                # reverts, then the last typed token deletes.
                diff = self.engine.restore_preview()
                if diff and diff != (0, ""):
                    jobs.append(_diff_job(diff))
            diff = self.engine.backspace()
            if diff is None:
                self._clear_suggestions()
                return _pass()
            jobs.append(_diff_job(diff))
            self._update_suggestions()
            return self._decision(True, jobs)

        if vk in _BOUNDARY_VK:
            if not self.engine.active:
                return _pass()
            # Word being committed (for learning): whatever word
            # is in the text now -- the previewed row if arrows
            # replaced it, else the typed word.  Enter sends it
            # as-is (never accept-and-add-space, v1.6.6+).
            if self.engine.preview_active and self.current_suggestions:
                word = self.current_suggestions[
                    self.suggestion_highlight]
            elif self._sequence_popup and self.current_suggestions:
                # Whole typed sequence (learning filters symbols
                # out, so (ঢ#০) is never learned as a word).
                word = self.current_suggestions[1]
            else:
                _segment, word = self.engine.current_word()
            committed = word if vk in (VK_SPACE, VK_RETURN) and word else None
            self.engine.commit_preview()
            # Feeding the boundary commits the word in final form
            # (provisional ◌ is rewritten away) and keeps it in
            # history so Backspace deletes in visual order.
            diff = self.engine.feed(_BOUNDARY_VK[vk])
            self._clear_suggestions()
            return self._decision(True, [_diff_job(diff)],
                                  committed=committed)

        token = vk_to_token(vk, shift, caps)
        if token is None:
            return _pass()

        self._suggestions_dismissed = False   # typing reopens popup
        jobs = []
        if self.engine.preview_active:
            # Typing continues from the original typed word: the
            # arrow preview is discarded, typed word restored,
            # then the new letter applies to it (v1.6.8).
            diff = self.engine.restore_preview()
            if diff and diff != (0, ""):
                jobs.append(_diff_job(diff))
        diff = self.engine.feed(token)
        jobs.append(_diff_job(diff))
        self._update_suggestions()
        return self._decision(True, jobs)


def _diff_job(diff):
    """Diff -> job sequence.  Enter/tab in the insert text are sent
    as virtual keys (not raw \\n/\\t text); each counts as 1 char in
    the engine's emitted-text tracking."""
    backspaces, insert = diff
    jobs = []
    if backspaces:
        jobs.append(("backspace", backspaces))
    text = []
    for ch in insert:
        if ch in ("\n", "\t"):
            if text:
                jobs.append(("text", "".join(text)))
                text = []
            jobs.append(("key", VK_RETURN if ch == "\n" else VK_TAB))
        else:
            text.append(ch)
    if text:
        jobs.append(("text", "".join(text)))
    return ("sequence", jobs)


def _exact_text_job(diff):
    """Diff for a saved custom message -> one ("paste", ...) job:
    the worker deletes the typed word, then inserts the whole
    message in one shot (clipboard Ctrl+V, batched SendInput
    fallback -- fast_insert.py).  Char-by-char + Shift+Enter per
    line took seconds on long messages (v2.1.1 speed fix)."""
    backspaces, insert = diff
    return ("paste", (backspaces, insert))

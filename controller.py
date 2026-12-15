"""Key-decision logic: which keys to suppress, what to synthesize.

No platform imports -- the Windows hook (win_hook.py) translates real
key events into calls here and executes the returned jobs in order
through a worker queue, so synthesized text can never be overtaken
by a later physical key (e.g. Space committing a word).

A decision is a dict:
    suppress: bool            swallow the physical key?
    jobs:     list of tuples  ("text", str) | ("backspace", n) | ("key", vk)
    mode:     str or None     new mode if a mode switch happened
"""

from engine import CompositionEngine, MODES, BANGLA_MODES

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


def _pass():
    return {"suppress": False, "jobs": [], "mode": None}


class KeyboardController:
    def __init__(self, mode="bijoy_unicode"):
        self.engine = CompositionEngine(mode)
        self.mode = mode
        self.last_bangla = mode if mode in BANGLA_MODES else "bijoy_unicode"

    # -- mode switching ---------------------------------------------------
    def set_mode(self, mode):
        if mode not in MODES:
            return None
        self.mode = mode
        if mode in BANGLA_MODES:
            self.last_bangla = mode
        self.engine.set_mode(mode)
        return mode

    def toggle(self):
        return self.set_mode(
            self.last_bangla if self.mode == "english" else "english")

    def reset_buffer(self):
        self.engine.reset()

    # -- main entry ---------------------------------------------------------
    def handle_key(self, vk, shift=False, caps=False, ctrl=False, alt=False):
        # Mode switches work in every mode.
        if vk == VK_F12 and not ctrl and not alt:
            return {"suppress": True, "jobs": [], "mode": self.toggle()}
        if ctrl and alt and vk in _MODE_KEYS:
            return {"suppress": True, "jobs": [],
                    "mode": self.set_mode(_MODE_KEYS[vk])}

        if self.mode == "english":
            return _pass()

        # Any other Ctrl/Alt combo (copy, paste, menus...) passes through.
        if ctrl or alt:
            self.engine.reset()
            return _pass()

        if vk in _RESET_KEYS:
            self.engine.reset()
            return _pass()

        if vk == VK_BACK:
            diff = self.engine.backspace()
            if diff is None:
                return _pass()
            return {"suppress": True, "jobs": [_diff_job(diff)], "mode": None}

        if vk in _BOUNDARY_VK:
            if not self.engine.active:
                return _pass()
            # Feeding the boundary commits the word in final form
            # (provisional ◌ is rewritten away) and keeps it in
            # history so Backspace deletes in visual order.
            diff = self.engine.feed(_BOUNDARY_VK[vk])
            return {"suppress": True, "jobs": [_diff_job(diff)], "mode": None}

        token = vk_to_token(vk, shift, caps)
        if token is None:
            return _pass()

        diff = self.engine.feed(token)
        return {"suppress": True, "jobs": [_diff_job(diff)], "mode": None}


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

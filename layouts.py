"""Keyboard layout tables for Kolom Keyboard.

Pure data only -- no platform imports, so everything here is testable
on any OS.

Token convention: a token is the character the physical key produces
on a US keyboard, with Shift applied.  Example: the J key is "j",
Shift+J is "J", Shift+7 is "&", the backslash key is "\\" and
Shift+backslash is "|".
"""

# ---------------------------------------------------------------------------
# Bijoy layout (UniBijoy key positions), visual-order typing.
# token -> (kind, unicode_value)
#   kind: "cons"    consonant (incl. ড়/ঢ়/য়)
#         "prekar"  ি / ে / ৈ  (typed BEFORE the cluster)
#         "postkar" া / ী / ু / ূ / ৃ / ৗ (typed after the cluster)
#         "vowel"   independent vowel with its own key (অ, ও)
#         "sign"    ং ঃ ঁ ৎ
#         "hasant"  g -- linker / independent-vowel introducer
#         "reph"    Shift+A -- typed AFTER the cluster it sits on
#         "raphala" z  -> ্র
#         "yaphala" Shift+Z -> ্য
#         "dari"    Shift+G -> ।
# ---------------------------------------------------------------------------
BIJOY_KEYS = {
    # top row
    "q": ("cons", "ঙ"), "Q": ("sign", "ং"),
    "w": ("cons", "য"), "W": ("cons", "য়"),
    "e": ("cons", "ড"), "E": ("cons", "ঢ"),
    "r": ("cons", "প"), "R": ("cons", "ফ"),
    "t": ("cons", "ট"), "T": ("cons", "ঠ"),
    "y": ("cons", "চ"), "Y": ("cons", "ছ"),
    "u": ("cons", "জ"), "U": ("cons", "ঝ"),
    "i": ("cons", "হ"), "I": ("cons", "ঞ"),
    "o": ("cons", "গ"), "O": ("cons", "ঘ"),
    "p": ("cons", "ড়"), "P": ("cons", "ঢ়"),
    # home row
    "a": ("postkar", "ৃ"), "A": ("reph", "র্"),
    "s": ("postkar", "ু"), "S": ("postkar", "ূ"),
    "d": ("prekar", "ি"), "D": ("postkar", "ী"),
    "f": ("postkar", "া"), "F": ("vowel", "অ"),
    "g": ("hasant", "্"), "G": ("dari", "।"),
    "h": ("cons", "ব"), "H": ("cons", "ভ"),
    "j": ("cons", "ক"), "J": ("cons", "খ"),
    "k": ("cons", "ত"), "K": ("cons", "থ"),
    "l": ("cons", "দ"), "L": ("cons", "ধ"),
    # bottom row
    "z": ("raphala", "্র"), "Z": ("yaphala", "্য"),
    "x": ("vowel", "ও"), "X": ("postkar", "ৗ"),
    "c": ("prekar", "ে"), "C": ("prekar", "ৈ"),
    "v": ("cons", "র"), "V": ("cons", "ল"),
    "b": ("cons", "ন"), "B": ("cons", "ণ"),
    "n": ("cons", "স"), "N": ("cons", "ষ"),
    "m": ("cons", "ম"), "M": ("cons", "শ"),
    "\\": ("sign", "ৎ"), "|": ("sign", "ঃ"),
    "&": ("sign", "ঁ"),   # Shift+7
    "$": ("sign", "৳"),   # Shift+4
}

# Independent vowel formed by g + kar key (Bijoy rule).
# kar token -> independent vowel
BIJOY_G_VOWEL = {
    "f": "আ", "d": "ই", "D": "ঈ", "s": "উ", "S": "ঊ",
    "a": "ঋ", "c": "এ", "C": "ঐ", "X": "ঔ", "x": "ও", "F": "অ",
}

BENGALI_DIGITS = "০১২৩৪৫৬৭৮৯"


# ---------------------------------------------------------------------------
# Probhat layout (xkeyboard-config "bd probhat" -> in(ben_probhat),
# normal + Shift layers; AltGr layer skipped in v1).
# Logical-order typing: kar after consonant, hasant on the / key.
# token -> unicode string
# ---------------------------------------------------------------------------
PROBHAT_KEYS = {
    "`": "\u200d", "~": "~",
    "!": "!", "@": "@", "#": "#", "$": "৳", "%": "%", "^": "^",
    "&": "ঞ", "*": "ৎ", "(": "(", ")": ")",
    "-": "-", "_": "_", "=": "=", "+": "+",
    # Q row
    "q": "দ", "Q": "ধ", "w": "ূ", "W": "ঊ", "e": "ী", "E": "ঈ",
    "r": "র", "R": "ড়", "t": "ট", "T": "ঠ", "y": "এ", "Y": "ঐ",
    "u": "ু", "U": "উ", "i": "ি", "I": "ই", "o": "ও", "O": "ঔ",
    "p": "প", "P": "ফ", "[": "ে", "{": "ৈ", "]": "ো", "}": "ৌ",
    # A row
    "a": "া", "A": "অ", "s": "স", "S": "ষ", "d": "ড", "D": "ঢ",
    "f": "ত", "F": "থ", "g": "গ", "G": "ঘ", "h": "হ", "H": "ঃ",
    "j": "জ", "J": "ঝ", "k": "ক", "K": "খ", "l": "ল", "L": "ং",
    ";": ";", ":": ":", "'": "'", '"': '"',
    # Z row
    "z": "য়", "Z": "য", "x": "শ", "X": "ঢ়", "c": "চ", "C": "ছ",
    "v": "আ", "V": "ঋ", "b": "ব", "B": "ভ", "n": "ন", "N": "ণ",
    "m": "ম", "M": "ঙ", ",": ",", "<": "ৃ", ".": "।", ">": "ঁ",
    "/": "্", "?": "?", "\\": "\u200c", "|": "॥",
}

# Bijoy ANSI (SutonnyMJ) encoding tables are in converter.py.

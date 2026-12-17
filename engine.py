"""Word-buffer composition engine for Kolom Keyboard.

Pure Python, no platform imports: the Windows hook feeds keystroke
tokens in, the engine renders the current word for the active mode
and computes the edit (backspaces + insert text) needed to update
what is already on screen.

Modes: "english", "bijoy_unicode", "bijoy_ansi", "probhat", "phonetic"
"""

from layouts import BIJOY_KEYS, BIJOY_G_VOWEL, BENGALI_DIGITS, PROBHAT_KEYS
from suggestions import current_segment, normalize

MODES = ("english", "bijoy_unicode", "bijoy_ansi", "probhat", "phonetic")
BANGLA_MODES = MODES[1:]

MODE_LABELS_BN = {
    "english": "ইংরেজি",
    "bijoy_unicode": "বিজয় (ইউনিকোড)",
    "bijoy_ansi": "বিজয় (ANSI)",
    "probhat": "প্রভাত (ইউনিকোড)",
    "phonetic": "ফোনেটিক (ইউনিকোড)",
}
MODE_LETTERS = {
    "english": "E", "bijoy_unicode": "U", "bijoy_ansi": "B",
    "probhat": "P", "phonetic": "F",
}


# ---------------------------------------------------------------------------
# Bijoy (Unicode) renderer -- visual-order keystrokes -> logical Unicode
# ---------------------------------------------------------------------------
class _Seg:
    __slots__ = ("text", "kind")

    def __init__(self, text, kind):
        self.text = text
        self.kind = kind  # cluster | vowel | sign | other


DOTTED_CIRCLE = "◌"  # U+25CC provisional base for pending kar/hasant


def render_bijoy_unicode(tokens, provisional=True):
    """Render Bijoy keystroke tokens to a Unicode string.

    Bijoy-style display: a pre-kar (ি/ে/ৈ) typed before its consonant
    is shown provisionally on a dotted circle ("◌ি") at the cursor --
    it never jumps in front of / attaches to the previous letter the
    way a bare combining kar does in plain Unicode.  The placeholder
    is replaced as soon as the cluster arrives, and with
    provisional=False (commit / ANSI rendering) it never appears.
    A pending g with nothing to join shows "◌্" the same way.
    """
    segs = []               # list[_Seg]
    pending_prekar = None   # kar char waiting for its cluster to finish
    pending_seg = None      # _Seg the prekar belongs to (None = no cluster yet)
    pending_g = False       # g pressed; meaning decided by next token

    def finalize_prekar():
        nonlocal pending_prekar, pending_seg
        if pending_prekar is not None:
            if pending_seg is not None:
                pending_seg.text += pending_prekar
            else:
                # No cluster ever arrived (punctuation, digit, ...):
                # keep the kar as its own segment -- never drop it.
                segs.append(_Seg(pending_prekar, "sign"))
        pending_prekar = None
        pending_seg = None

    def last_cluster():
        if segs and segs[-1].kind == "cluster":
            return segs[-1]
        return None

    def flush_pending_g():
        """A g followed by punctuation/digit stays a visible hasant."""
        nonlocal pending_g
        if not pending_g:
            return
        pending_g = False
        seg = last_cluster()
        if seg is not None and not _ends_with_kar(seg.text):
            seg.text += "্"
        else:
            segs.append(_Seg("্", "other"))

    for tok in tokens:
        if tok.isdigit():
            finalize_prekar()
            flush_pending_g()
            segs.append(_Seg(BENGALI_DIGITS[int(tok)], "other"))
            continue
        entry = BIJOY_KEYS.get(tok)
        if entry is None:
            # punctuation etc. passes through as-is
            finalize_prekar()
            flush_pending_g()
            segs.append(_Seg(tok, "other"))
            continue
        kind, val = entry

        if pending_g:
            pending_g = False
            if tok in BIJOY_G_VOWEL:
                # g + kar = independent vowel (আ, ই, উ, এ ...)
                finalize_prekar()
                segs.append(_Seg(BIJOY_G_VOWEL[tok], "vowel"))
                continue
            if kind == "cons":
                # g + consonant = hasant join into the previous cluster
                seg = last_cluster()
                if seg is not None and not _ends_with_kar(seg.text):
                    seg.text += "্" + val
                    if pending_prekar is not None and pending_seg is None:
                        pending_seg = seg
                    continue
                # no cluster to join: fall through as plain consonant
            elif kind in ("raphala", "yaphala"):
                seg = last_cluster()
                if seg is not None:
                    seg.text += val
                    continue
            # other kinds: g is dropped, handle token normally below

        if kind == "hasant":
            pending_g = True
        elif kind == "prekar":
            finalize_prekar()
            pending_prekar = val
            pending_seg = None
        elif kind == "cons":
            seg = last_cluster()
            if pending_prekar is not None and pending_seg is None:
                seg = _Seg(val, "cluster")
                segs.append(seg)
                pending_seg = seg
            else:
                finalize_prekar()
                segs.append(_Seg(val, "cluster"))
        elif kind in ("raphala", "yaphala"):
            seg = last_cluster()
            if seg is not None:
                seg.text += val
                if pending_prekar is not None and pending_seg is None:
                    pending_seg = seg
            else:
                finalize_prekar()
                segs.append(_Seg(val, "other"))
        elif kind == "postkar":
            # ো / ৌ merge: ে (pending) + cluster + া / ৗ
            if pending_prekar == "ে" and pending_seg is not None and tok in ("f", "X"):
                pending_seg.text += "ো" if tok == "f" else "ৌ"
                pending_prekar = None
                pending_seg = None
                continue
            finalize_prekar()
            seg = last_cluster()
            if seg is not None and not _ends_with_kar(seg.text):
                seg.text += val
            elif segs and segs[-1].kind == "vowel" and tok == "f" and segs[-1].text == "অ":
                segs[-1].text = "আ"
            else:
                segs.append(_Seg(val, "other"))
        elif kind == "reph":
            finalize_prekar()
            seg = last_cluster()
            if seg is not None:
                seg.text = "র্" + seg.text
            else:
                segs.append(_Seg("র্", "other"))
        elif kind == "vowel":
            finalize_prekar()
            segs.append(_Seg(val, "vowel"))
        else:  # sign, dari
            finalize_prekar()
            if segs:
                segs[-1].text += val
            else:
                segs.append(_Seg(val, "sign"))

    out = "".join(s.text for s in segs)
    if pending_prekar is not None:
        if pending_seg is not None:
            # cluster already on screen: কি / কে (kar sits in place)
            out += pending_prekar
        elif provisional:
            # no cluster yet: ◌ি / ◌ে / ◌ৈ at the cursor, Bijoy-style
            out += DOTTED_CIRCLE + pending_prekar
        else:
            out += pending_prekar
    if pending_g:
        seg = last_cluster()
        if seg is not None and not _ends_with_kar(seg.text):
            out += "্"                      # ক্ -- joins what follows
        elif provisional:
            out += DOTTED_CIRCLE + "্"      # ◌্ -- nothing to join yet
        else:
            out += "্"
    return out


_KARS = set("ািীুূৃেৈোৌৗ")


def _ends_with_kar(text):
    return bool(text) and text[-1] in _KARS


# ---------------------------------------------------------------------------
# Probhat renderer -- logical order, direct key map
# ---------------------------------------------------------------------------
def render_probhat(tokens):
    out = []
    for tok in tokens:
        if tok.isdigit():
            out.append(BENGALI_DIGITS[int(tok)])
        elif tok in PROBHAT_KEYS:
            out.append(PROBHAT_KEYS[tok])
        else:
            out.append(tok)
    return "".join(out)


# ---------------------------------------------------------------------------
# Phonetic renderer -- Avro-style rules (own implementation)
# ---------------------------------------------------------------------------
# Vowel patterns: pattern -> (independent, kar or None for inherent 'o')
_PH_VOWELS = [
    ("rri", "ঋ", "ৃ"),
    ("OI", "ঐ", "ৈ"),
    ("OU", "ঔ", "ৌ"),
    ("ee", "ঈ", "ী"),
    ("oo", "উ", "ু"),
    ("I", "ঈ", "ী"),
    ("U", "ঊ", "ূ"),
    ("O", "ও", "ো"),
    ("a", "আ", "া"),
    ("i", "ই", "ি"),
    ("u", "উ", "ু"),
    ("e", "এ", "ে"),
    ("o", "অ", None),   # inherent vowel after consonant
]

# Consonant patterns (longest first when scanning).
# Case is significant only for d/D n/N r/R s/S t/T y/Y z/Z o/O i/I u/U;
# other letters are folded to lowercase before matching (Avro rule).
_PH_CONS = [
    ("kkh", "ক্ষ"), ("kx", "ক্স"), ("kSh", "ক্ষ"),
    ("kh", "খ"), ("gh", "ঘ"), ("ch", "ছ"), ("jh", "ঝ"),
    ("Th", "ঠ"), ("Dh", "ঢ"), ("th", "থ"), ("dh", "ধ"),
    ("ph", "ফ"), ("bh", "ভ"), ("sh", "শ"), ("Sh", "ষ"),
    ("Ng", "ঙ"), ("NG", "ঞ"), ("Rh", "ঢ়"),
    ("k", "ক"), ("q", "ক"), ("g", "গ"), ("c", "চ"), ("j", "জ"),
    ("T", "ট"), ("D", "ড"), ("N", "ণ"), ("t", "ত"), ("d", "দ"),
    ("n", "ন"), ("p", "প"), ("f", "ফ"), ("b", "ব"), ("v", "ভ"),
    ("m", "ম"), ("z", "য"), ("r", "র"), ("l", "ল"),
    ("S", "শ"), ("s", "স"), ("h", "হ"), ("R", "ড়"),
]
_PH_CONS_MAP = dict(_PH_CONS)

# Conjunct pairs that join automatically (first, second) -> joined text
# is simply first + hasant + second; pairs NOT listed stay separate
# (Avro behaviour: kd=কদ, km=কম, korbo=করব).
_PH_JOIN_PAIRS = {
    ("ক", "ত"), ("ক", "ক"), ("ক", "ষ"), ("ক", "স"),
    ("ঙ", "ক"), ("ঙ", "খ"), ("ঙ", "গ"), ("ঙ", "ঘ"),
    ("চ", "চ"), ("চ", "ছ"),
    ("জ", "জ"), ("জ", "ঝ"),
    ("ঞ", "চ"), ("ঞ", "ছ"), ("ঞ", "জ"), ("ঞ", "ঝ"),
    ("ট", "ট"), ("ড", "ড"),
    ("ণ", "ট"), ("ণ", "ঠ"), ("ণ", "ড"), ("ণ", "ঢ"),
    ("ত", "ত"), ("ত", "ম"),
    ("দ", "দ"), ("দ", "ধ"), ("দ", "ম"), ("দ", "ব"), ("দ", "ভ"),
    ("ধ", "ব"),
    ("ন", "ত"), ("ন", "থ"), ("ন", "দ"), ("ন", "ধ"), ("ন", "ন"), ("ন", "ম"),
    ("প", "ত"), ("প", "প"),
    ("ব", "জ"), ("ব", "দ"), ("ব", "ধ"),
    ("ম", "প"), ("ম", "ফ"), ("ম", "ব"), ("ম", "ভ"), ("ম", "ম"),
    ("ল", "ক"), ("ল", "গ"), ("ল", "ট"), ("ল", "ড"), ("ল", "প"),
    ("ল", "ফ"), ("ল", "ব"), ("ল", "ম"), ("ল", "ল"),
    ("শ", "চ"), ("শ", "ছ"), ("শ", "ব"), ("শ", "ম"),
    ("ষ", "ট"), ("ষ", "ঠ"), ("ষ", "ণ"), ("ষ", "প"), ("ষ", "ফ"), ("ষ", "ম"),
    ("স", "ক"), ("স", "ট"), ("স", "ত"), ("স", "থ"), ("স", "ন"),
    ("স", "প"), ("স", "ফ"), ("স", "ম"),
    ("হ", "ন"), ("হ", "ম"), ("হ", "ল"), ("হ", "ব"),
    ("গ", "ম"), ("গ", "ণ"),
    ("ক", "ল"), ("গ", "ল"), ("প", "ল"), ("ব", "ল"), ("ম", "ল"), ("হ", "ল"),
    # remaining pairs from the Avro conjunct table
    ("ক", "ট"), ("ক্ষ", "ম"), ("ক্ষ", "ণ"),
    ("গ", "ধ"), ("গ", "ন"), ("ঘ", "ন"), ("ঙ", "ম"),
    ("চ", "ঞ"), ("জ", "ঞ"), ("ট", "ম"),
    ("ণ", "ঢ"), ("ণ", "ণ"), ("ণ", "ম"),
    ("ত", "ন"), ("দ", "গ"), ("দ", "ঘ"), ("ধ", "ন"),
    ("ন", "ট"), ("ন", "ঠ"), ("ন", "ড"), ("ন", "স"),
    ("প", "ট"), ("প", "ন"), ("প", "স"), ("ব", "ব"), ("ভ", "ল"),
    ("ম", "থ"), ("ম", "ন"), ("ল", "ধ"), ("ল", "ভ"),
    ("শ", "ত"), ("ষ", "ক"), ("স", "খ"),
}
# n assimilates before velar/palatal stops: nk=ঙ্ক nc=ঞ্চ nj=ঞ্জ ...
_PH_N_ASSIM = {"ক": "ঙ", "খ": "ঙ", "গ": "ঙ", "ঘ": "ঙ",
               "চ": "ঞ", "ছ": "ঞ", "জ": "ঞ", "ঝ": "ঞ"}

_CASE_KEEP = set("oiudgjnrstyzOIUDNRSTYZ")


def _ph_fold(s):
    return "".join(ch if ch in _CASE_KEEP else ch.lower() for ch in s)


def render_phonetic(tokens):
    s = _ph_fold("".join(tokens))
    out = []            # output characters (strings)
    i = 0
    n = len(s)
    # state: "start" | "cons" (open consonant, inherent vowel pending)
    #        "vowel" (vowel/kar just emitted) | "closed"
    state = "start"
    last_cons = None    # last consonant letter emitted (for join pairs)
    reph_pending = False

    def emit_cons(cons, joinable=True):
        """Emit a consonant, joining to previous open consonant if allowed."""
        nonlocal state, last_cons, reph_pending
        if reph_pending:
            out.append(cons)
            reph_pending = False
        elif state == "cons" and joinable:
            prev = last_cons
            if prev == "ন" and cons in _PH_N_ASSIM:
                # replace the ন we emitted with ঙ/ঞ and join
                out[-1] = _PH_N_ASSIM[cons]
                out.append("্" + cons)
            elif (prev, cons) in _PH_JOIN_PAIRS:
                out.append("্" + cons)
            else:
                out.append(cons)
        else:
            out.append(cons)
        last_cons = cons
        state = "cons"

    while i < n:
        rest = s[i:]

        # --- specials ---------------------------------------------------
        if rest.startswith(",,"):
            out.append("্‌")  # visible hasant
            state = "closed"
            i += 2
            continue
        if rest[0] == "`":
            # break joining; next vowel takes independent form
            if state == "cons":
                state = "closed"
            i += 1
            continue
        if rest.startswith("t``"):
            out.append("ৎ")
            state = "closed"
            i += 3
            continue
        if rest[0].isdigit():
            out.append(BENGALI_DIGITS[int(rest[0])])
            state = "closed"
            i += 1
            continue
        if rest[0] in ":^.$":
            nxt = rest[1] if len(rest) > 1 else ""
            if nxt == "`":
                out.append(rest[0])
                i += 2
            else:
                out.append({":": "ঃ", "^": "ঁ", ".": "।", "$": "৳"}[rest[0]])
                i += 1
            state = "closed"
            continue

        # --- ng = ং (but ng+vowel/h = ঙ্গ/ঙ্ঘ) -------------------------
        if rest.startswith("ng"):
            after = rest[2:3]
            if after and (after in "aeiouO" or rest[2:].startswith(("OI", "OU", "ee", "oo"))):
                emit_cons("ঙ")
                emit_cons("গ")
                i += 2
                continue
            if rest.startswith("ngh"):
                emit_cons("ঙ")
                emit_cons("ঘ")
                i += 3
                continue
            if state in ("cons", "vowel"):
                out.append("ং")
            else:
                out.append("ং")
            state = "vowel"
            last_cons = None
            i += 2
            continue

        # --- rr = reph before a consonant -------------------------------
        if rest.startswith("rr"):
            after = rest[2:]
            if after and _starts_consonant(after) and state != "cons":
                out.append("র্")
                reph_pending = True
                state = "closed"
                i += 2
                continue
            if state == "cons":
                # rr after consonant = র-ফলা + র
                out.append("্রর")
                last_cons = "র"
                state = "cons"
                i += 2
                continue
            out.append("রর")
            last_cons = "র"
            state = "cons"
            i += 2
            continue

        # --- gy (word-initial) / gg = জ্ঞ ----------------------------------
        if rest.startswith("gy") and state == "start":
            out.append("জ্ঞ")
            last_cons = "ঞ"
            state = "cons"
            i += 2
            continue
        # --- gg = জ্ঞ -----------------------------------------------------
        if rest.startswith("gg") and state != "cons":
            out.append("জ্ঞ")
            last_cons = "ঞ"
            state = "cons"
            i += 2
            continue

        # --- y / Y / w phala handling ------------------------------------
        if rest[0] in "yY":
            if state == "cons":
                out.append("্য")
                last_cons = "য"
                state = "cons"
            elif state == "vowel":
                out.append("য়")
                last_cons = "য়"
                state = "cons"   # য় takes kar / inherent vowel like a consonant
            elif rest[0] == "Y":
                out.append("য়")
                last_cons = "য়"
                state = "cons"
            else:
                out.append("ইয়")
                last_cons = "য়"
                state = "cons"
            i += 1
            continue
        if rest[0] == "Z":
            out.append("্য" if state == "cons" else "অ্য" if state == "start" else "্য")
            last_cons = "য"
            state = "cons"
            i += 1
            continue
        if rest[0] == "w":
            if state == "cons":
                out.append("্ব")
                last_cons = "ব"
                state = "cons"
            elif state == "start" and len(rest) > 1 and _starts_vowel(rest[1:]):
                out.append("ওয়")
                state = "vowel"
            else:
                out.append("ও")
                state = "vowel"
            i += 1
            continue
        if rest[0] == "x":
            if state == "start":
                out.append("এক্স")
                last_cons = "স"
            else:
                emit_cons("ক্স")
                last_cons = "স"
            state = "cons"
            i += 1
            continue

        # --- vowels -------------------------------------------------------
        matched = False
        for pat, indep, kar in _PH_VOWELS:
            if rest.startswith(pat):
                if state == "cons":
                    if kar is not None:
                        out.append(kar)
                    # 'o' after consonant = inherent vowel, emit nothing
                    state = "vowel"
                elif state == "vowel":
                    if pat == "a":
                        out.append("য়া")
                    elif pat == "o":
                        out.append("ও")
                    else:
                        out.append(indep)
                    state = "vowel"
                else:  # start / closed
                    out.append(indep)
                    state = "vowel"
                last_cons = None
                i += len(pat)
                matched = True
                break
        if matched:
            continue

        # --- consonants ---------------------------------------------------
        for pat, cons in _PH_CONS:
            if rest.startswith(pat):
                if pat == "r" and state == "cons" and last_cons not in ("র", "য"):
                    out.append("্র")   # র-ফলা
                    last_cons = "র"
                    state = "cons"
                else:
                    emit_cons(cons)
                i += len(pat)
                matched = True
                break
        if matched:
            continue

        # --- anything else passes through --------------------------------
        out.append(rest[0])
        state = "closed"
        last_cons = None
        i += 1

    return "".join(out)


def _starts_vowel(s):
    return any(s.startswith(p) for p, _, _ in _PH_VOWELS)


def _starts_consonant(s):
    if s[:1] in "yYwZx":
        return True
    return any(s.startswith(p) for p, _ in _PH_CONS)


# ---------------------------------------------------------------------------
# Dispatch + composition buffer
# ---------------------------------------------------------------------------
def render(tokens, mode, provisional=True):
    if mode == "bijoy_unicode":
        return render_bijoy_unicode(tokens, provisional=provisional)
    if mode == "bijoy_ansi":
        from converter import unicode_to_bijoy
        # ANSI output must never contain the ◌ placeholder:
        # render the final (non-provisional) form, e.g. pending ি -> w.
        return unicode_to_bijoy(
            render_bijoy_unicode(tokens, provisional=False))
    if mode == "probhat":
        return render_probhat(tokens)
    if mode == "phonetic":
        return render_phonetic(tokens)
    return "".join(tokens)



# ---------------------------------------------------------------------------
# Reverse tokenizers: accepted suggestion word -> session tokens, so
# Backspace after accepting still deletes in typed/visual order.
# ---------------------------------------------------------------------------
_BIJOY_CONS_TOKEN = {}
_BIJOY_POSTKAR_TOKEN = {}
_BIJOY_PREKAR_TOKEN = {}
_BIJOY_SIGN_TOKEN = {}
for _tok, (_kind, _val) in BIJOY_KEYS.items():
    if _kind == "cons":
        _BIJOY_CONS_TOKEN.setdefault(_val, _tok)
    elif _kind == "postkar":
        _BIJOY_POSTKAR_TOKEN.setdefault(_val, _tok)
    elif _kind == "prekar":
        _BIJOY_PREKAR_TOKEN.setdefault(_val, _tok)
    elif _kind == "sign":
        _BIJOY_SIGN_TOKEN.setdefault(_val, _tok)
_BIJOY_VOWEL_TOKENS = {
    "অ": ["F"], "আ": ["g", "f"], "ই": ["g", "d"], "ঈ": ["g", "D"],
    "উ": ["g", "s"], "ঊ": ["g", "S"], "ঋ": ["g", "a"], "এ": ["g", "c"],
    "ঐ": ["g", "C"], "ও": ["x"], "ঔ": ["g", "X"],
}
_HASANT = "্"
_REPH = "র্"


def bijoy_tokens_for(word):
    """Unicode word -> Bijoy visual-order keystroke tokens, or None
    if some character has no Bijoy key (caller falls back)."""
    word = normalize(word)
    tokens = []
    i, n = 0, len(word)
    while i < n:
        ch = word[i]
        if ch in _BIJOY_VOWEL_TOKENS:
            tokens.extend(_BIJOY_VOWEL_TOKENS[ch])
            i += 1
            continue
        if ch in _BIJOY_SIGN_TOKEN:
            tokens.append(_BIJOY_SIGN_TOKEN[ch])
            i += 1
            continue
        if ch not in _BIJOY_CONS_TOKEN:
            return None
        # One syllable: [reph] consonant (hasant consonant)* [kar]
        reph = False
        if word.startswith(_REPH, i) and i + 2 < n \
                and word[i + 2] in _BIJOY_CONS_TOKEN:
            reph = True
            i += 2
            ch = word[i]
        cluster = [ch]
        i += 1
        while i + 1 < n and word[i] == _HASANT \
                and word[i + 1] in _BIJOY_CONS_TOKEN:
            cluster.append(word[i + 1])
            i += 2
        kar = word[i] if i < n and (word[i] in _BIJOY_PREKAR_TOKEN
                                    or word[i] in _BIJOY_POSTKAR_TOKEN
                                    or word[i] in ("ো", "ৌ")) else None
        if kar:
            i += 1
        if kar in ("ো", "ৌ"):
            # ো = ে + cluster + া ; ৌ = ে + cluster + ৗ
            tokens.append("c")
            tokens.extend(_cluster_tokens(cluster))
            tokens.append("f" if kar == "ো" else "X")
        elif kar in _BIJOY_PREKAR_TOKEN:
            tokens.append(_BIJOY_PREKAR_TOKEN[kar])
            tokens.extend(_cluster_tokens(cluster))
        else:
            tokens.extend(_cluster_tokens(cluster))
            if kar:
                tokens.append(_BIJOY_POSTKAR_TOKEN[kar])
        if reph:
            tokens.append("A")  # reph typed after its cluster, Bijoy-style
    return tokens


def _cluster_tokens(cluster):
    """Consonants joined by g; র/য after hasant use র-ফলা/য-ফলা keys."""
    tokens = [_BIJOY_CONS_TOKEN[cluster[0]]]
    for cons in cluster[1:]:
        if cons == "র":
            tokens.append("z")
        elif cons == "য":
            tokens.append("Z")
        else:
            tokens.append("g")
            tokens.append(_BIJOY_CONS_TOKEN[cons])
    return tokens


def tokens_for_word(word, mode):
    """Session tokens rendering exactly `word` in `mode` (verified by
    the caller); identity codepoint tokens are the safe fallback for
    Probhat/Phonetic, whose renderers pass Bengali text through."""
    if mode in ("bijoy_unicode", "bijoy_ansi"):
        tokens = bijoy_tokens_for(word)
        if tokens is not None:
            return tokens
    return list(word)

BOUNDARY_TOKENS = (" ", "\n", "\t")


def render_session(tokens, mode):
    """Render a whole session token stream (may contain boundaries).

    The stream is rendered in word chunks split on space/newline/tab
    so kar/phonetic context never leaks across words.  Only the last
    (still being typed) chunk gets provisional ◌ display; chunks
    already committed by a boundary render in final form, so the
    placeholder can never remain in committed text.
    """
    chunks = []          # list of token lists
    boundaries = []      # boundary char after each chunk except the last
    current = []
    for tok in tokens:
        if tok in BOUNDARY_TOKENS:
            chunks.append(current)
            boundaries.append(tok)
            current = []
        else:
            current.append(tok)
    chunks.append(current)
    out = []
    for i, chunk in enumerate(chunks):
        # Literal tokens (English row-1 accept/preview, "\x01rfv")
        # emit their text as-is wherever they sit in the chunk
        # (e.g. after leading punctuation "(rfv").
        group = []
        for tok in chunk:
            if tok.startswith("\x01"):
                if group:
                    out.append(render(
                        group, mode,
                        provisional=(i == len(chunks) - 1)))
                    group = []
                out.append(tok[1:])
            else:
                group.append(tok)
        if group:
            out.append(render(group, mode,
                              provisional=(i == len(chunks) - 1)))
        if i < len(boundaries):
            out.append(boundaries[i])
    return "".join(out)


def compute_diff(old, new):
    """Return (backspace_count, insert_text) turning old into new."""
    prefix = 0
    limit = min(len(old), len(new))
    while prefix < limit and old[prefix] == new[prefix]:
        prefix += 1
    return len(old) - prefix, new[prefix:]


MAX_HISTORY_TOKENS = 300


class CompositionEngine:
    """Session token history + emitted text.

    Tokens are kept across spaces/punctuation/enter/tab within the
    same focus, and Backspace pops the last TOKEN and re-renders --
    so deletion always follows typed/visual order (Bijoy-style:
    কি -> ◌ি -> empty, কো -> কে -> ◌ে -> empty), never the app's
    native codepoint deletion (কি -> ক), and never leaves a
    half-conjunct behind.  The caller resets the history on mouse
    click, navigation keys, Ctrl/Alt combos and mode switches.

    History is capped: once it exceeds MAX_HISTORY_TOKENS at a word
    boundary, tracking is cleared (the document text stays; only
    Backspace interception stops and the key passes through natively).
    """

    def __init__(self, mode="bijoy_unicode"):
        self.mode = mode
        self.tokens = []
        self.emitted = ""
        # (tokens, emitted) of the typed word while a suggestion
        # preview (arrow-key live replace) is on screen, else None.
        self._preview_saved = None

    def set_mode(self, mode):
        self.mode = mode
        self.reset()

    def reset(self):
        self.tokens = []
        self.emitted = ""
        self._preview_saved = None

    @property
    def preview_active(self):
        return self._preview_saved is not None

    @property
    def active(self):
        return bool(self.tokens)

    def feed(self, token):
        """Add a token (may be a boundary); return (backspaces, insert)."""
        self.tokens.append(token)
        new = render_session(self.tokens, self.mode)
        diff = compute_diff(self.emitted, new)
        self.emitted = new
        if (len(self.tokens) > MAX_HISTORY_TOKENS
                and token in BOUNDARY_TOKENS):
            # Cap reached at a word boundary: stop tracking here.
            # The diff above already put the final text on screen.
            self.reset()
        return diff

    def backspace(self):
        """Pop last token; return (backspaces, insert_text) or None
        if history is empty (caller should let the key through)."""
        if not self.tokens:
            return None
        self.tokens.pop()
        new = render_session(self.tokens, self.mode) if self.tokens else ""
        diff = compute_diff(self.emitted, new)
        self.emitted = new
        return diff

    def current_word(self):
        """(rendered_segment, unicode_prefix) of the word being typed."""
        return current_segment(self.emitted, self.mode)

    def _chunk_token_start(self, tokens=None):
        """Token index where the current chunk (after the last
        space/enter/tab boundary) starts."""
        tokens = self.tokens if tokens is None else tokens
        cut = len(tokens)
        while cut > 0 and tokens[cut - 1] not in BOUNDARY_TOKENS:
            cut -= 1
        return cut

    def current_sequence(self):
        """(rendered, unicode_text, raw_keys) of the whole typed
        sequence since the last boundary, symbols included.

        current_word() stops at punctuation, so typing (ঢ#০) left
        an empty segment and no suggestion popup at all (Ehasan,
        v1.8.0).  The sequence keeps every printable token --
        letters, digits and symbols mixed -- so the popup can
        always show row 1 raw English keys / row 2 exact typed
        text.  ANSI rendered glyphs are decoded back to Unicode
        for row 2.  Empty after a boundary / with no history."""
        if not self.tokens or self.tokens[-1] in BOUNDARY_TOKENS:
            return "", "", ""
        chunk = self.tokens[self._chunk_token_start():]
        if not chunk:
            return "", "", ""
        # Rendered sequence = emitted tail after the last boundary.
        cut = max(self.emitted.rfind(ch) for ch in BOUNDARY_TOKENS)
        rendered = self.emitted[cut + 1:]
        if not rendered:
            return "", "", ""
        if self.mode == "bijoy_ansi":
            from converter import bijoy_to_unicode
            unicode_text = bijoy_to_unicode(rendered)
        else:
            unicode_text = rendered
        raw = "".join(tok[1:] if tok.startswith("\x01") else tok
                      for tok in chunk)
        return rendered, normalize(unicode_text), raw

    def current_word_raw_keys(self):
        """Raw keystrokes typed for the current word segment.

        Kontho shows these as suggestion row 1 even in Unicode mode
        (typing r f v for পার shows "rfv").  The segment is the same
        span current_word()/accept_word() use: tokens after the last
        boundary, shrunk past leading punctuation until their
        rendering is exactly the segment being replaced.  Backspace
        pops tokens, so the raw string follows automatically; shift/
        caps are already in the tokens as typed.
        """
        segment, prefix = self.current_word()
        if not segment:
            return ""
        start = self._segment_token_start(segment)
        if start is not None:
            return "".join(
                tok[1:] if tok.startswith("\x01") else tok
                for tok in self.tokens[start:])
        # History no longer lines up with the screen (e.g. dropped
        # after accept): re-derive keystrokes for Bijoy modes, else
        # fall back to the Bangla prefix.
        return "".join(tokens_for_word(prefix, self.mode))

    def _segment_token_start(self, segment):
        """Token index where the current word segment starts.

        Tokens before it (previous words, boundaries, leading
        punctuation of this chunk) stay untouched when the segment
        is replaced.  None if history no longer lines up."""
        cut = len(self.tokens)
        while cut > 0 and self.tokens[cut - 1] not in BOUNDARY_TOKENS:
            cut -= 1
        start = cut
        while start < len(self.tokens):
            if render_session(self.tokens[start:], self.mode) == segment:
                return start
            start += 1
        return None

    def _rendered_word(self, word, literal=False):
        if literal:
            return word
        if self.mode == "bijoy_ansi":
            from converter import unicode_to_bijoy
            return unicode_to_bijoy(word)
        return word

    def preview_word(self, word, literal=False, whole_sequence=False):
        """Live-replace the current word with a suggestion row
        (arrow-key navigation, v1.6.8): the highlighted row's text
        goes into the document immediately, no confirm needed.
        The typed word's tokens/emitted are saved on first preview
        so restore_preview() (Esc, or typing another letter) brings
        back exactly what was typed.  With whole_sequence (symbol
        sequences like (ঢ#০), v1.8.1) the entire chunk since the
        last boundary is replaced, not just the word segment.
        Returns the diff, or None."""
        if whole_sequence:
            segment = self.current_sequence()[0]
            if not segment and self._preview_saved is not None:
                # A previous preview row is on screen; its text is
                # the emitted tail after the last boundary.
                cut = max(self.emitted.rfind(ch)
                          for ch in BOUNDARY_TOKENS)
                segment = self.emitted[cut + 1:]
        else:
            segment, _prefix = self.current_word()
        if not segment:
            return None
        if self._preview_saved is None:
            self._preview_saved = (list(self.tokens), self.emitted)
        rendered = self._rendered_word(word, literal)
        old = self.emitted
        new = old[:len(old) - len(segment)] + rendered
        if whole_sequence:
            # Chunk start in the SAVED tokens: tokens before the
            # chunk never change during preview, so the same index
            # stays valid for every arrow press.
            start = self._chunk_token_start(self._preview_saved[0])
        else:
            start = self._segment_token_start(segment)
            if start is None:
                start = len(self.tokens)
        word_tokens = ["\x01" + word] if literal \
            else tokens_for_word(word, self.mode)
        self.tokens = self.tokens[:start] + word_tokens
        self.emitted = new
        return compute_diff(old, new)

    def restore_preview(self):
        """Undo a live preview: typed word back on screen exactly
        as typed.  Returns the diff, or None if not previewing."""
        if self._preview_saved is None:
            return None
        tokens, emitted = self._preview_saved
        self._preview_saved = None
        diff = compute_diff(self.emitted, emitted)
        self.tokens = tokens
        self.emitted = emitted
        return diff

    def commit_preview(self):
        """Keep the previewed word as final (Enter/Space send):
        forget the typed original, keep preview tokens so
        Backspace still deletes in typed/visual order."""
        self._preview_saved = None

    def accept_word(self, unicode_word, literal=False,
                    whole_sequence=False):
        """Replace the current word with an accepted suggestion plus a
        trailing space; return (backspaces, insert) or None.

        Session tokens are rebuilt (previous words kept, accepted word
        re-tokenized in typed/visual order) so Backspace afterwards
        deletes space -> word in the same order as typed text.  If the
        rebuilt tokens would not render exactly what is on screen,
        history is dropped instead of risking corruption.
        whole_sequence replaces the entire symbol chunk (v1.8.1)."""
        if whole_sequence:
            cut = max(self.emitted.rfind(ch) for ch in BOUNDARY_TOKENS)
            segment = self.emitted[cut + 1:]
        else:
            segment, _prefix = self.current_word()
        if not segment:
            return None
        # Literal (row-1 English) stays English even in ANSI mode.
        rendered = self._rendered_word(unicode_word, literal)
        old = self.emitted
        new = old[:len(old) - len(segment)] + rendered + " "
        if whole_sequence:
            saved = self._preview_saved[0] \
                if self._preview_saved is not None else self.tokens
            start = self._chunk_token_start(saved)
        else:
            start = self._segment_token_start(segment)
            if start is None:
                start = len(self.tokens)
        if literal:
            word_tokens = ["\x01" + unicode_word]
        else:
            word_tokens = tokens_for_word(unicode_word, self.mode)
        new_tokens = self.tokens[:start] + word_tokens + [" "]
        diff = compute_diff(old, new)
        self._preview_saved = None   # accept settles any preview
        if render_session(new_tokens, self.mode) == new:
            self.tokens = new_tokens
            self.emitted = new
        else:
            self.reset()  # screen text is right; stop tracking here
        return diff

    def accept_text_exact(self, text, whole_sequence=False,
                          replace_chars=None):
        """Replace the current word/sequence with `text` EXACTLY as
        saved (আমার নিজের সাজেশন, v2.1.0): no trailing space, no
        ANSI re-encoding, line breaks preserved.  Returns the
        (backspaces, insert) diff, or None.

        Tracking is dropped afterwards: the inserted message is
        finished text, not a composition, so Backspace deletes it
        natively char by char instead of as one giant token, and
        the next word starts a fresh session."""
        if replace_chars:
            # Explicit span (v2.1.2 price override: the typed
            # "প্রাইস ২৮০০" name+space+amount all go away).
            segment = self.emitted[-replace_chars:]
        elif whole_sequence:
            cut = max(self.emitted.rfind(ch) for ch in BOUNDARY_TOKENS)
            segment = self.emitted[cut + 1:]
        else:
            segment, _prefix = self.current_word()
        if not segment:
            return None
        # Exact replacement (v2.1.3): delete the whole typed
        # segment and paste the full text.  A trimmed diff
        # (common prefix kept, e.g. প্রা১২০০ -> প্রাইস ১২০০...)
        # would rely on per-codepoint Backspace in the target
        # app, which deletes grapheme clusters instead.
        diff = (len(segment), text)
        self.reset()
        return diff

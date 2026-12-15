"""Unicode <-> Bijoy ANSI (SutonnyMJ encoding) conversion.

Own implementation. The mapping tables are encoding facts (which
legacy glyph slot holds which Bangla letter), cross-checked against
public conversion charts and known vectors:
    আমার=Avgvi  আমি=Avwg  বাংলা=evsjv  বাংলাদেশ=evsjv‡`k
    কোথায়=‡Kv_vq  কর্ম=Kg©  প্রথম=cÖ_g  কৃষক=K„lK  শিক্ষক=wk¶K

Bijoy ANSI stores glyphs in visual order: pre-kars (ি ে ৈ) before
the cluster, ো/ৌ split around it, reph (©) after the cluster it
sits on, and many conjuncts as single precomposed glyphs.
Decoding accepts the common glyph variants (ÿ/¶ for ক্ষ, z/y for ু,
…/„ for ৃ, Í/— in ন্ত/স্ত, i“/iæ for রু ...); encoding emits the
classic forms above.
"""

import unicodedata

# --- single letters ---------------------------------------------------------
_VOWELS = {
    "অ": "A", "আ": "Av", "ই": "B", "ঈ": "C", "উ": "D", "ঊ": "E",
    "ঋ": "F", "এ": "G", "ঐ": "H", "ও": "I", "ঔ": "J",
}
_CONSONANTS = {
    "ক": "K", "খ": "L", "গ": "M", "ঘ": "N", "ঙ": "O",
    "চ": "P", "ছ": "Q", "জ": "R", "ঝ": "S", "ঞ": "T",
    "ট": "U", "ঠ": "V", "ড": "W", "ঢ": "X", "ণ": "Y",
    "ত": "Z", "থ": "_", "দ": "`", "ধ": "a", "ন": "b",
    "প": "c", "ফ": "d", "ব": "e", "ভ": "f", "ম": "g",
    "য": "h", "র": "i", "ল": "j", "শ": "k", "ষ": "l",
    "স": "m", "হ": "n", "\u09dc": "o", "\u09dd": "p", "\u09df": "q",
    "ৎ": "r",
}
_KARS = {  # post-position kars and signs (pre-kars handled by reordering)
    "া": "v", "ী": "x", "ু": "y", "ূ": "~", "ৃ": "„",
    "ং": "s", "ঃ": "t", "ঁ": "u",
}
_PRE_KARS = {"ি": "w", "ে": "‡", "ৈ": "‰"}
_DIGITS = {bn: str(i) for i, bn in enumerate("০১২৩৪৫৬৭৮৯")}

# --- conjunct / special glyphs (unicode cluster -> ANSI) --------------------
_CONJUNCTS = {
    "ক্ক": "°", "ক্ট": "±", "ক্ত": "³", "ক্ব": "K¡", "ক্র": "µ",
    "ক্ল": "K¬", "ক্ষ": "¶", "ক্স": "·", "ক্ষ্ম": "²", "ক্ষ্ণ": "¶è",
    "ক্ম": "´", "ক্ন": "Kè", "ক্ত্র": "³«", "ক্ষ্ব": "¶¡",
    "গু": "¸", "গ্ধ": "»", "গ্ন": "Mœ", "গ্ম": "M¥", "গ্ল": "M¬",
    "গ্র": "MÖ", "গ্রু": "Mªy", "গ্ব": "M¦",
    "ঙ্ক": "¼", "ঙ্ক্ষ": "•¶", "ঙ্খ": "•L", "ঙ্গ": "½", "ঙ্ঘ": "•N",
    "চ্চ": "”P", "চ্ছ": "”Q", "চ্ছ্ব": "”Q¡", "চ্ঞ": "”T",
    "জ্জ": "¾", "জ্জ্ব": "¾¡", "জ্ঝ": "À", "জ্ঞ": "Á", "জ্ব": "R¡",
    "ঞ্চ": "Â", "ঞ্ছ": "Ã", "ঞ্জ": "Ä", "ঞ্ঝ": "Å",
    "ট্ট": "Æ", "ট্ব": "U¡", "ট্ম": "U¥",
    "ড্ড": "Ç",
    "ণ্ট": "È", "ণ্ঠ": "É", "ণ্ড": "Ê", "ণ্ব": "Y^",
    "ত্ত": "Ë", "ত্ত্র": "Ë«", "ত্ত্ব": "Ë¡", "ত্থ": "Ì", "ত্ন": "Zœ", "ত্ম": "Z¥",
    "ত্ব": "Z¡", "ত্র": "Î",
    "থ্ব": "_¡", "থ্র": "_ª",
    "দ্গ": "˜M", "দ্ঘ": "˜N", "দ্দ": "Ï", "দ্ধ": "×", "দ্ব": "Ø",
    "দ্ভ": "™¢", "দ্ম": "Ù", "দ্র": "`ª", "দ্রু": "`ª“",
    "ধ্ব": "aŸ", "ধ্ম": "a¥", "ধ্র": "aª",
    "ন্ট": "›U", "ন্ঠ": "Ú", "ন্ড": "Û", "ন্ত": "šÍ", "ন্তু": "š‘",
    "ন্ত্ব": "šÍ¡", "ন্ত্র": "š¿", "ন্থ": "š’", "ন্দ": "›`",
    "ন্দ্ব": "›Ø", "ন্ধ": "Ü", "ন্ন": "bœ", "ন্ব": "š^", "ন্ম": "b¥",
    "ন্স": "Ý",
    "প্ট": "Þ", "প্ত": "ß", "প্ন": "cœ", "প্প": "à", "প্ল": "c¬",
    "প্স": "á", "প্র": "cÖ",
    "ফ্ল": "d¬", "ফ্র": "d«",
    "ব্জ": "â", "ব্দ": "ã", "ব্ধ": "ä", "ব্ব": "eŸ", "ব্ল": "e¬",
    "ব্র": "eª",
    "ভ্র": "å",
    "ম্ন": "gœ", "ম্প": "¤ú", "ম্ফ": "ç", "ম্ব": "¤^", "ম্ভ": "¤¢",
    "ম্ভ্র": "¤£", "ম্ম": "¤§", "ম্ল": "¤¬", "ম্র": "gª", "ম্প্র": "¤cÖ",
    "রু": "iæ", "রূ": "iƒ",
    "ল্ক": "é", "ল্গ": "ê", "ল্ট": "ë", "ল্ড": "ì", "ল্ফ": "î",
    "ল্ব": "j¦", "ল্ম": "j¥", "ল্ল": "jø", "ল্প": "í",
    "শু": "ï", "শ্চ": "ð", "শ্ন": "kœ", "শ্ব": "k¦", "শ্ম": "k¥",
    "শ্ল": "kø", "শ্র": "kª", "শ্ছ": "ñ",
    "ষ্ক": "®‹", "ষ্ক্র": "®Œ", "ষ্ট": "ó", "ষ্ঠ": "ô", "ষ্ণ": "ò",
    "ষ্প": "®ú", "ষ্প্র": "®cÖ", "ষ্ফ": "õ", "ষ্ম": "®§",
    "স্ক": "¯‹", "স্ক্র": "¯Œ", "স্ট": "÷", "স্খ": "ö", "স্ত": "¯Í",
    "স্তু": "¯‘", "স্ত্র": "¯¿", "স্থ": "¯’", "স্ন": "mœ",
    "স্প": "¯ú", "স্প্র": "¯cÖ", "স্ত্ব": "¯Í¡", "স্ফ": "ù", "স্ব": "¯^", "স্ম": "¯§", "স্ল": "¯¬",
    "হু": "û", "হ্ণ": "nè", "হ্ন": "ý", "হ্ব": "nŸ", "হ্ম": "þ",
    "হ্ল": "n¬", "হৃ": "ü", "হ্র": "nª",
}

# Phala fallbacks for clusters not in the table: base + glyph
_PHALA = {"র": "Ö", "য": "¨", "ব": "¡", "ল": "¬", "ম": "¥", "ন": "œ"}

_CONS_SET = set(_CONSONANTS)
_KAR_SET = set("ািীুূৃেৈোৌ")
_SIGN_SET = set("ংঃঁ")


def _normalize(text):
    return unicodedata.normalize("NFC", text)


def _compose_nukta(text):
    """ড+় / ঢ+় / য+় -> single code points ড়/ঢ়/য় for parsing.
    (These are Unicode composition exclusions, so NFC leaves them
    decomposed; explicit escapes are used because the composed and
    decomposed spellings look identical in source.)"""
    return (text.replace("\u09a1\u09bc", "\u09dc")
                .replace("\u09a2\u09bc", "\u09dd")
                .replace("\u09af\u09bc", "\u09df"))


def _cluster_glyph(cluster):
    """ANSI glyph(s) for a consonant cluster like ক্ত / স্ত্র / ক্দ."""
    if cluster in _CONJUNCTS:
        return _CONJUNCTS[cluster]
    parts = cluster.split("্")
    if len(parts) == 1:
        return _CONSONANTS.get(cluster, cluster)
    # longest known head + phala/hasant tail
    for cut in range(len(parts) - 1, 0, -1):
        head = "্".join(parts[:cut])
        tail = parts[cut:]
        if head in _CONJUNCTS or head in _CONSONANTS:
            glyph = _CONJUNCTS.get(head) or _CONSONANTS[head]
            for piece in tail:
                if piece in _PHALA and len(tail) == 1:
                    glyph += _PHALA[piece]
                else:
                    glyph += "&" + _CONSONANTS.get(piece, piece)
            return glyph
    # generic fallback: consonant & consonant & ...
    return "&".join(_CONSONANTS.get(p, p) for p in parts)


def _parse_cluster(text, i):
    """Parse consonant cluster at i. Return (cluster, next_i, trailing_hasant)."""
    cluster = text[i]
    i += 1
    trailing = False
    while i + 1 < len(text) and text[i] == "্" and text[i + 1] in _CONS_SET:
        cluster += "্" + text[i + 1]
        i += 2
    if i < len(text) and text[i] == "্":
        trailing = True
        i += 1
    return cluster, i, trailing


def unicode_to_bijoy(text):
    text = _compose_nukta(_normalize(text))
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]

        # reph: র্ + cluster  ->  cluster glyph + ©
        if ch == "র" and i + 2 < n and text[i + 1] == "্" \
                and text[i + 2] in _CONS_SET:
            cluster, j, _ = _parse_cluster(text, i + 2)
            kar = text[j] if j < n and text[j] in _KAR_SET else None
            if kar:
                j += 1
            out.append(_emit_cluster(cluster, kar, reph=True))
            i = j
            continue

        if ch in _CONS_SET:
            cluster, j, trailing = _parse_cluster(text, i)
            kar = None
            if j < n and text[j] in _KAR_SET and not trailing:
                kar = text[j]
                j += 1
            out.append(_emit_cluster(cluster, kar))
            if trailing:
                out.append("&")
            i = j
            continue

        if ch in _VOWELS:
            out.append(_VOWELS[ch])
        elif ch in _KARS or ch in _PRE_KARS:
            out.append(_KARS.get(ch) or _PRE_KARS[ch])
        elif ch in _DIGITS:
            out.append(_DIGITS[ch])
        elif ch == "।":
            out.append("|")
        elif ch == "॥":
            out.append("\\")
        elif ch in "“”‘’":
            out.append({"“": "Ò", "”": "Ó", "‘": "Ô", "’": "Õ"}[ch])
        elif ch == "৳":
            out.append("$")
        elif ch == "্":
            out.append("&")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _emit_cluster(cluster, kar, reph=False):
    """Cluster + optional kar (+reph) -> ANSI in visual order."""
    # special cluster+kar glyphs (গু, শু, রু, ন্তু ...)
    if kar and (cluster + kar) in _CONJUNCTS:
        glyph = _CONJUNCTS[cluster + kar]
        return glyph + ("©" if reph else "")
    glyph = _cluster_glyph(cluster)
    if kar in _PRE_KARS:
        return _PRE_KARS[kar] + glyph + ("©" if reph else "")
    if kar == "ো":
        return "‡" + glyph + ("©" if reph else "") + "v"
    if kar == "ৌ":
        return "‡" + glyph + ("©" if reph else "") + "Š"
    result = glyph + ("©" if reph else "")
    if kar:
        result += _KARS[kar]
    return result


# ---------------------------------------------------------------------------
# Bijoy ANSI -> Unicode
# ---------------------------------------------------------------------------
# Decode-only variants accepted in addition to the encode table.
_DECODE_VARIANTS = {
    "ÿ": "ক্ষ",        # modern ক্ষ
    "z": "ু", "‚": "ূ", "…": "ৃ",
    "š—": "ন্ত", "¯—": "স্ত", "š—¡": "ন্ত্ব",
    "i“": "রু", "`ªæ": "দ্রু", "Mªæ": "গ্রু",
    "Mø": "গ্ল", "cø": "প্ল", "eø": "ব্ল", "¤ø": "ম্ল", "¯ø": "স্ল",
    "ˆ": "ৈ",          # word-initial ai-kar variant
    "¸": "গু",
    "Kœ": "ক্ন", "ø": "স্ন", "Y¡": "ণ্ব", "¤c": "ম্প",
    "Mª": "গ্র", "eÖ": "ব্র", "dÖ": "ফ্র", "¯—¡": "স্ত্ব",
    "Ò": "“", "Ó": "”", "Ô": "‘", "Õ": "’",
}
# Prefix glyphs: consonant + hasant, joins the next consonant.
_PREFIX = {"¯": "স", "š": "ন", "¤": "ম", "®": "ষ", "•": "ঙ",
           "˜": "দ", "”": "চ", "›": "ন"}
# Phala glyphs: hasant + consonant, attaches to previous cluster.
_PHALA_DECODE = {"Ö": "র", "ª": "র", "«": "র", "¨": "য",
                 "¡": "ব", "^": "ব", "¦": "ব", "Ÿ": "ব",
                 "¬": "ল", "ø": "ল", "¥": "ম", "§": "ম",
                 "œ": "ন", "ú": "প", "‹": "ক", "è": "ণ"}


def _build_decode_table():
    table = {}
    for uni, ansi in list(_VOWELS.items()) + list(_CONSONANTS.items()) \
            + list(_CONJUNCTS.items()):
        table.setdefault(ansi, uni)
    table.update(_DECODE_VARIANTS)
    return table


_DECODE = _build_decode_table()
_DECODE_KEYS = sorted(_DECODE, key=len, reverse=True)
_SINGLE_KAR = {v: k for k, v in _KARS.items()}
_SINGLE_KAR.update({"z": "ু", "‚": "ূ", "…": "ৃ"})
_PRE_KAR_DECODE = {v: k for k, v in _PRE_KARS.items()}
_PRE_KAR_DECODE["ˆ"] = "ৈ"


def _tokenize_ansi(text):
    """ANSI text -> units: (kind, value)
    kind: cluster | vowel | prekar | postkar | sign | reph | other
    """
    units = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        # longest conjunct/letter match first
        matched = None
        for key in _DECODE_KEYS:
            if text.startswith(key, i):
                matched = key
                break
        if matched is not None:
            uni = _DECODE[matched]
            if uni in _VOWELS:
                units.append(("vowel", uni))
            elif uni in ("গু", "শু", "হু", "রু", "রূ", "হৃ", "গ্রু", "দ্রু",
                         "ন্তু", "স্তু"):
                # cluster with kar baked in: split kar back out
                units.append(("cluster", uni[:-1]))
                units.append(("postkar", uni[-1]))
            else:
                units.append(("cluster", uni))
            i += len(matched)
            continue
        if ch in _PRE_KAR_DECODE:
            units.append(("prekar", _PRE_KAR_DECODE[ch]))
        elif ch in _SINGLE_KAR:
            kar = _SINGLE_KAR[ch]
            units.append(("sign" if kar in _SIGN_SET else "postkar", kar))
        elif ch == "Š":
            units.append(("postkar", "ৗ"))
        elif ch == "©":
            units.append(("reph", "র্"))
        elif ch == "&":
            units.append(("hasant", "্"))
        elif ch in _PREFIX:
            units.append(("prefix", _PREFIX[ch]))
        elif ch in _PHALA_DECODE:
            units.append(("phala", _PHALA_DECODE[ch]))
        elif ch == "|":
            units.append(("other", "।"))
        elif ch == "\\":
            units.append(("other", "॥"))
        elif ch == "$":
            units.append(("other", "৳"))
        elif ch.isdigit():
            units.append(("other", "০১২৩৪৫৬৭৮৯"[int(ch)]))
        else:
            units.append(("other", ch))
        i += 1
    return units


def bijoy_to_unicode(text):
    units = _tokenize_ansi(text)
    segs = []            # [text, kind] kind: cluster|vowel|other
    pending_prekar = None
    pending_seg = None

    def finalize_prekar():
        nonlocal pending_prekar, pending_seg
        if pending_prekar is not None and pending_seg is not None:
            pending_seg[0] += pending_prekar
        pending_prekar = None
        pending_seg = None

    def last_cluster():
        if segs and segs[-1][1] == "cluster":
            return segs[-1]
        return None

    join_next = False    # previous unit was prefix/hasant: join into one seg
    for kind, val in units:
        if kind == "prekar":
            finalize_prekar()
            pending_prekar = val
            pending_seg = None
            join_next = False
        elif kind == "cluster":
            seg = last_cluster()
            if join_next and seg is not None:
                seg[0] += "্" + val
                if pending_prekar is not None and pending_seg is None:
                    pending_seg = seg
            elif pending_prekar is not None and pending_seg is None:
                seg = [val, "cluster"]
                segs.append(seg)
                pending_seg = seg
            else:
                finalize_prekar()
                segs.append([val, "cluster"])
            join_next = False
        elif kind == "prefix":
            finalize_prekar()
            segs.append([val, "cluster"])
            join_next = True
        elif kind == "hasant":
            seg = last_cluster()
            if seg is not None:
                join_next = True
            else:
                segs.append(["্", "other"])
        elif kind == "phala":
            seg = last_cluster()
            if seg is not None:
                seg[0] += "্" + val
                if pending_prekar is not None and pending_seg is None:
                    pending_seg = seg
            else:
                finalize_prekar()
                segs.append(["্" + val, "other"])
            join_next = False
        elif kind == "postkar":
            if pending_prekar == "ে" and pending_seg is not None \
                    and val in ("া", "ৗ"):
                pending_seg[0] += "ো" if val == "া" else "ৌ"
                pending_prekar = None
                pending_seg = None
            else:
                finalize_prekar()
                seg = last_cluster()
                if seg is not None:
                    seg[0] += val
                elif segs and segs[-1][1] == "vowel" \
                        and segs[-1][0] == "অ" and val == "া":
                    segs[-1][0] = "আ"
                else:
                    segs.append([val, "other"])
            join_next = False
        elif kind == "reph":
            finalize_prekar()
            seg = last_cluster()
            if seg is not None:
                seg[0] = "র্" + seg[0]
            else:
                segs.append(["র্", "other"])
            join_next = False
        elif kind == "vowel":
            finalize_prekar()
            segs.append([val, "vowel"])
            join_next = False
        else:  # sign, other
            finalize_prekar()
            if kind == "sign" and segs:
                segs[-1][0] += val
            else:
                segs.append([val, "other"])
            join_next = False

    out = "".join(s[0] for s in segs)
    if pending_prekar is not None:
        out += pending_prekar
    if join_next and segs and segs[-1][1] == "cluster":
        out += "্"
    return _compose_nukta(_normalize(out))

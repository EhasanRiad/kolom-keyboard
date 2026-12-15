"""Layout chart text, generated from the actual layout tables so the
chart can never drift from what the engine does."""

from layouts import BIJOY_KEYS, PROBHAT_KEYS

_ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm"]


def _bijoy_chart():
    lines = ["বিজয় লেআউট (ইউনিকোড ও ANSI — একই কি-পজিশন)",
             "প্রতিটি ঘরে: কি = সাধারণ / Shift-এ", "সংখ্যার কি = বাংলা অঙ্ক (১২৩৪৫৬৭৮৯০)", ""]
    for row in _ROWS:
        cells = []
        for key in row:
            normal = BIJOY_KEYS.get(key, ("", key))[1]
            shift = BIJOY_KEYS.get(key.upper(), ("", ""))[1]
            cells.append(f"{key}={normal}/{shift}" if shift else f"{key}={normal}")
        lines.append("  ".join(cells))
    lines += [
        "\\ = ৎ / ঃ        Shift+7 = ঁ        Shift+4 = ৳",
        "",
        "নিয়ম:",
        "• ি ে ৈ-কার অক্ষরের আগে:  d j = কি,  c j = কে,  c j f = কো,  c j Shift+X = কৌ",
        "• যুক্তাক্ষরে মাঝখানে g:  j g k = ক্ত",
        "• স্বরবর্ণ g + কার:  g f = আ,  g d = ই,  g s = উ,  g c = এ (অ = Shift+F, ও = x)",
        "• রেফ Shift+A অক্ষরের পরে:  j m Shift+A = কর্ম",
        "• র-ফলা z, য-ফলা Shift+Z:  j z = ক্র,  j Shift+Z = ক্য",
        "• সংখ্যা বাংলা অঙ্কে ওঠে (ANSI মোডে ASCII থাকে)।",
    ]
    return "\n".join(lines)


def _probhat_chart():
    lines = ["প্রভাত লেআউট (ইউনিকোড, লজিক্যাল অর্ডার — কার অক্ষরের পরে)",
             "প্রতিটি ঘরে: কি = সাধারণ / Shift-এ", "সংখ্যার কি = বাংলা অঙ্ক (১২৩৪৫৬৭৮৯০)", ""]
    for row in _ROWS:
        cells = []
        for key in row:
            normal = PROBHAT_KEYS.get(key, key)
            shift = PROBHAT_KEYS.get(key.upper(), "")
            cells.append(f"{key}={normal}/{shift}" if shift else f"{key}={normal}")
        lines.append("  ".join(cells))
    lines += [
        "[ = ে / ৈ     ] = ো / ৌ     / = ্ (হসন্ত)     . = ।     Shift+, = ৃ",
        "Shift+7 = ঞ   Shift+8 = ৎ   Shift+4 = ৳",
        "",
        "উদাহরণ:  k i = কি,  k / f = ক্ত,  v m a r = আমার,  b a L l a = বাংলা",
        "নোট: AltGr লেয়ার v1-এ নেই।",
    ]
    return "\n".join(lines)


_PHONETIC = """ফোনেটিক (অভ্র-স্টাইল) — ইংরেজি উচ্চারণে বাংলা
amar=আমার  ami=আমি  bangla=বাংলা  bondhu=বন্ধু  shikkha=শিক্ষা
dhorrmo=ধর্ম  bidyaloy=বিদ্যালয়  bishwo=বিশ্ব  bhalO=ভালো  onek=অনেক

স্বর: a=আ/া  i=ি  ee/I=ী  u/oo=ু  U=ূ  e=ে  O=ো  OI=ৈ  OU=ৌ  rri=ৃ
     o = অ (শুরুতে) / অন্তর্নিহিত স্বর (কক = kok, ক্ক = kk)
ব্যঞ্জন: kh ঘ=gh চ=c ছ=ch জ=j ঝ=jh ট=T ঠ=Th ড=D ঢ=Dh ণ=N ত=t থ=th
     দ=d ধ=dh ন=n প=p ফ=f/ph ব=b ভ=v/bh ম=m য=z য়=y/Y র=r ড়=R ঢ়=Rh
     ল=l শ=sh/S ষ=Sh স=s হ=h ঙ=Ng ঞ=NG ং=ng
যুক্ত: kt=ক্ত  bya=ব্যা (য-ফলা)  kra=ক্রা (র-ফলা)  shwo=শ্ব (ব-ফলা)
     rr = রেফ (korrmo=কর্ম)   ` যুক্ত ভাঙে (ek`i=একই)   ,, = দৃশ্যমান হসন্ত
চিহ্ন: :=ঃ  ^=ঁ  .=।  $=৳  সংখ্যা = বাংলা অঙ্ক"""

CHART_TEXT = "\n\n".join([_bijoy_chart(), _probhat_chart(), _PHONETIC]) + "\n"

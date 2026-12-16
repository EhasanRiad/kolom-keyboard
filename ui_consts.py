"""Shared UI text/constants (used by the Qt UI)."""

MODE_COLORS = {
    "english": (148, 163, 184),      # gray dot
    "bijoy_unicode": (4, 106, 74),   # deep green
    "bijoy_ansi": (234, 88, 12),     # orange dot
    "probhat": (13, 148, 136),       # teal
    "phonetic": (101, 163, 13),      # lime green
}
TOPBAR_LABELS = {
    "english": "ইংরেজি",
    "bijoy_unicode": "বিজয় ইউনিকোড",
    "bijoy_ansi": "বিজয় ANSI",
    "probhat": "প্রভাত",
    "phonetic": "ফোনেটিক",
}
MODE_SHORTCUTS = {
    "english": "Ctrl+Alt+E",
    "bijoy_unicode": "Ctrl+Alt+U",
    "bijoy_ansi": "Ctrl+Alt+B",
    "probhat": "Ctrl+Alt+P",
    "phonetic": "Ctrl+Alt+F",
}
MODE_DESCS = {
    "english": "সাধারণ ইংরেজি টাইপিং",
    "bijoy_unicode": "বিজয় লেআউট · ইউনিকোড আউটপুট",
    "bijoy_ansi": "বিজয় লেআউট · SutonnyMJ এনকোডিং",
    "probhat": "প্রভাত লেআউট · ইউনিকোড আউটপুট",
    "phonetic": "উচ্চারণে বাংলা · amar = আমার",
}
SHORTCUT_ROWS = (
    ("F12", "ইংরেজি ↔ বাংলা টগল"),
    ("Ctrl+Alt+U", "বিজয় (ইউনিকোড)"),
    ("Ctrl+Alt+B", "বিজয় (ANSI)"),
    ("Ctrl+Alt+E", "ইংরেজি"),
    ("Ctrl+Alt+P / F", "প্রভাত / ফোনেটিক (সেটিংসে চালু থাকলে)"),
    ("Ctrl+Alt+V", "ভয়েস টাইপিং চালু/বন্ধ"),
    ("↑ / ↓", "সাজেশন বাছাই — লেখায় সরাসরি বসবে"),
    ("Enter", "মেসেজ সেন্ড (সাজেশন বসাবে না)"),
    ("Tab / ক্লিক", "সাজেশন বেছে বসাও"),
    ("Esc", "টাইপ করা শব্দে ফেরত / ভয়েস বাতিল"),
)
ANSI_FONT_NOTE = ("নোট: বিজয় (ANSI) মোডে লেখা SutonnyMJ এনকোডিংয়ে ওঠে। "
                  "Word-এ বাংলা দেখতে PC-তে SutonnyMJ ফন্ট ইনস্টল থাকতে হবে "
                  "(ফন্টটি লাইসেন্সের কারণে অ্যাপের সঙ্গে দেওয়া হয়নি)।")
FONT_PREFERENCE = ("Hind Siliguri", "Nirmala UI", "Segoe UI")  # Hind Siliguri is bundled in fonts/

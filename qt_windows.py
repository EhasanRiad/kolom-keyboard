"""Kolom Keyboard v2 - Qt windows (settings, chart, converter, welcome,
progress).  Pure UI: every action calls back into the app object."""

import webbrowser

from PySide6.QtCore import (QEasingCurve, QPointF, QRectF, Qt,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractButton, QDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea,
                               QSlider, QStackedWidget, QVBoxLayout, QWidget,
                               QCheckBox)

import clipboard_guard
import qt_ui
import ui_consts as K
import voice
from controller import MAIN_MODES
from engine import MODE_LABELS_BN, MODE_LETTERS
from qt_ui import P, ui_font
from version import APP_VERSION

from version import APP_NAME_BN, DEVELOPER_NAME as DEV_NAME


def hexrgb(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


def app_stylesheet():
    fam = qt_ui.font_family()
    return f"""
    * {{ font-family: '{fam}'; font-size: 10.5pt; color: {P['INK']}; }}
    QWidget#win {{ background: {P['BG']}; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent;
        border: none; }}
    QFrame#card {{ background: {P['CARD']}; border: 1px solid {P['BORDER']};
        border-radius: 12px; }}
    QFrame#warn {{ background: {P['AMBER_BG']};
        border: 1px solid {P['AMBER_BORDER']}; border-radius: 12px; }}
    QLabel {{ background: transparent; }}
    QLabel#muted {{ color: {P['MUTED']}; font-size: 9pt; }}
    QLabel#warnText {{ color: {P['AMBER_TEXT']}; font-size: 9pt; }}
    QLabel#section {{ font-size: 12pt; font-weight: 700; }}
    QPushButton#btn {{ background: {P['SOFT']}; color: {P['GREEN_DARK']};
        border: 1px solid {P['BORDER']}; border-radius: 9px;
        padding: 8px 18px; font-weight: 600; }}
    QPushButton#btn:hover {{ background: {P['SOFT_HOVER']}; }}
    QPushButton#primary {{ background: {P['ACCENT']}; color: white; border: none;
        border-radius: 9px; padding: 9px 20px; font-weight: 700; }}
    QPushButton#primary:hover {{ background: {P['GREEN']}; }}
    QPushButton#nav {{ text-align: left; border: none; border-radius: 10px;
        padding: 10px 14px; background: transparent; }}
    QPushButton#nav:hover {{ background: {P['SOFT_HOVER']}; }}
    QPushButton#nav:checked {{ background: {P['SOFT']}; color: {P['GREEN_DARK']};
        font-weight: 700; }}
    QListWidget {{ background: {P['CARD']}; border: 1px solid {P['BORDER']};
        border-radius: 8px; padding: 4px; outline: none; }}
    QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
    QListWidget::item:selected {{ background: {P['SOFT_HOVER']};
        color: {P['INK']}; }}
    QPlainTextEdit, QLineEdit {{ background: {P['CARD']};
        border: 1px solid {P['BORDER']};
        border-radius: 8px; padding: 8px; selection-background-color:
        {P['SOFT_HOVER']}; selection-color: {P['INK']}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {P['BORDER']}; border-radius: 4px;
        min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: {P['MUTED']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QSlider::groove:horizontal {{ height: 4px; background: {P['SOFT_HOVER']};
        border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {P['GREEN']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: white; border: 2px solid
        {P['GREEN']}; width: 14px; height: 14px; margin: -7px 0;
        border-radius: 9px; }}
    QProgressBar {{ background: {P['SOFT_HOVER']}; border: none;
        border-radius: 5px; height: 10px; text-align: center; color: transparent; }}
    QProgressBar::chunk {{ background: {P['GREEN']}; border-radius: 5px; }}
    QDialog, QMessageBox {{ background: {P['BG']}; }}
    QCheckBox {{ spacing: 8px; }}
    QToolTip {{ background: {P['CARD']}; color: {P['INK']};
        border: 1px solid {P['BORDER']}; padding: 4px 8px; }}
    """


# ---------------------------------------------------------------------------
# building blocks
# ---------------------------------------------------------------------------
class Switch(QAbstractButton):
    """iOS-style toggle with a short slide animation."""

    def __init__(self, checked=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(46, 26)
        self._pos = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on)
        self.toggled.connect(self._animate)

    def _on(self, v):
        self._pos = float(v)
        self.update()

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def set_silent(self, on):
        self.blockSignals(True)
        self.setChecked(on)
        self.blockSignals(False)
        self._pos = 1.0 if on else 0.0
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        track = qt_ui.lerp(P["SWITCH_OFF"],
                           P["GREEN"], self._pos)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, 46, 26), 13, 13)
        p.setBrush(QColor("white"))
        x = 3 + 20 * self._pos
        p.drawEllipse(QRectF(x, 3, 20, 20))


def make_button(text, cb=None, primary=False):
    b = QPushButton(text)
    b.setObjectName("primary" if primary else "btn")
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    if cb:
        b.clicked.connect(lambda: cb())
    return b


def make_card(kind="card"):
    f = QFrame()
    f.setObjectName(kind)
    lay = QVBoxLayout(f)
    lay.setContentsMargins(18, 12, 18, 12)
    lay.setSpacing(4)
    return f, lay


def muted(text, wrap=True):
    l = QLabel(text)
    l.setObjectName("muted")
    l.setWordWrap(wrap)
    return l


def section(lay, title, sub=None):
    box = QWidget()
    h = QVBoxLayout(box)
    h.setContentsMargins(0, 14, 0, 4)
    h.setSpacing(1)
    row = QHBoxLayout()
    tick = QFrame()
    tick.setFixedSize(4, 16)
    tick.setStyleSheet(f"background:{P['GREEN']}; border-radius:2px;")
    row.addWidget(tick)
    lab = QLabel(title)
    lab.setObjectName("section")
    row.addWidget(lab)
    row.addStretch()
    h.addLayout(row)
    if sub:
        h.addWidget(muted(sub))
    lay.addWidget(box)


def switch_row(lay, title, desc, checked, cb):
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 8, 0, 8)
    text = QVBoxLayout()
    text.setSpacing(1)
    t = QLabel(title)
    t.setStyleSheet("font-weight:700;")
    text.addWidget(t)
    if desc:
        text.addWidget(muted(desc))
    h.addLayout(text, 1)
    sw = Switch(checked)
    sw.toggled.connect(lambda on: cb(on))
    h.addWidget(sw, 0, Qt.AlignVCenter)
    lay.addWidget(row)
    return sw


def dev_link():
    """Developer name as a link-looking label (no URL shown)."""
    lab = QLabel(f"ডেভেলপার: <a href='dev' style='color:{P['ACCENT']};"
                 f"font-weight:700;text-decoration:none'>{DEV_NAME}</a>")
    lab.setTextFormat(Qt.RichText)
    lab.setCursor(Qt.PointingHandCursor)
    lab.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
    lab.linkActivated.connect(lambda _l: webbrowser.open(
        "https://facebook.com/EhasanRiad"))
    return lab


def scroll_page():
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(26, 6, 26, 24)
    lay.setSpacing(6)
    area.setWidget(inner)
    return area, lay


def header(title, sub, version=True):
    w = QWidget()
    w.setFixedHeight(88)
    w.setObjectName("hdr")
    w.setAttribute(Qt.WA_StyledBackground, True)
    w.setStyleSheet(f"QWidget#hdr{{background:{P['CARD']};}}")
    h = QHBoxLayout(w)
    h.setContentsMargins(28, 14, 28, 14)
    logo = QLabel("ক")
    logo.setFixedSize(52, 52)
    logo.setAlignment(Qt.AlignCenter)
    logo.setStyleSheet(f"background:{P['GREEN']};color:white;border-radius:14px;"
                       "font-size:22pt;font-weight:700;")
    h.addWidget(logo)
    v = QVBoxLayout()
    v.setSpacing(0)
    t = QLabel(title)
    t.setStyleSheet("font-size:17pt;font-weight:700;")
    v.addWidget(t)
    v.addWidget(muted(sub, False))
    h.addSpacing(8)
    h.addLayout(v, 1)
    if version:
        pill = QLabel(f"v{APP_VERSION}")
        pill.setStyleSheet(f"background:{P['SOFT']};color:{P['GREEN_DARK']};"
                           "border-radius:10px;padding:3px 10px;"
                           "font-family:Consolas;font-weight:700;font-size:9pt;")
        h.addWidget(pill)
    return w


class BaseWindow(QWidget):
    closed = Signal(str)

    def __init__(self, key, title, size):
        super().__init__()
        self.key = key
        self.setObjectName("win")
        self.setWindowTitle(title)
        self.resize(*size)

    def closeEvent(self, e):
        self.closed.emit(self.key)
        super().closeEvent(e)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
class SettingsWindow(BaseWindow):
    PAGES = (("general", "⚙", "সাধারণ"), ("modes", "ক", "মোড"),
             ("suggestions", "★", "সাজেশন"),
             ("custom", "✎", "আমার সাজেশন"), ("voice", "◉", "ভয়েস"),
             ("about", "●", "সম্পর্কে"))

    def __init__(self, app):
        super().__init__("settings", f"{APP_NAME_BN} — সেটিংস", (860, 740))
        self.app = app
        s = app.settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(header(
            APP_NAME_BN,
            "বিজয় · প্রভাত · ফোনেটিক — এক অ্যাপেই সব বাংলা টাইপিং"))
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{P['BORDER']};")
        outer.addWidget(line)
        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)

        nav = QWidget()
        nav.setFixedWidth(196)
        nav.setObjectName("navbar")
        nav.setAttribute(Qt.WA_StyledBackground, True)
        nav.setStyleSheet(f"QWidget#navbar{{background:{P['NAV_BG']};}}")
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(10, 14, 10, 12)
        nl.setSpacing(2)
        self.stack = QStackedWidget()
        self.nav_btns = {}
        for i, (key, glyph, label) in enumerate(self.PAGES):
            b = QPushButton(f"{glyph}   {label}")
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect((lambda k: lambda: self.show_page(k))(key))
            nl.addWidget(b)
            self.nav_btns[key] = b
        nl.addStretch()
        v = QLabel(f"v{APP_VERSION}")
        v.setObjectName("muted")
        nl.addWidget(v)
        nl.addWidget(dev_link())
        body.addWidget(nav)
        body.addWidget(self.stack, 1)

        self.pages = {}
        for key, builder in (("general", self._general), ("modes", self._modes),
                             ("suggestions", self._suggestions),
                             ("custom", self._custom),
                             ("voice", self._voice), ("about", self._about)):
            area, lay = scroll_page()
            builder(lay)
            lay.addStretch()
            self.stack.addWidget(area)
            self.pages[key] = area
        self.show_page("general")

    def show_page(self, key):
        for k, b in self.nav_btns.items():
            b.setChecked(k == key)
        self.stack.setCurrentWidget(self.pages[key])

    # -- pages ----------------------------------------------------------
    def _general(self, lay):
        a, s = self.app, self.app.settings
        section(lay, "চেহারা ও টুলবার")
        card, c = make_card()
        self.sw_dark = switch_row(c, "ডার্ক মোড",
                                  "টুলবার, সাজেশন, মেনু ও সেটিংস গাঢ় রঙে",
                                  qt_ui.THEME == "dark",
                                  lambda on: a.set_theme("dark" if on else "light"))
        self.sw_topbar = switch_row(c, "টপ বার", "স্ক্রিনের উপরে ভাসমান মোড বার",
                                    s.get("topbar", True), a.set_topbar_visible)
        self.sw_mini = switch_row(
            c, "ছোট বার (মিনি)",
            "শুধু মোডের নাম · টুলবারে ডাবল-ক্লিকেও হয়",
            s.get("topbar_mini", False),
            lambda on: a.toggle_topbar_mini() if on != bool(
                a.settings.get("topbar_mini", False)) else None)
        switch_row(c, "মোড নির্দেশক",
                   "মোড বদলালে স্ক্রিনের কোণে ছোট পিল দেখাও",
                   s.get("indicator", True), a.set_indicator)
        lab = QLabel("টুলবারের স্বচ্ছতা")
        lab.setStyleSheet("font-weight:700;")
        c.addWidget(lab)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(55, 100)
        sl.setValue(int(round(float(s.get("topbar_opacity", 1.0)) * 100)))
        sl.setFixedWidth(280)
        sl.valueChanged.connect(a.set_opacity)
        c.addWidget(sl)
        lay.addWidget(card)

        section(lay, "আচরণ")
        card, c = make_card()
        switch_row(c, "প্রতি-অ্যাপ মোড মনে রাখুন",
                   "Word-এ ANSI, চ্যাটে ইউনিকোড — অ্যাপ অনুযায়ী মোড নিজে বদলে যাবে",
                   s.get("per_app_mode", True), lambda on: a.set_flag("per_app_mode", on))
        switch_row(c, "অটো-স্টার্ট", "Windows চালুর সঙ্গে কলম চালু হোক",
                   a.autostart_enabled(), a.set_autostart)
        switch_row(c, "স্বয়ংক্রিয় আপডেট",
                   f"নতুন সংস্করণ এলে জানাবে · বর্তমান v{APP_VERSION}",
                   s.get("auto_update", True), lambda on: a.set_flag("auto_update", on))
        switch_row(c, "ক্র্যাশ হলে নিজে চালু হোক",
                   "অ্যাপ হঠাৎ বন্ধ হলে লগ রেখে আবার চালু হবে",
                   s.get("crash_restart", True), lambda on: a.set_flag("crash_restart", on))
        row = QHBoxLayout()
        row.addWidget(make_button("এখনই আপডেট চেক করুন",
                                  lambda: a.start_update_check(manual=True)))
        row.addWidget(make_button("স্বাগত জানালা আবার দেখুন", a.show_welcome))
        row.addStretch()
        c.addSpacing(6)
        c.addLayout(row)
        lay.addWidget(card)

        section(lay, "ব্যাকআপ", "সেটিংস ও শেখা শব্দ এক ফাইলে রাখুন বা ফেরত আনুন")
        card, c = make_card()
        row = QHBoxLayout()
        row.addWidget(make_button("সেটিংস এক্সপোর্ট", a.export_settings, True))
        row.addWidget(make_button("সেটিংস ইমপোর্ট", a.import_settings))
        row.addStretch()
        c.addLayout(row)
        lay.addWidget(card)

    def _modes(self, lay):
        a = self.app
        section(lay, "টাইপিং মোড",
                "মেইন ৩টি মোড টপ বারের ড্রপডাউনে থাকে; F12 দিয়ে বাংলা ↔ ইংরেজি বদলানো যায়")
        self.mode_cards = {}
        for mode in MAIN_MODES:
            btn = QPushButton()
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setFixedHeight(66)
            btn.clicked.connect((lambda m: lambda: a.choose_mode(m))(mode))
            h = QHBoxLayout(btn)
            h.setContentsMargins(16, 8, 16, 8)
            tile = QLabel(MODE_LETTERS[mode])
            tile.setFixedSize(38, 38)
            tile.setAlignment(Qt.AlignCenter)
            tile.setStyleSheet(f"background:{hexrgb(K.MODE_COLORS[mode])};"
                               "color:white;border-radius:10px;font-weight:700;"
                               "font-size:13pt;")
            tile.setAttribute(Qt.WA_TransparentForMouseEvents)
            h.addWidget(tile)
            v = QVBoxLayout()
            v.setSpacing(0)
            n = QLabel(MODE_LABELS_BN[mode])
            n.setStyleSheet("font-weight:700;background:transparent;")
            d = muted(f"{K.MODE_DESCS[mode]}  ·  {K.MODE_SHORTCUTS[mode]}", False)
            for w in (n, d):
                w.setAttribute(Qt.WA_TransparentForMouseEvents)
            v.addWidget(n)
            v.addWidget(d)
            h.addSpacing(8)
            h.addLayout(v, 1)
            chk = QLabel("✓")
            chk.setStyleSheet(f"color:{P['ACCENT']};font-size:14pt;font-weight:700;"
                              "background:transparent;")
            chk.setAttribute(Qt.WA_TransparentForMouseEvents)
            h.addWidget(chk)
            self.mode_cards[mode] = (btn, chk)
            lay.addWidget(btn)
        self.refresh_modes()

        section(lay, "অতিরিক্ত মোড")
        card, c = make_card()
        switch_row(c, "প্রভাত মোড", "টপ বারের ড্রপডাউনে যোগ করুন",
                   a.settings.get("probhat_enabled", False),
                   lambda on: a.set_optional("probhat_enabled", on))
        switch_row(c, "ফোনেটিক মোড", "টপ বারের ড্রপডাউনে যোগ করুন",
                   a.settings.get("phonetic_enabled", False),
                   lambda on: a.set_optional("phonetic_enabled", on))
        lay.addWidget(card)

        section(lay, "শর্টকাট")
        card, c = make_card()
        for keys, desc in K.SHORTCUT_ROWS:
            row = QHBoxLayout()
            kc = QLabel(keys)
            kc.setStyleSheet(f"background:{P['KEYCAP_BG']};border:1px solid "
                             f"{P['KEYCAP_BORDER']};border-radius:6px;"
                             "padding:2px 9px;font-family:Consolas;"
                             "font-weight:700;font-size:9pt;")
            row.addWidget(kc)
            row.addSpacing(10)
            row.addWidget(QLabel(desc), 1)
            c.addLayout(row)
        lay.addWidget(card)
        warn, w = make_card("warn")
        t = QLabel(K.ANSI_FONT_NOTE)
        t.setObjectName("warnText")
        t.setWordWrap(True)
        w.addWidget(t)
        lay.addSpacing(8)
        lay.addWidget(warn)

    def refresh_modes(self):
        a = self.app
        for mode, (btn, chk) in self.mode_cards.items():
            on = mode == a.controller.mode
            btn.setStyleSheet(
                f"QPushButton{{text-align:left;border-radius:12px;"
                f"background:{P['SOFT'] if on else P['CARD']};"
                f"border:{'2px solid ' + P['ACCENT'] if on else '1px solid ' + P['BORDER']};}}"
                f"QPushButton:hover{{background:{P['SOFT_HOVER']};}}")
            chk.setText("✓" if on else "")

    def _suggestions(self, lay):
        a = self.app
        section(lay, "শব্দ সাজেশন")
        card, c = make_card()
        switch_row(c, "শব্দ সাজেশন",
                   "৫ সারির তালিকা · ↑↓ লেখা বদলাবে, Enter সেন্ড · শেখা শব্দে ★ চিহ্ন",
                   a.settings.get("suggestions_enabled", True), a.set_suggestions)
        lay.addWidget(card)
        section(lay, "ছবি থেকে ফোন নাম্বার")
        card, c = make_card()
        switch_row(c, "ছবি কপি করলে নাম্বার অটো-কপি",
                   "স্ক্রিনশট কপি করলেই ফোন নাম্বার নিজে নিজে "
                   "কপি হয়ে পপআপে দেখাবে (অফলাইন OCR)। "
                   "অর্ডার আইডি থাকলে পপআপে দেখাবে, ক্লিকে কপি হবে",
                   a.settings.get("phone_ocr_enabled", True),
                   a.set_phone_ocr)
        switch_row(c, "স্ট্যাটাস স্ক্রিপ্ট সংযোগ",
                   "নাম্বার পেলেই Believers স্ট্যাটাস স্ক্রিপ্টকে "
                   "জানিয়ে দেবে (শুধু এই PC-র ভিতরে)। নাম্বারসহ "
                   "লেখা কপি করলেও স্ট্যাটাস খুঁজবে, আপনার কপি "
                   "করা লেখা বদলাবে না",
                   a.settings.get("status_bridge_enabled", True),
                   a.set_status_bridge)
        lay.addWidget(card)
        section(lay, "শেখা শব্দ", "আপনার বেশি লেখা শব্দ সাজেশনে সবার আগে আসে")
        card, c = make_card()
        self.learned = QListWidget()
        self.learned.setFixedHeight(230)
        c.addWidget(self.learned)
        self.learned_status = muted("")
        c.addWidget(self.learned_status)
        row = QHBoxLayout()
        row.addWidget(make_button("নির্বাচিত শব্দ মুছুন", self._delete_learned))
        row.addWidget(make_button("সব মুছুন", self._clear_learned))
        row.addStretch()
        c.addSpacing(6)
        c.addLayout(row)
        lay.addWidget(card)
        self.refresh_learned()

    def refresh_learned(self):
        self._learned_words = []
        self.learned.clear()
        for word, count in self.app.user_words.sorted_words():
            self._learned_words.append(word)
            self.learned.addItem(f"★ {word}   ·   {self.app.bn(count)} বার")
        n = len(self._learned_words)
        self.learned_status.setText(
            f"মোট {self.app.bn(n)}টি শেখা শব্দ" if n
            else "এখনো কোনো শব্দ শেখা হয়নি — লিখতে থাকলেই শিখবে।")

    def _delete_learned(self):
        row = self.learned.currentRow()
        if row >= 0 and self.app.user_words.delete(self._learned_words[row]):
            self.refresh_learned()

    def _clear_learned(self):
        if self._learned_words and self.app.ask(
                "সব শেখা শব্দ মুছে ফেলবেন? সাজেশন আবার অভিধান অনুযায়ী আসবে।"):
            self.app.user_words.clear()
            self.refresh_learned()

    # -- আমার নিজের সাজেশন (v2.1.0) ------------------------------------
    def _custom(self, lay):
        a = self.app
        section(lay, "আমার নিজের সাজেশন",
                "নাম লিখতে ধরলেই সাজেশন আসবে; বাছলে (Tab/ক্লিক) নামের "
                "আন্ডারে সেভ করা পুরো লেখাটা বসে যাবে")
        card, c = make_card()
        self.sw_custom = switch_row(
            c, "আমার নিজের সাজেশন চালু করুন",
            "চালু থাকলে অভিধানের সাজেশন বন্ধ থাকবে — পপআপে ১. ইংরেজি, "
            "২. লেখা শব্দ, তারপর আপনার সাজেশন। ↑↓ হাইলাইট, Tab/ক্লিকে "
            "পুরো লেখা বসবে, Enter সেন্ড।",
            a.settings.get("custom_suggestions_enabled", False),
            a.set_custom_mode)
        lay.addWidget(card)

        section(lay, "সেভ করা সাজেশন")
        card, c = make_card()
        self.custom_search = QLineEdit()
        self.custom_search.setPlaceholderText("নাম বা লেখা দিয়ে খুঁজুন…")
        self.custom_search.textChanged.connect(
            lambda _t: self.refresh_custom())
        c.addWidget(self.custom_search)
        self.custom_list = QListWidget()
        self.custom_list.setFixedHeight(190)
        self.custom_list.currentRowChanged.connect(self._custom_selected)
        c.addWidget(self.custom_list)
        self.custom_status = muted("")
        c.addWidget(self.custom_status)
        row = QHBoxLayout()
        row.addWidget(make_button("নতুন সাজেশন", self._custom_new, True))
        row.addWidget(make_button("নির্বাচিতটি মুছুন", self._custom_delete))
        row.addWidget(make_button("ইমপোর্ট", self._custom_import))
        row.addWidget(make_button("এক্সপোর্ট", a.export_custom))
        row.addStretch()
        c.addSpacing(6)
        c.addLayout(row)
        lay.addWidget(card)

        section(lay, "নাম ও সেভ করা লেখা")
        card, c = make_card()
        lab = QLabel("নাম (যা লিখলে সাজেশন আসবে)")
        lab.setStyleSheet("font-weight:700;")
        c.addWidget(lab)
        self.custom_name = QLineEdit()
        self.custom_name.setPlaceholderText("যেমন: দাম")
        c.addWidget(self.custom_name)
        lab = QLabel("সেভ করা লেখা (বাছলে হুবহু এটাই বসবে)")
        lab.setStyleSheet("font-weight:700;")
        c.addSpacing(6)
        c.addWidget(lab)
        self.custom_text = QPlainTextEdit()
        self.custom_text.setFixedHeight(150)
        self.custom_text.setPlaceholderText(
            "পুরো মেসেজটা এখানে লিখুন — একাধিক লাইনও চলবে।")
        c.addWidget(self.custom_text)
        row = QHBoxLayout()
        row.addWidget(make_button("সেভ করুন", self._custom_save, True))
        row.addStretch()
        c.addSpacing(6)
        c.addLayout(row)
        lay.addWidget(card)
        self._custom_rows = []
        self._custom_edit = None
        self.refresh_custom()

    def refresh_custom(self, select_index=None):
        store = self.app.custom_store
        self._custom_rows = store.search(self.custom_search.text())
        self.custom_list.blockSignals(True)
        self.custom_list.clear()
        for _i, entry in self._custom_rows:
            first = entry["text"].split("\n")[0]
            if len(first) > 52:
                first = first[:52] + "…"
            self.custom_list.addItem(f"{entry['name']}  —  {first}")
        self.custom_list.blockSignals(False)
        total = len(store.entries)
        shown = len(self._custom_rows)
        self.custom_status.setText(
            f"মোট {self.app.bn(total)}টি সাজেশন"
            + (f" · খোঁজায় {self.app.bn(shown)}টি" if shown != total else "")
            if total else
            "এখনো কোনো সাজেশন নেই — নিচে নাম ও লেখা দিয়ে সেভ করুন।")
        if select_index is not None:
            for row, (i, _e) in enumerate(self._custom_rows):
                if i == select_index:
                    self.custom_list.setCurrentRow(row)
                    return

    def _custom_selected(self, row):
        if 0 <= row < len(self._custom_rows):
            index, entry = self._custom_rows[row]
            self._custom_edit = index
            self.custom_name.setText(entry["name"])
            self.custom_text.setPlainText(entry["text"])

    def _custom_new(self):
        self._custom_edit = None
        self.custom_list.setCurrentRow(-1)
        self.custom_name.clear()
        self.custom_text.clear()
        self.custom_name.setFocus()

    def _custom_save(self):
        saved = self.app.custom_save(
            self._custom_edit, self.custom_name.text(),
            self.custom_text.toPlainText())
        if saved is not None:
            self._custom_edit = saved
            self.refresh_custom(select_index=saved)

    def _custom_delete(self):
        row = self.custom_list.currentRow()
        if 0 <= row < len(self._custom_rows):
            if self.app.custom_delete(self._custom_rows[row][0]):
                self._custom_new()
                self.refresh_custom()

    def _custom_import(self):
        if self.app.import_custom():
            self._custom_new()
            self.refresh_custom()

    def _voice(self, lay):
        a = self.app
        section(lay, "ভয়েস টাইপিং",
                "বাংলায় বললেই লেখা উঠবে · Ctrl+Alt+V বা টপ বারের মাইক বোতাম")
        card, c = make_card()
        switch_row(c, "ভয়েস টাইপিং", "ইংরেজি মোডেও ভয়েসে বাংলা লেখা উঠবে",
                   a.settings.get("voice_enabled", True), a.set_voice_enabled)
        self.voice_status = QLabel("")
        self.voice_status.setStyleSheet("font-weight:700;")
        c.addSpacing(6)
        c.addWidget(self.voice_status)
        self.voice_btns = QHBoxLayout()
        c.addLayout(self.voice_btns)
        self.voice_result = QLabel("")
        self.voice_result.setWordWrap(True)
        self.voice_result.setStyleSheet(f"background:{P['SOFT']};border-radius:8px;"
                                        "padding:8px 10px;")
        self.voice_result.hide()
        c.addWidget(self.voice_result)
        c.addWidget(muted(
            "গোপনীয়তা: অডিও আপনার PC-র বাইরে যায় না — মডেল ডাউনলোডের পর ভয়েস "
            "টাইপিং সম্পূর্ণ অফলাইন।\nকমান্ড: দাঁড়ি (।) · কমা (,) · প্রশ্ন চিহ্ন (?) "
            "· নতুন লাইন · নতুন অনুচ্ছেদ। Esc দিলে বাতিল।"))
        lay.addWidget(card)
        self.refresh_voice()

    def refresh_voice(self):
        a = self.app
        while self.voice_btns.count():
            item = self.voice_btns.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if a.voice_test_result:
            self.voice_result.setText(a.voice_test_result)
            self.voice_result.show()
        self.voice_btns.addWidget(make_button(
            "টেস্ট চলছে…" if a.voice_test_busy else "ভয়েস টেস্ট করুন",
            a.start_voice_self_test))
        if voice.model_ready():
            self.voice_status.setText("মডেল: প্রস্তুত ✓ (অফলাইনে চলবে)")
            self.voice_status.setStyleSheet(f"font-weight:700;color:{P['GREEN']};")
            self.voice_btns.addWidget(make_button(
                "মডেল মুছুন", lambda: (voice.delete_model(), self.refresh_voice())))
        else:
            mb = round(voice.MODEL_SIZE_BYTES / 1048576)
            self.voice_status.setText(f"মডেল: ডাউনলোড হয়নি (প্রথমবার প্রায় {mb} MB)")
            self.voice_status.setStyleSheet(
                f"font-weight:700;color:{P['AMBER_TEXT']};")
            self.voice_btns.addWidget(make_button(
                "মডেল ডাউনলোড করুন",
                lambda: a.start_voice_download(then_start=False), True))
        self.voice_btns.addStretch()

    def _about(self, lay):
        a = self.app
        section(lay, "সম্পর্কে")
        card, c = make_card()
        t = QLabel(APP_NAME_BN)
        t.setStyleSheet("font-size:16pt;font-weight:700;")
        c.addWidget(t)
        c.addWidget(muted(f"সংস্করণ v{APP_VERSION}", False))
        c.addSpacing(6)
        c.addWidget(dev_link())
        c.addSpacing(8)
        row = QHBoxLayout()
        row.addWidget(make_button("আপডেট চেক করুন",
                                  lambda: a.start_update_check(manual=True), True))
        row.addStretch()
        c.addLayout(row)
        lay.addWidget(card)
        section(lay, "টাইপিং নিয়ম")
        card, c = make_card()
        c.addWidget(muted(
            "বিজয় স্টাইলে ইউনিকোড বাংলা: ি/ে/ৈ কার শব্দের আগে লিখলেও অক্ষরের পরে "
            "বসে। যুক্তাক্ষরে g, র-ফলায় z, রেফে Shift+A। বিস্তারিত 'লেআউট চার্ট'-এ।"))
        lay.addWidget(card)


# ---------------------------------------------------------------------------
# Chart / converter / welcome / progress
# ---------------------------------------------------------------------------
class ChartWindow(BaseWindow):
    def __init__(self, app):
        super().__init__("chart", f"{APP_NAME_BN} — লেআউট চার্ট", (700, 680))
        from chart_text import CHART_TEXT
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(header("লেআউট চার্ট",
                             "বিজয় · প্রভাত · ফোনেটিক — কোন কিতে কোন অক্ষর", False))
        box = QPlainTextEdit(CHART_TEXT)
        box.setReadOnly(True)
        box.setLineWrapMode(QPlainTextEdit.NoWrap)
        f = ui_font(11, False, "Consolas")
        box.setFont(f)
        wrap = QVBoxLayout()
        wrap.setContentsMargins(22, 16, 22, 22)
        wrap.addWidget(box)
        lay.addLayout(wrap, 1)


class ConverterWindow(BaseWindow):
    def __init__(self, app):
        super().__init__("converter", f"{APP_NAME_BN} — কনভার্টার", (700, 700))
        from converter import bijoy_to_unicode, unicode_to_bijoy
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(header("কনভার্টার",
                             "ইউনিকোড বাংলা ↔ বিজয় ANSI (SutonnyMJ)", False))
        body = QVBoxLayout()
        body.setContentsMargins(22, 4, 22, 20)
        lay.addLayout(body, 1)
        section(body, "ইউনিকোড বাংলা")
        uni = QPlainTextEdit()
        uni.setFont(ui_font(13))
        uni.setFixedHeight(130)
        body.addWidget(uni)
        section(body, "বিজয় ANSI (SutonnyMJ)")
        ansi = QPlainTextEdit()
        ansi.setFont(ui_font(15, False, "SutonnyMJ"))
        ansi.setFixedHeight(130)
        body.addWidget(ansi)

        def to_ansi():
            ansi.setPlainText(unicode_to_bijoy(uni.toPlainText()))

        def to_uni():
            uni.setPlainText(bijoy_to_unicode(ansi.toPlainText()))

        def copy(box):
            from PySide6.QtWidgets import QApplication
            text = box.toPlainText()
            clipboard_guard.note_own_write(text)   # v2.1.8 gate
            QApplication.clipboard().setText(text)

        row = QHBoxLayout()
        row.addWidget(make_button("ইউনিকোড → বিজয় ANSI", to_ansi, True))
        row.addWidget(make_button("বিজয় ANSI → ইউনিকোড", to_uni, True))
        row.addWidget(make_button("ANSI কপি", lambda: copy(ansi)))
        row.addWidget(make_button("ইউনিকোড কপি", lambda: copy(uni)))
        body.addSpacing(10)
        body.addLayout(row)
        warn, w = make_card("warn")
        t = QLabel(K.ANSI_FONT_NOTE)
        t.setObjectName("warnText")
        t.setWordWrap(True)
        w.addWidget(t)
        body.addSpacing(12)
        body.addWidget(warn)
        body.addStretch()


class WelcomeWindow(BaseWindow):
    def __init__(self, app):
        super().__init__("welcome", f"{APP_NAME_BN} — স্বাগতম", (580, 640))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(header(f"{APP_NAME_BN}-তে স্বাগতম",
                             "বাংলা টাইপিং এখন আরও সহজ — ৩ ধাপে শুরু করুন", False))
        body = QVBoxLayout()
        body.setContentsMargins(26, 14, 26, 20)
        lay.addLayout(body, 1)
        steps = (
            ("F12", "বাংলা ↔ ইংরেজি বদলান",
             "যেকোনো অ্যাপে F12 চাপলেই বাংলা আর ইংরেজির মধ্যে বদলে যাবে। "
             "উপরের ছোট বারেও মোড দেখা যাবে।"),
            ("ক", "পছন্দের মোড বাছুন",
             "বিজয় ইউনিকোড, বিজয় ANSI আর ইংরেজি মূল মোড। প্রভাত ও ফোনেটিক "
             "সেটিংস থেকে চালু করা যায়। টুলবারে ডান-ক্লিক করলেই সব অপশন পাবেন।"),
            ("◉", "বললেই লেখা উঠবে",
             "Ctrl+Alt+V চেপে বাংলায় বলুন — ইন্টারনেট ছাড়াই লেখা উঠবে, "
             "অডিও আপনার PC-র বাইরে যাবে না।"))
        for glyph, title, desc in steps:
            card, c = make_card()
            h = QHBoxLayout()
            tile = QLabel(glyph)
            tile.setFixedSize(42, 42)
            tile.setAlignment(Qt.AlignCenter)
            tile.setStyleSheet(f"background:{P['GREEN']};color:white;"
                               "border-radius:11px;font-weight:700;font-size:12pt;")
            h.addWidget(tile, 0, Qt.AlignTop)
            v = QVBoxLayout()
            tl = QLabel(title)
            tl.setStyleSheet("font-weight:700;")
            v.addWidget(tl)
            v.addWidget(muted(desc))
            h.addSpacing(8)
            h.addLayout(v, 1)
            c.addLayout(h)
            body.addWidget(card)
        body.addStretch()
        self.again = QCheckBox("আর দেখাবেন না")
        self.again.setChecked(True)
        row = QHBoxLayout()
        row.addWidget(self.again)
        row.addStretch()
        row.addWidget(make_button("শুরু করুন", self.close, True))
        body.addLayout(row)
        body.addWidget(dev_link(), 0, Qt.AlignHCenter)
        self._app = app

    def closeEvent(self, e):
        if self.again.isChecked():
            self._app.set_flag("welcome_seen", True)
        super().closeEvent(e)


class ProgressDialog(QDialog):
    def __init__(self, text):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint
                         | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
        self.setWindowTitle(APP_NAME_BN)
        self.setObjectName("win")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 20)
        t = QLabel(text)
        t.setStyleSheet("font-weight:700;")
        lay.addWidget(t)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFixedWidth(320)
        lay.addWidget(self.bar)
        self.pct = muted("0%", False)
        lay.addWidget(self.pct)

    def set_percent(self, p):
        self.bar.setValue(int(p))
        self.pct.setText(f"{int(p)}%")

    def reject(self):          # not closable while downloading
        pass

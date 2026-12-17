"""Kolom Keyboard v2 - Qt widgets (no business logic).

Smoothness rules used everywhere here:
  * windows are created once and only updated in place (never rebuilt
    while typing);
  * all drawing is anti-aliased, shadows are real soft shadows;
  * animations are short (80-140 ms) and only run on show / selection
    change, so an idle keyboard costs ~0 CPU.
"""

import polish
from PySide6.QtCore import (QEasingCurve, QPointF, QRectF, QSize, Qt,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QPainter, QPainterPath,
                           QPen)
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton,
                               QToolButton, QWidget)

import winutil

FONT_PREFERENCE = ("Hind Siliguri", "Nirmala UI", "Segoe UI")
ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")

# ---------------------------------------------------------------------------
# Theme tokens
# ---------------------------------------------------------------------------
P = {}              # name -> hex string (current palette)
THEME = "light"


def set_theme(name):
    global THEME
    P.clear()
    P.update(polish.theme_palette(name))
    THEME = name if name in polish.THEMES else "light"
    P["ACCENT"] = P["GREEN"]


def C(name, alpha=None):
    col = QColor(P[name])
    if alpha is not None:
        col.setAlpha(alpha)
    return col


def lerp(c1, c2, t):
    a, b = QColor(c1), QColor(c2)
    return QColor(int(a.red() + (b.red() - a.red()) * t),
                  int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t))


set_theme("light")

_families = {}


def font_family():
    if "ui" not in _families:
        have = set(QFontDatabase.families())
        _families["ui"] = next((f for f in FONT_PREFERENCE if f in have),
                               "Segoe UI")
    return _families["ui"]


def icon_family():
    if "icon" not in _families:
        have = set(QFontDatabase.families())
        _families["icon"] = next((f for f in ICON_FONTS if f in have), "")
    return _families["icon"]


def ui_font(size, bold=False, family=None):
    f = QFont(family or font_family())
    f.setPointSizeF(size)
    f.setBold(bool(bold))
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def draw_card(p, rect, radius, fill=None, border=None, shadow=True,
              shadow_strength=1.0):
    """Soft shadow + rounded card, anti-aliased."""
    p.setRenderHint(QPainter.Antialiasing, True)
    if shadow:
        dark = THEME == "dark"
        base = 70 if dark else 34
        for i in range(10, 0, -1):
            a = int(base * shadow_strength * (1 - i / 11.0) ** 2 / 2.2)
            col = QColor(0, 0, 0, a) if dark else QColor(40, 30, 10, a)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(rect.adjusted(-i * 0.9, -i * 0.5 + 3,
                                            i * 0.9, i * 1.3 + 3),
                              radius + i * 0.9, radius + i * 0.9)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.fillPath(path, fill or C("CARD"))
    pen = QPen(border or C("BORDER"))
    pen.setWidthF(1.0)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def floating_flags():
    return (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)


class FloatingWidget(QWidget):
    """Base: translucent, always-on-top, never takes focus."""

    def __init__(self):
        super().__init__(None, floating_flags())
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._noact = False

    def _ensure_native(self):
        if not self._noact:
            winutil.make_no_activate(self.winId())
            self._noact = True

    def show_inactive(self):
        self._ensure_native()
        self.show()

    def phys_rect(self, inset=0):
        """(x1, y1, x2, y2) of the visible card in physical pixels."""
        if not self.isVisible():
            return None
        dpr = self.devicePixelRatioF()
        g = self.frameGeometry()
        i = int(inset * dpr)
        return (int(g.x() * dpr) + i, int(g.y() * dpr) + i,
                int((g.x() + g.width()) * dpr) - i,
                int((g.y() + g.height()) * dpr) - i)


# ---------------------------------------------------------------------------
# Suggestion popup
# ---------------------------------------------------------------------------
class SuggestionPopup(FloatingWidget):
    accepted = Signal(int)

    MARGIN = 14
    CARD_W = 272
    ROW_H = 30
    PAD = 6
    FOOT_H = 28
    FOOT = "↑↓ বাছাই  ·  Tab বসান  ·  Esc ফেরত"

    def __init__(self):
        super().__init__()
        self.words = []
        self.active = 0
        self.learned = set()
        self.ansi = False
        self._hl = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(110)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_hl)
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(90)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(lambda v: self.setWindowOpacity(v))

    # geometry ---------------------------------------------------------
    def card_height(self):
        return self.PAD * 2 + self.ROW_H * len(self.words) + self.FOOT_H

    def total_size(self):
        m = self.MARGIN * 2
        return self.CARD_W + m, self.card_height() + m

    def set_content(self, words, active, learned=(), ansi=False):
        # Smoothness (v2.1.3): identical content = no redraw,
        # no animation restart, however fast the typing is.
        if (list(words) == self.words and ansi == self.ansi
                and set(learned) == self.learned
                and self.active == max(0, min(active, len(words) - 1))
                and self.isVisible()):
            return
        count_changed = len(words) != len(self.words)
        self.words = list(words)
        self.learned = set(learned)
        self.ansi = ansi
        w, h = self.total_size()
        if self.size() != QSize(w, h):
            self.setFixedSize(w, h)
        old = self.active
        self.active = max(0, min(active, len(words) - 1))
        target = float(self.active)
        if not self.isVisible() or count_changed or old == self.active:
            self._anim.stop()
            self._hl = target
        else:
            self._anim.stop()
            self._anim.setStartValue(self._hl)
            self._anim.setEndValue(target)
            self._anim.start()
        self.update()

    def _on_hl(self, value):
        self._hl = float(value)
        self.update()

    def fade_in(self):
        self.setWindowOpacity(0.0)
        self._fade.stop()
        self._fade.start()

    # painting ---------------------------------------------------------
    def paintEvent(self, _event):
        p = QPainter(self)
        m = self.MARGIN
        card = QRectF(m, m, self.CARD_W, self.card_height())
        draw_card(p, card, 13)
        p.setRenderHint(QPainter.Antialiasing, True)
        top = card.top() + self.PAD
        if self.words:
            hy = top + self._hl * self.ROW_H
            hl = QRectF(card.left() + 6, hy + 1, card.width() - 12,
                        self.ROW_H - 2)
            path = QPainterPath()
            path.addRoundedRect(hl, 8, 8)
            p.fillPath(path, C("SOFT"))
            bar = QPainterPath()
            bar.addRoundedRect(QRectF(hl.left(), hl.top() + 7, 3,
                                      hl.height() - 14), 1.5, 1.5)
            p.fillPath(bar, C("GREEN"))
        for i, word in enumerate(self.words):
            r = QRectF(card.left() + 20, top + i * self.ROW_H,
                       card.width() - 52, self.ROW_H)
            raw = i == 0
            if self.ansi and i > 0:
                p.setFont(ui_font(12, i == self.active, "SutonnyMJ"))
            elif raw:
                p.setFont(ui_font(10.5))
            else:
                p.setFont(ui_font(11.5, i == self.active))
            p.setPen(C("MUTED") if raw else C("INK"))
            # Long custom-suggestion names elide instead of
            # spilling out of the card.
            shown = p.fontMetrics().elidedText(
                word, Qt.ElideRight, int(r.width()))
            p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, shown)
            if i in self.learned:
                p.setFont(ui_font(8.5, True, "Segoe UI Symbol"))
                p.setPen(C("GREEN"))
                p.drawText(QRectF(card.right() - 32, r.top(), 20, r.height()),
                           Qt.AlignVCenter | Qt.AlignRight, "★")
        fy = top + len(self.words) * self.ROW_H + 2
        p.setPen(QPen(C("BORDER"), 1))
        p.drawLine(QPointF(card.left() + 12, fy), QPointF(card.right() - 12, fy))
        p.setFont(ui_font(8))
        p.setPen(C("MUTED"))
        p.drawText(QRectF(card.left() + 14, fy, card.width() - 28,
                          self.FOOT_H - 2), Qt.AlignVCenter | Qt.AlignLeft,
                   self.FOOT)

    def mousePressEvent(self, event):
        m = self.MARGIN
        y = event.position().y() - m - self.PAD
        idx = int(y // self.ROW_H)
        if 0 <= idx < len(self.words) and event.button() == Qt.LeftButton:
            self.accepted.emit(idx)

    def card_inset(self):
        return self.MARGIN


# ---------------------------------------------------------------------------
# Generic menu popup (mode dropdown + context menu)
# ---------------------------------------------------------------------------
class MenuPopup(FloatingWidget):
    MARGIN = 14
    WIDTH = 236
    H = {"item": 34, "sep": 11, "label": 26, "footer": 28}

    def __init__(self):
        super().__init__()
        self.rows = []
        self.hover = -1
        self.setMouseTracking(True)

    def set_rows(self, rows):
        """rows: dicts {kind, text, glyph, color, cb, checked, danger}."""
        self.rows = rows
        self.hover = -1
        h = 8 + sum(self.H[r["kind"]] for r in rows)
        self.setFixedSize(self.WIDTH + self.MARGIN * 2, h + self.MARGIN * 2)
        self.update()

    def _row_at(self, y):
        top = self.MARGIN + 4
        for i, r in enumerate(self.rows):
            h = self.H[r["kind"]]
            if top <= y < top + h:
                return i
            top += h
        return -1

    def paintEvent(self, _e):
        p = QPainter(self)
        m = self.MARGIN
        card = QRectF(m, m, self.WIDTH, self.height() - 2 * m)
        draw_card(p, card, 14)
        y = card.top() + 4
        for i, r in enumerate(self.rows):
            kind = r["kind"]
            h = self.H[kind]
            rect = QRectF(card.left() + 6, y, card.width() - 12, h)
            if kind == "sep":
                p.setPen(QPen(C("BORDER"), 1))
                p.drawLine(QPointF(rect.left() + 6, y + h / 2),
                           QPointF(rect.right() - 6, y + h / 2))
            elif kind in ("label", "footer"):
                p.setPen(C("MUTED"))
                p.setFont(ui_font(8, kind == "label"))
                p.drawText(rect.adjusted(8, 0, 0, 0),
                           Qt.AlignVCenter | Qt.AlignLeft, r["text"])
            else:
                if i == self.hover or r.get("checked"):
                    path = QPainterPath()
                    path.addRoundedRect(rect, 8, 8)
                    p.fillPath(path, C("SOFT_HOVER") if i == self.hover
                               else C("SOFT"))
                col = C("RED") if r.get("danger") else C("INK")
                if r.get("color"):
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(r["color"]))
                    p.drawEllipse(QPointF(rect.left() + 16, y + h / 2), 4.5, 4.5)
                elif r.get("glyph"):
                    p.setPen(C("MUTED") if not r.get("danger") else col)
                    p.setFont(ui_font(10, False, "Segoe UI Symbol"))
                    p.drawText(QRectF(rect.left() + 6, y, 22, h),
                               Qt.AlignCenter, r["glyph"])
                p.setPen(col)
                p.setFont(ui_font(10.5, bool(r.get("checked"))))
                p.drawText(rect.adjusted(34, 0, -30, 0),
                           Qt.AlignVCenter | Qt.AlignLeft, r["text"])
                if r.get("checked"):
                    p.setPen(C("GREEN"))
                    p.setFont(ui_font(10.5, True, "Segoe UI Symbol"))
                    p.drawText(rect.adjusted(0, 0, -12, 0),
                               Qt.AlignVCenter | Qt.AlignRight, "✓")
            y += h

    def mouseMoveEvent(self, e):
        i = self._row_at(e.position().y())
        if i >= 0 and self.rows[i]["kind"] != "item":
            i = -1
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, _e):
        self.hover = -1
        self.update()

    def mousePressEvent(self, e):
        i = self._row_at(e.position().y())
        if i >= 0 and self.rows[i]["kind"] == "item" \
                and e.button() == Qt.LeftButton:
            cb = self.rows[i].get("cb")
            self.hide()
            if cb:
                cb()


# ---------------------------------------------------------------------------
# Top bar
# ---------------------------------------------------------------------------
class TopBar(FloatingWidget):
    dropdown = Signal()       # small tray/list icon -> mode list
    cycle_mode = Signal()     # mode label click -> next mode (v2.1.2)
    action = Signal(str)          # converter / chart / settings / voice / hide
    context = Signal(object)      # global QPoint
    moved = Signal()
    toggle_mini = Signal()

    MARGIN = 10
    BAR_H = 34

    def __init__(self, mini=False):
        super().__init__()
        self.mini = mini
        self._drag = None
        self._flash = 0.0
        self._chip_color = QColor(P["GREEN"])
        self._recording = False
        self._flash_anim = QVariantAnimation(self)
        self._flash_anim.setDuration(420)
        self._flash_anim.setStartValue(1.0)
        self._flash_anim.setEndValue(0.0)
        self._flash_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._flash_anim.valueChanged.connect(self._on_flash)

        lay = QHBoxLayout(self)
        m = self.MARGIN
        lay.setContentsMargins(m + 5, m + 3, m + 6, m + 3)
        lay.setSpacing(2)
        self.chip = QLabel("ক")
        self.chip.setFixedSize(26, 26)
        self.chip.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.chip)
        self.mode_btn = QPushButton("")
        self.mode_btn.setFlat(True)
        self.mode_btn.setCursor(Qt.PointingHandCursor)
        self.mode_btn.setFocusPolicy(Qt.NoFocus)
        self.mode_btn.setToolTip("ক্লিক করলে পরের মোড")
        # Click (not drag) on the mode label cycles to the next
        # mode; dragging from it still moves the bar -- handled
        # in eventFilter below, so no clicked() connection here.
        lay.addSpacing(2)
        lay.addWidget(self.mode_btn)
        # Small tray-like list icon: opens the mode dropdown
        # (all enabled modes, current ticked).
        self.tray_btn = QToolButton()
        self.tray_btn.setText("\uE8FD" if icon_family() else "▾")
        self.tray_btn.setToolTip("মোড বাছাই")
        self.tray_btn.setCursor(Qt.PointingHandCursor)
        self.tray_btn.setFocusPolicy(Qt.NoFocus)
        self.tray_btn.setFixedSize(22, 28)
        lay.addWidget(self.tray_btn)
        self._press = None        # (widget, global pos, bar pos)
        self._press_dragged = False
        self.mode_btn.installEventFilter(self)
        self.tray_btn.installEventFilter(self)
        self.keycap = QLabel("F12")
        self.keycap.setAlignment(Qt.AlignCenter)
        lay.addSpacing(4)
        lay.addWidget(self.keycap)
        self.extras = [self.keycap]
        icons = icon_family()
        specs = (("voice", "\uE720" if icons else "◉", "ভয়েস টাইপিং"),
                 ("converter", "\uE8AB" if icons else "⇄", "কনভার্টার"),
                 ("chart", "\uE765" if icons else "⌨", "লেআউট চার্ট"),
                 ("settings", "\uE713" if icons else "⚙", "সেটিংস"),
                 ("hide", "\uE921" if icons else "—", "লুকাও"))
        self.buttons = {}
        lay.addSpacing(6)
        for name, glyph, tip in specs:
            b = QToolButton()
            b.setText(glyph)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(28, 28)
            b.clicked.connect((lambda n: lambda: self.action.emit(n))(name))
            lay.addWidget(b)
            self.buttons[name] = b
            self.extras.append(b)
        self.restyle()
        self.apply_mini(mini)

    # style ------------------------------------------------------------
    def restyle(self):
        fam = font_family()
        icons = icon_family()
        self.setStyleSheet(f"""
            QLabel {{ background: transparent; }}
            QPushButton {{ border: none; background: transparent;
                color: {P['INK']}; padding: 4px 8px; border-radius: 9px;
                font-family: '{fam}'; font-weight: 700; font-size: 10pt; }}
            QPushButton:hover {{ background: {P['BAR_HOVER']}; }}
            QToolButton {{ border: none; background: transparent;
                color: {P['BAR_MUTED']}; border-radius: 9px;
                font-family: '{icons or 'Segoe UI Symbol'}'; font-size: 11pt; }}
            QToolButton:hover {{ background: {P['BAR_HOVER']}; color: {P['INK']}; }}
            QToolTip {{ background: {P['CARD']}; color: {P['INK']};
                border: 1px solid {P['BORDER']}; padding: 4px 8px; }}
        """)
        self.keycap.setStyleSheet(
            f"background:{P['KEYCAP_BG']}; color:{P['BAR_MUTED']};"
            f"border:1px solid {P['KEYCAP_BORDER']}; border-radius:6px;"
            "font-family:Consolas; font-size:8pt; font-weight:700;"
            "padding: 1px 6px;")
        self._style_chip()
        self._style_mic()

    def _style_chip(self):
        self.chip.setStyleSheet(
            f"background:{self._chip_color.name()}; color:white;"
            f"border-radius:13px; font-family:'{font_family()}';"
            "font-weight:700; font-size:11pt;")

    def _style_mic(self):
        b = self.buttons["voice"]
        if self._recording:
            b.setStyleSheet(f"QToolButton{{background:{P['RED']};"
                            "color:white;border-radius:9px;}}")
        else:
            b.setStyleSheet("")

    # state ------------------------------------------------------------
    def set_mode(self, label, color_hex, letter):
        self._chip_color = QColor(color_hex)
        self.chip.setText(letter)
        self._style_chip()
        self.mode_btn.setText(label)
        self.adjustSize()

    def set_recording(self, on):
        self._recording = bool(on)
        self._style_mic()

    def apply_mini(self, mini):
        self.mini = bool(mini)
        for w in self.extras:
            w.setVisible(not self.mini)
        self.adjustSize()

    def flash(self):
        self._flash_anim.stop()
        self._flash_anim.start()

    def _on_flash(self, v):
        self._flash = float(v)
        self.update()

    # painting ---------------------------------------------------------
    def paintEvent(self, _e):
        p = QPainter(self)
        m = self.MARGIN
        rect = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        fill = lerp(P["BAR_BG"], P["SOFT_HOVER"], self._flash * 0.9)
        draw_card(p, rect, rect.height() / 2, fill=fill,
                  border=C("BAR_BORDER"), shadow_strength=0.9)

    # drag / menus -----------------------------------------------------
    def eventFilter(self, obj, event):
        # Mode label / tray icon: a plain click acts (cycle /
        # dropdown); press-and-move drags the whole bar instead,
        # so the bar stays draggable from anywhere (v2.1.2).
        from PySide6.QtCore import QEvent
        if obj in (getattr(self, "mode_btn", None),
                   getattr(self, "tray_btn", None)):
            if event.type() == QEvent.MouseButtonPress \
                    and event.button() == Qt.LeftButton:
                self._press = (obj,
                               event.globalPosition().toPoint(),
                               self.pos())
                self._press_dragged = False
                return True
            if event.type() == QEvent.MouseMove and self._press:
                delta = event.globalPosition().toPoint() - self._press[1]
                if self._press_dragged or delta.manhattanLength() > 4:
                    self._press_dragged = True
                    self.move(self._press[2] + delta)
                return True
            if event.type() == QEvent.MouseButtonRelease \
                    and event.button() == Qt.LeftButton and self._press:
                obj0, _pos, _bar = self._press
                dragged = self._press_dragged
                self._press = None
                self._press_dragged = False
                if dragged:
                    self.moved.emit()
                elif obj0 is self.mode_btn:
                    self.cycle_mode.emit()
                else:
                    self.dropdown.emit()
                return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos()
        elif e.button() == Qt.RightButton:
            self.context.emit(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self.moved.emit()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.toggle_mini.emit()


# ---------------------------------------------------------------------------
# Small floating pills: mode indicator + voice
# ---------------------------------------------------------------------------
class IndicatorPill(FloatingWidget):
    MARGIN = 12

    def __init__(self):
        super().__init__()
        self.text = ""
        self.color = QColor("#1FA37A")
        self.setFixedSize(190, 62)
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(160)
        self._fade.valueChanged.connect(lambda v: self.setWindowOpacity(v))

    def set_mode(self, text, color_hex):
        self.text = text
        self.color = QColor(color_hex)
        fm = ui_font(11, True)
        from PySide6.QtGui import QFontMetrics
        w = QFontMetrics(fm).horizontalAdvance(text) + 80
        self.setFixedSize(max(150, w), 62)
        self.update()

    def pop(self):
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def fade_out(self):
        self._fade.stop()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._after_fade, Qt.UniqueConnection)
        self._fade.start()

    def _after_fade(self):
        if self.windowOpacity() <= 0.01:
            self.hide()

    def paintEvent(self, _e):
        p = QPainter(self)
        m = self.MARGIN
        rect = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        draw_card(p, rect, rect.height() / 2, fill=QColor("#14201B"),
                  border=QColor("#2E4238"))
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(QPointF(rect.left() + 20, rect.center().y()), 5, 5)
        p.setPen(QColor("white"))
        p.setFont(ui_font(11, True))
        p.drawText(rect.adjusted(38, 0, -14, 0),
                   Qt.AlignVCenter | Qt.AlignLeft, self.text)


class VoicePill(FloatingWidget):
    stop_clicked = Signal()
    MARGIN = 14
    CARD_W = 440

    def __init__(self):
        super().__init__()
        self.partial = ""
        self.elapsed = 0
        self.level = 0.0
        self.pulse = True
        self._stop_rect = QRectF()
        self.setFixedSize(self.CARD_W + 28, 150)

    def set_partial(self, text):
        self.partial = text or "…"
        self.update()

    def set_status(self, elapsed, level, pulse):
        self.elapsed, self.level, self.pulse = elapsed, level, pulse
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        m = self.MARGIN
        card = QRectF(m, m, self.CARD_W, self.height() - 2 * m)
        draw_card(p, card, 14)
        p.setRenderHint(QPainter.Antialiasing, True)
        cy = card.top() + 26
        p.setPen(Qt.NoPen)
        p.setBrush(C("RED") if self.pulse else QColor("#FCA5A5"))
        p.drawEllipse(QPointF(card.left() + 22, cy), 5.5, 5.5)
        p.setPen(C("INK"))
        p.setFont(ui_font(10.5, True))
        p.drawText(QRectF(card.left() + 38, cy - 12, 190, 24),
                   Qt.AlignVCenter, "শুনছি… বাংলায় বলুন")
        p.setPen(C("MUTED"))
        p.setFont(ui_font(9, True, "Consolas"))
        p.drawText(QRectF(card.left() + 232, cy - 12, 50, 24), Qt.AlignVCenter,
                   f"{self.elapsed // 60}:{self.elapsed % 60:02d}")
        for i in range(5):
            on = self.level * 5 > i
            h = 4 + i * 3 if on else 3
            p.setPen(Qt.NoPen)
            p.setBrush(C("GREEN") if on else C("BORDER"))
            p.drawRoundedRect(QRectF(card.left() + 290 + i * 8, cy + 7 - h,
                                     5, h), 2, 2)
        self._stop_rect = QRectF(card.right() - 92, cy - 14, 80, 28)
        p.setBrush(C("RED"))
        p.drawRoundedRect(self._stop_rect, 14, 14)
        p.setPen(QColor("white"))
        p.setFont(ui_font(9.5, True))
        p.drawText(self._stop_rect, Qt.AlignCenter, "■ থামান")
        box = QRectF(card.left() + 12, cy + 24, card.width() - 24, 46)
        path = QPainterPath()
        path.addRoundedRect(box, 9, 9)
        p.fillPath(path, C("SOFT"))
        p.setPen(C("GREEN"))
        p.setFont(ui_font(12))
        p.drawText(box.adjusted(10, 0, -10, 0), Qt.AlignVCenter | Qt.TextWordWrap,
                   self.partial)
        p.setPen(C("MUTED"))
        p.setFont(ui_font(8))
        p.drawText(QRectF(card.left() + 14, box.bottom() + 4, card.width() - 28,
                          card.bottom() - box.bottom() - 6),
                   Qt.AlignVCenter,
                   "দাঁড়ি · কমা · প্রশ্ন চিহ্ন · নতুন লাইন বললেই যতিচিহ্ন "
                   "বসবে · Esc বাতিল")

    def mousePressEvent(self, e):
        if self._stop_rect.contains(e.position()):
            self.stop_clicked.emit()


class PhoneCopiedPopup(FloatingWidget):
    """v2.1.6: screenshot copied -> number auto-copied -> this
    card confirms it.  Design B সাদা খাতা: warm paper card,
    deep-green phone medallion, red dot, big number.
    v2.1.7: an order ID row under the number (click copies the
    order ID, card stays), and a text-copy variant whose title
    says the status search is running (clipboard untouched).
    Click elsewhere dismisses; never steals focus."""
    clicked = Signal()
    order_clicked = Signal(str)
    MARGIN = 14
    W, H = 336, 104
    H_ORDER = 134

    def __init__(self):
        super().__init__()
        self.phone = ""
        self.order_id = None
        self.source = "image"
        self._order_copied = False
        self._order_rect = QRectF()
        self._rect = QRectF()
        self.setFixedSize(self.W + 2 * self.MARGIN,
                          self.H + 2 * self.MARGIN)
        self.setCursor(Qt.PointingHandCursor)
        self._rise = QVariantAnimation(self)
        self._rise.setDuration(170)
        self._rise.setEasingCurve(QEasingCurve.OutCubic)
        self._rise.valueChanged.connect(self._on_rise)
        self._target_y = 0

    def set_phone(self, phone, order_id=None, source="image"):
        self.phone = phone or ""
        self.order_id = order_id or None
        self.source = source
        self._order_copied = False
        height = self.H_ORDER if self.order_id else self.H
        self.setFixedSize(self.W + 2 * self.MARGIN,
                          height + 2 * self.MARGIN)
        self.update()

    def mark_order_copied(self):
        self._order_copied = True
        self.update()

    # slide/fade-in -------------------------------------------------
    def show_at(self, x, y):
        self._target_y = y
        self.move(x, y + 14)
        self.setWindowOpacity(0.0)
        self.show_inactive()
        self.raise_()
        self._rise.stop()
        self._rise.setStartValue(0.0)
        self._rise.setEndValue(1.0)
        self._rise.start()

    def _on_rise(self, t):
        self.setWindowOpacity(float(t))
        self.move(self.x(), int(self._target_y + 14 * (1 - t)))

    def paintEvent(self, _e):
        import phone_ocr
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        m = self.MARGIN
        height = self.H_ORDER if self.order_id else self.H
        rect = QRectF(m, m, self.W, height)
        self._rect = rect
        draw_card(p, rect, 18, fill=C("BG"), border=C("BORDER"),
                  shadow_strength=1.4)
        # green phone medallion + red dot (Design B); centred on
        # the phone block, not the taller order-ID card
        cx, cy, r = rect.left() + 40, rect.top() + self.H / 2, 24
        p.setPen(Qt.NoPen)
        p.setBrush(C("GREEN"))
        p.drawEllipse(QPointF(cx, cy), r, r)
        p.setPen(QColor("white"))
        p.setFont(ui_font(17, True))
        p.drawText(QRectF(cx - r, cy - r - 1, 2 * r, 2 * r),
                   Qt.AlignCenter, "☎")
        p.setPen(Qt.NoPen)
        p.setBrush(C("RED"))
        p.drawEllipse(QPointF(cx + r - 3, cy - r + 3), 5, 5)
        # texts
        title, number, order_line, subtitle = phone_ocr.popup_lines(
            self.phone, self.order_id, self.source)
        tx = rect.left() + 80
        tw = rect.right() - tx - 16
        p.setPen(C("GREEN_DARK"))
        # the text-copy title is long; shrink to fit one line
        p.setFont(ui_font(12.5 if len(title) <= 22 else 11, True))
        p.drawText(QRectF(tx, rect.top() + 12, tw, 24),
                   Qt.AlignVCenter, title)
        p.setPen(C("INK"))
        num_font = ui_font(19, True)
        num_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        p.setFont(num_font)
        p.drawText(QRectF(tx, rect.top() + 36, tw, 32),
                   Qt.AlignVCenter, number)
        p.setPen(C("MUTED"))
        p.setFont(ui_font(9.5))
        p.drawText(QRectF(tx, rect.top() + 70, tw, 20),
                   Qt.AlignVCenter, subtitle)
        # order ID row (v2.1.7): click copies it, card stays
        self._order_rect = QRectF()
        if order_line:
            row = QRectF(rect.left() + 16, rect.top() + 96,
                         rect.width() - 32, 28)
            self._order_rect = row
            p.setPen(Qt.NoPen)
            p.setBrush(C("SOFT"))
            p.drawRoundedRect(row, 9, 9)
            p.setPen(C("GREEN_DARK") if self._order_copied
                     else C("INK"))
            p.setFont(ui_font(10.5, True))
            label = ("✓ অর্ডার আইডি কপি হয়েছে: " + self.order_id
                     if self._order_copied else order_line)
            p.drawText(row.adjusted(12, 0, -8, 0),
                       Qt.AlignVCenter, label)

    def mousePressEvent(self, e):
        if self.order_id and self._order_rect.contains(e.position()):
            self.order_clicked.emit(self.order_id)
            return
        self.clicked.emit()


# Back-compat alias (v2.1.4/2.1.5 name).
PhoneCopyButton = PhoneCopiedPopup

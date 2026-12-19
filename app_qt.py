"""Kolom Keyboard v2 - Qt application.

Same engine, hook, voice and updater as before; only the UI layer is new:
  * no polling - hook/tray/voice threads wake the UI with a Qt signal,
    so an idle keyboard uses ~0 % CPU;
  * suggestion popup is a native-quality translucent window placed at the
    real caret (classic caret -> MSAA caret -> mouse pointer), anchored at
    the word start so it never chases letters;
  * Per-Monitor DPI aware (Qt6), all hook / caret coordinates are physical.
"""

import json
import os
import subprocess
import sys
import threading
import time
import webbrowser

import clipboard_guard
<<<<<<< HEAD
=======
import clip_search
>>>>>>> 1726847 (picture)
import custom
import phone_ocr
import polish
import status_bridge
import updater
import voice
import winutil
import caret
import qt_ui
import ui_consts as K
from controller import KeyboardController, MAIN_MODES
from engine import MODES, MODE_LABELS_BN, MODE_LETTERS
from suggestions import SuggestionEngine, UserWords, load_words
from version import (APP_NAME_BN, APP_VERSION, DEVELOPER_NAME, DEVELOPER_URL,
                     GITHUB_REPO)
from app import (autostart_enabled, detailed_error, load_settings,
                 log_app_error, save_settings, set_autostart, settings_path,
                 tray_image)

from PySide6.QtCore import (QBuffer, QIODevice, QObject, QPoint, QTimer,
                            Qt, Signal)
from PySide6.QtGui import QCursor, QFontDatabase, QIcon
from PySide6.QtWidgets import (QApplication, QFileDialog, QMessageBox)

import qt_windows as W


def _base_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


class Bridge(QObject):
    """Thread-safe doorway into the UI thread (queued signal)."""
    event = Signal(str, object)


class Sink:
    """Drop-in for the old queue.Queue: .put((kind, payload))."""

    def __init__(self, bridge):
        self._b = bridge

    def put(self, item):
        self._b.event.emit(item[0], item[1])


class KolomQtApp(QObject):
    def __init__(self, qapp):
        super().__init__()
        self.qapp = qapp
        self._load_fonts()
        self.settings = load_settings()
        qt_ui.set_theme(self.settings.get("theme", "light"))
        qapp.setStyleSheet(W.app_stylesheet())
        self.per_app = polish.PerAppMemory(
            self.settings.get("per_app_modes") or {})
        self._foreground_exe = ""
        self._last_app_exe = ""
        self._updating = False
        self._crash_restarts = [
            float(t) for t in os.environ.get("KOLOM_RESTART_HISTORY", "").split(",")
            if t.strip().replace(".", "", 1).isdigit()]
        self.user_words = UserWords.load(os.path.join(
            os.path.dirname(settings_path()), "user_words.json"))
        self.user_words.deferred_save = True
        self.suggester = SuggestionEngine(
            load_words(), user_counts=self.user_words.counts)
        # আমার নিজের সাজেশন (v2.1.0): first run seeds from the
        # bundled custom_seed.json into the user file.
        self.custom_store = custom.CustomSuggestions.load(os.path.join(
            os.path.dirname(settings_path()), "custom_suggestions.json"))
        self.controller = KeyboardController(
            self.settings["mode"], enabled_modes=self.enabled_modes(),
            suggester=self.suggester,
            suggestions_enabled=self.settings.get("suggestions_enabled", True),
            custom_enabled=self.settings.get(
                "custom_suggestions_enabled", False),
            custom_store=self.custom_store)
        self.bridge = Bridge()
        self.bridge.event.connect(self._dispatch)
        self.events = Sink(self.bridge)

        self.windows = {}
        self.topbar = None
        self.dropdown = None
        self.context_menu = None
        self.indicator = None
        self.voice_pill = None
        self.phone_button = None
        self._phone_gate = phone_ocr.ClipboardImageGate()
        self._phone_auto = phone_ocr.AutoCopyCoordinator()
        self._phone_writing = False   # own auto-copy write guard
        # v2.1.7 status script bridge (localhost) + copied-text gate
        self._text_gate = status_bridge.ClipboardTextGate()
<<<<<<< HEAD
        self._bridge = status_bridge.StatusBridgeServer(
            log=self._bridge_log)
=======
        # v2.2.0 CLIP ছবি সার্চ: মডেল/ইনডেক্স ব্যাকগ্রাউন্ডে তৈরি হয়,
        # স্ক্রিপ্ট bridge দিয়ে ছবি পাঠালে উত্তর যায়।
        self._clip = clip_search.ClipSearchService(log=self._bridge_log)
        self._bridge = status_bridge.StatusBridgeServer(
            log=self._bridge_log, clip_service=self._clip)
>>>>>>> 1726847 (picture)
        self.popup = None
        self._popup_state = None
        self._popup_anchor = None
        self._popup_rect = None       # cached physical rect (hook thread reads)
        self._voice_rect = None
        self._popup_target = None
        self._popup_applied = None
        self._caret_cache = None
        self._caret_time = 0.0
        self._last_click = None
        self._update_busy = False
        self._update_dialog = None
        self._voice_dialog = None
        self._voice_started = 0.0
        self._voice_formatter = voice.SegmentFormatter()
        self.voice_download_busy = False
        self.voice_test_busy = False
        self.voice_test_result = ""
        self.voice_engine = voice.VoiceEngine(
            on_partial=lambda t: self.events.put(("voice_partial", t)),
            on_final=lambda t: self.events.put(("voice_final", t)),
            on_error=lambda m: self.events.put(("voice_error", m)),
            on_notice=lambda m: self.events.put(("voice_notice", m)),
            on_stopped=lambda r: self.events.put(("voice_stopped", r)))
        self.tray = None
        self.hook = None

        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(150)
        self._voice_timer.timeout.connect(self._voice_tick)
        self._menu_timer = QTimer(self)
        self._menu_timer.setInterval(90)
        self._menu_timer.timeout.connect(self._menu_esc_poll)
        self._app_timer = QTimer(self)
        self._app_timer.setInterval(1000)
        self._app_timer.timeout.connect(self._per_app_tick)
        self._upd_timer = QTimer(self)
        self._upd_timer.setInterval(3600 * 1000)
        self._upd_timer.timeout.connect(self._auto_update_tick)
        self._clip_timer = QTimer(self)
        self._clip_timer.setSingleShot(True)
        self._clip_timer.setInterval(300)      # debounce copy bursts
        self._clip_timer.timeout.connect(self._clipboard_check)
        self._phone_hide_timer = QTimer(self)
        self._phone_hide_timer.setSingleShot(True)
        self._phone_hide_timer.timeout.connect(self._hide_phone_button)

    # -- setup -------------------------------------------------------------
    @staticmethod
    def _load_fonts():
        folder = os.path.join(_base_dir(), "fonts")
        try:
            for name in sorted(os.listdir(folder)):
                if name.lower().endswith(".ttf"):
                    QFontDatabase.addApplicationFont(os.path.join(folder, name))
        except Exception:
            pass

    def enabled_modes(self):
        modes = list(MAIN_MODES)
        if self.settings.get("probhat_enabled"):
            modes.append("probhat")
        if self.settings.get("phonetic_enabled"):
            modes.append("phonetic")
        return modes

    @staticmethod
    def bn(number):
        return str(number).translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))

    # -- lifecycle -----------------------------------------------------------
    def run(self):
        from win_hook import HookService
        self.popup = qt_ui.SuggestionPopup()
        self.popup.accepted.connect(self._accept_suggestion)
        self.hook = HookService(
            self.controller,
            on_mode_change=lambda m: self.events.put(("mode", m)),
            on_error=lambda m: self.events.put(("error", m)),
            on_suggestions=lambda words, highlight=0: self.events.put(
                ("suggestions", (words, highlight))),
            on_commit=lambda w: self.events.put(("commit", w)),
            on_mouse_click=lambda x, y: self.events.put(("mouse_click", (x, y))),
            on_voice_toggle=lambda: self.events.put(("voice_toggle", None)),
            on_voice_cancel=lambda: self.events.put(("voice_cancel", None)))
        self.hook.suggestion_bounds = self._popup_bounds
        self.hook.voice_bounds = self._voice_bounds
        self.hook.start()
        threading.Thread(target=self._run_tray, daemon=True,
                         name="kolom-tray").start()
        self._app_timer.start()
        try:
            self.qapp.clipboard().dataChanged.connect(
                self._clipboard_changed)
        except Exception:
            pass
        if self.settings.get("status_bridge_enabled", True):
            self._bridge.start()
<<<<<<< HEAD
=======
            # CLIP ইনডেক্স পেছনে তৈরি/রিফ্রেশ (কীবোর্ড আটকায় না)
            threading.Timer(15, self._clip.ensure_background_build).start()
>>>>>>> 1726847 (picture)
        QTimer.singleShot(20000, self._auto_update_tick)
        self._upd_timer.start()
        if self.settings.get("topbar", True):
            QTimer.singleShot(60, self.show_topbar)
        if not self.settings.get("welcome_seen", True):
            QTimer.singleShot(400, self.show_welcome)
        elif "--background" not in sys.argv:
            QTimer.singleShot(300, lambda: self.open_window("settings"))
        return self.qapp.exec()

    def cleanup_before_exit(self):
        for fn in (lambda: save_settings(self.settings),
                   self.user_words.flush,
                   self.voice_engine.cancel,
                   self._bridge.stop,
                   lambda: self.hook and self.hook.stop(),
                   lambda: self.tray and self.tray.stop()):
            try:
                fn()
            except Exception:
                pass

    def quit(self):
        self.cleanup_before_exit()
        self.qapp.quit()

    def handle_crash(self, exc, label):
        """Log, then relaunch (max 3 in 10 min, never mid-update)."""
        log_app_error(f"crash watchdog: {label}", exc)
        history = polish.prune_restarts(self._crash_restarts)
        if not polish.restart_decision(
                history, enabled=self.settings.get("crash_restart", True),
                updating=self._updating):
            return False
        try:
            history.append(time.time())
            env = dict(os.environ)
            env["KOLOM_RESTART_HISTORY"] = ",".join(str(t) for t in history)
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--background"]
            else:
                cmd = [sys.executable, os.path.abspath(sys.argv[0]),
                       "--background"]
            flags = 0
            if sys.platform == "win32":
                flags = (subprocess.DETACHED_PROCESS
                         | subprocess.CREATE_NEW_PROCESS_GROUP
                         | subprocess.CREATE_NO_WINDOW)
            subprocess.Popen(cmd, env=env, creationflags=flags, close_fds=True)
        except Exception as spawn_exc:
            log_app_error("crash watchdog relaunch failed", spawn_exc)
            return False
        self.cleanup_before_exit()
        self.qapp.quit()
        return True

    # -- tiny helpers -----------------------------------------------------------
    def save(self):
        save_settings(self.settings)

    def set_flag(self, key, value):
        self.settings[key] = value
        self.save()

    def info(self, text):
        self._box(QMessageBox.Information, text)

    def warn(self, text):
        self._box(QMessageBox.Warning, text)

    def error(self, text):
        self._box(QMessageBox.Critical, text)

    def _box(self, icon, text):
        box = QMessageBox(icon, APP_NAME_BN, text)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.exec()

    def ask(self, text):
        box = QMessageBox(QMessageBox.Question, APP_NAME_BN, text)
        yes = box.addButton("হ্যাঁ", QMessageBox.YesRole)
        box.addButton("না", QMessageBox.NoRole)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.exec()
        return box.clickedButton() is yes

    def _screen_work(self, point=None):
        screen = None
        if point is not None:
            screen = self.qapp.screenAt(point)
        screen = screen or self.qapp.primaryScreen()
        g = screen.availableGeometry()
        return g.left(), g.top(), g.right() + 1, g.bottom() + 1

    # -- event pump --------------------------------------------------------------
    def _dispatch(self, kind, payload):
        try:
            self._handle(kind, payload)
        except Exception as exc:
            if not self.handle_crash(exc, f"event {kind}"):
                log_app_error(f"event {kind} failed", exc)

    def _handle(self, kind, payload):
        if kind == "suggestions":
            words, highlight = payload if isinstance(payload, tuple) \
                else (payload, 0)
            self.show_suggestions(words, highlight)
        elif kind == "mode":
            self.on_mode_changed(payload)
        elif kind == "set_mode":
            self.controller.set_mode(payload)
            self.on_mode_changed(payload)
        elif kind == "commit":
            self.user_words.learn(payload)
        elif kind == "phone_found":
            phone, order_id = payload
            self._phone_found(phone, order_id)
        elif kind == "mouse_click":
            self._on_mouse_click(*payload)
        elif kind == "open":
            self.open_window(payload)
        elif kind == "autostart":
            set_autostart(not autostart_enabled())
            self.refresh_tray()
        elif kind == "topbar_toggle":
            self.set_topbar_visible(not self.settings.get("topbar", True))
        elif kind == "voice_toggle":
            self._toggle_voice()
        elif kind == "voice_cancel":
            self.voice_engine.cancel()
        elif kind == "voice_partial":
            if self.voice_pill is not None:
                self.voice_pill.set_partial(payload)
        elif kind == "voice_final":
            self._voice_insert(payload)
        elif kind == "voice_error":
            self._voice_stopped("error")
            self.warn(payload)
        elif kind == "voice_notice":
            self._voice_stopped("silence")
            self.warn(payload)
        elif kind == "voice_stopped":
            self._voice_stopped(payload)
        elif kind == "voice_dl_progress":
            if self._voice_dialog is not None:
                self._voice_dialog.set_percent(payload)
        elif kind == "voice_dl_done":
            self._voice_download_finish()
            if payload:
                self._start_voice()
        elif kind == "voice_dl_error":
            self._voice_download_finish()
            self.warn(payload)
        elif kind == "voice_test_done":
            self.voice_test_busy = False
            self.voice_test_result = payload
            self.refresh_voice_settings()
        elif kind == "update_check":
            self.start_update_check(manual=payload)
        elif kind == "update_found":
            self._on_update_found(*payload)
        elif kind == "update_none":
            self.info(f"আপনি সর্বশেষ সংস্করণেই আছেন (v{APP_VERSION})।")
        elif kind == "update_error":
            self.warn(payload)
        elif kind == "update_progress":
            self._update_progress(payload)
        elif kind == "update_ready":
            self._install_update(payload)
        elif kind == "error":
            self.error(payload)
        elif kind == "quit":
            self.quit()

    # ======================================================================
    # Suggestion popup
    # ======================================================================
    def _popup_bounds(self):
        return self._popup_rect      # plain tuple, safe from any thread

    def show_suggestions(self, words, highlight=0):
        pop = self.popup
        words = list(words[:5])
        if not words:
            if pop.isVisible():
                pop.hide()
            self._popup_state = None
            self._popup_anchor = None
            self._popup_rect = None
            self._popup_applied = None
            return
        highlight = max(0, min(highlight, len(words) - 1))
        # Custom rows paint in the normal font even in ANSI mode
        # (names show exactly as saved, not SutonnyMJ glyphs).
        ansi = (self.controller.mode == "bijoy_ansi"
                and not self.controller.custom_enabled)
        state = (tuple(words), highlight, ansi)
        if state == self._popup_state and pop.isVisible():
            return
        self._popup_state = state
        learned = set() if self.controller.custom_enabled else {
            i for i, w in enumerate(words)
            if i > 0 and self.user_words.is_learned(w)}
        first = not pop.isVisible()
        pop.set_content(words, highlight, learned, ansi)
        self._place_popup(first)
        if first:
            pop.setWindowOpacity(0.0)
            pop.show_inactive()
            if self._popup_target:
                self._apply_popup_pos(*self._popup_target, force=True)
            pop.fade_in()

    def _find_caret(self, force):
        now = time.monotonic()
        if not force and self._caret_cache is not None \
                and now - self._caret_time < 0.15:
            return self._caret_cache
        pos = caret.locate()
        if pos is None:
            fresh = self._last_click and time.time() - self._last_click[2] < 4
            if fresh:
                x, y = self._last_click[0], self._last_click[1]
                pos = (x, y + 22, y - 4, "click")
            else:
                cur = winutil.cursor_pos()
                if cur:
                    pos = (cur[0], cur[1] + 22, cur[1] - 4, "mouse")
        self._caret_cache, self._caret_time = pos, now
        return pos

    def _place_popup(self, first):
        pop = self.popup
        pos = self._find_caret(first)
        if pos is None:
            return
        cx, bottom, top = pos[0], pos[1], pos[2]
        info = winutil.monitor_info(cx, bottom)
        if info:
            wl, wt, wr, wb, scale = info
        else:
            scale = pop.devicePixelRatioF()
            g = self._screen_work()
            wl, wt, wr, wb = (int(v * scale) for v in g)
        lw, lh = pop.total_size()
        pw, ph = int(lw * scale), int(lh * scale)
        m = int(pop.MARGIN * scale)
        x_new = cx - int(14 * scale)
        anc = self._popup_anchor
        if pop.isVisible() and anc is not None \
                and abs(bottom - anc[1]) < 10 * scale \
                and -4 * scale <= x_new - anc[0] < 260 * scale:
            card_x = anc[0]
        else:
            card_x = x_new
            self._popup_anchor = (x_new, bottom)
        card_h = ph - 2 * m
        card_y = bottom + int(6 * scale)
        if card_y + card_h > wb - 4:                 # no room below -> above
            card_y = top - int(6 * scale) - card_h
        card_y = max(wt + 2, card_y)
        card_x = max(wl + 2, min(card_x, wr - (pw - 2 * m) - 2))
        self._popup_target = (card_x - m, card_y - m, scale)
        self._apply_popup_pos(*self._popup_target)

    def _apply_popup_pos(self, wx, wy, scale, force=False):
        pop = self.popup
        lw, lh = pop.total_size()
        m = int(pop.MARGIN * scale)
        self._popup_rect = (wx + m, wy + m, wx + int(lw * scale) - m,
                            wy + int(lh * scale) - m)
        if not force and self._popup_applied == (wx, wy) and pop.isVisible():
            return
        self._popup_applied = (wx, wy)
        if not winutil.move_window(pop.winId(), wx, wy):
            dpr = pop.devicePixelRatioF() or 1.0
            pop.move(QPoint(int(wx / dpr), int(wy / dpr)))

    def _accept_suggestion(self, index):
        decision = self.controller.accept_suggestion(index)
        self.show_suggestions([])
        if decision is None:
            return
        if self.hook is not None:
            self.hook.enqueue(decision)
        if decision.get("committed"):
            self.user_words.learn(decision["committed"])

    def _on_mouse_click(self, x, y):
        self._last_click = (x, y, time.time())
        for w, inset in ((self.dropdown, 14), (self.context_menu, 14),
                         (self.topbar, qt_ui.TopBar.MARGIN)):
            if w is not None and w.isVisible():
                r = w.phys_rect(inset=inset)
                if r and r[0] <= x <= r[2] and r[1] <= y <= r[3]:
                    return
        self._hide_menus()

    # ======================================================================
    # Mode handling
    # ======================================================================
    def on_mode_changed(self, mode, remember=True):
        self.settings["mode"] = mode
        self.save()
        if remember:
            self._remember_mode_for_app(mode)
        self._hide_menus()
        self.show_suggestions([])
        self.refresh_tray()
        self.refresh_topbar()
        if self.topbar is not None and self.topbar.isVisible():
            self.topbar.flash()
        if self.settings.get("indicator", True):
            self._show_indicator(mode)
        win = self.windows.get("settings")
        if win is not None:
            win.refresh_modes()

    def _remember_mode_for_app(self, mode):
        if not self.settings.get("per_app_mode", True):
            return
        exe = self._foreground_exe
        if not exe or exe in polish.IGNORED_EXES:
            exe = self._last_app_exe
        if self.per_app.remember(exe, mode, MODES):
            self.settings["per_app_modes"] = dict(self.per_app.map)
            self.save()

    def choose_mode(self, mode):
        self.controller.set_mode(mode)
        self.on_mode_changed(mode)

    def cycle_mode(self):
        # Toolbar mode-label click (v2.1.2): next enabled mode.
        self._hide_menus()
        mode = self.controller.cycle_mode()
        if mode:
            self.on_mode_changed(mode)

    def set_optional(self, key, on):
        self.settings[key] = bool(on)
        self.save()
        new_mode = self.controller.set_enabled_modes(self.enabled_modes())
        self._hide_menus()
        self.refresh_tray()
        self.refresh_topbar()
        if new_mode:
            self.on_mode_changed(new_mode)

    def _per_app_tick(self):
        try:
            if self.settings.get("per_app_mode", True) \
                    and not self.voice_engine.recording:
                from win_hook import foreground_exe_name
                exe = foreground_exe_name()
                if exe and exe not in polish.IGNORED_EXES:
                    self._last_app_exe = exe
                    if exe != self._foreground_exe:
                        self._foreground_exe = exe
                        mode = self.per_app.mode_for(
                            exe, self.controller.enabled_modes)
                        if mode and mode != self.controller.mode:
                            self.controller.set_mode(mode)
                            self.on_mode_changed(mode, remember=False)
                elif exe:
                    self._foreground_exe = exe
        except Exception:
            pass

    # ======================================================================
    # Top bar, menus, indicator
    # ======================================================================
    def show_topbar(self):
        if self.topbar is None:
            tb = qt_ui.TopBar(mini=bool(self.settings.get("topbar_mini", False)))
            tb.dropdown.connect(self.toggle_dropdown)
            tb.cycle_mode.connect(self.cycle_mode)
            tb.action.connect(self._topbar_action)
            tb.context.connect(self.show_context_menu)
            tb.moved.connect(self._topbar_moved)
            tb.toggle_mini.connect(self.toggle_topbar_mini)
            self.topbar = tb
        self.refresh_topbar()
        self.topbar.setWindowOpacity(polish.clamp_opacity(
            self.settings.get("topbar_opacity", 1.0)))
        self._place_topbar()
        self.topbar.show_inactive()
        self._place_topbar()

    def _place_topbar(self):
        tb = self.topbar
        tb.adjustSize()
        x, y = self.settings.get("topbar_x"), self.settings.get("topbar_y")
        work = self._screen_work()
        if x is None or y is None:
            x = (work[0] + work[2] - tb.width()) // 2
            y = work[1] + 6 - tb.MARGIN
        x, y = polish.snap_position(int(x), int(y), tb.width(), tb.height(),
                                    work, threshold=0, margin=0)
        tb.move(x, y)

    def _topbar_moved(self):
        tb = self.topbar
        work = self._screen_work(tb.geometry().center())
        x, y = polish.snap_position(tb.x(), tb.y(), tb.width(), tb.height(),
                                    work, margin=4)
        tb.move(x, y)
        self.settings["topbar_x"], self.settings["topbar_y"] = x, y
        self.save()

    def refresh_topbar(self):
        tb = self.topbar
        if tb is None:
            return
        mode = self.controller.mode
        tb.set_mode(K.TOPBAR_LABELS[mode], _hex(K.MODE_COLORS[mode]),
                    MODE_LETTERS[mode] if mode == "english" else "ক")
        tb.set_recording(self.voice_engine.recording)

    def set_topbar_visible(self, visible):
        self.settings["topbar"] = bool(visible)
        self.save()
        if visible:
            self.show_topbar()
        elif self.topbar is not None:
            self.topbar.hide()
            self._hide_menus()
        self.refresh_tray()
        win = self.windows.get("settings")
        if win is not None:
            win.sw_topbar.set_silent(bool(visible))

    def toggle_topbar_mini(self):
        self.settings["topbar_mini"] = not self.settings.get("topbar_mini", False)
        self.save()
        if self.topbar is not None:
            self.topbar.apply_mini(self.settings["topbar_mini"])
            self._place_topbar()
        win = self.windows.get("settings")
        if win is not None:
            win.sw_mini.set_silent(self.settings["topbar_mini"])

    def set_opacity(self, value):
        self.settings["topbar_opacity"] = polish.clamp_opacity(value / 100)
        self.save()
        if self.topbar is not None:
            self.topbar.setWindowOpacity(self.settings["topbar_opacity"])

    def set_indicator(self, on):
        self.set_flag("indicator", bool(on))

    def _topbar_action(self, name):
        if name == "voice":
            self._toggle_voice()
        elif name == "hide":
            self.set_topbar_visible(False)
        else:
            self.open_window(name)

    # -- menus ----------------------------------------------------------------
    def _hide_menus(self):
        for m in (self.dropdown, self.context_menu):
            if m is not None and m.isVisible():
                m.hide()
        self._menu_timer.stop()

    def _menu_esc_poll(self):
        visible = any(m is not None and m.isVisible()
                      for m in (self.dropdown, self.context_menu,
                                self.phone_button))
        if not visible:
            self._menu_timer.stop()
            return
        try:
            import ctypes
            if ctypes.WinDLL("user32").GetAsyncKeyState(0x1B) & 0x8000:
                self._hide_menus()
                self._hide_phone_button()
        except Exception:
            pass

    def _mode_rows(self):
        rows = []
        for mode in self.enabled_modes():
            rows.append({"kind": "item", "text": K.TOPBAR_LABELS[mode],
                         "color": _hex(K.MODE_COLORS[mode]),
                         "checked": mode == self.controller.mode,
                         "cb": (lambda m: lambda: self.choose_mode(m))(mode)})
        return rows

    def _show_menu(self, menu, rows, x, y):
        menu.set_rows(rows)
        work = self._screen_work(QPoint(x, y))
        m = menu.MARGIN
        x = max(work[0], min(x - m, work[2] - menu.width()))
        if y + menu.height() - m > work[3]:
            y = y - menu.height() + 2 * m
        menu.move(x, y - m)
        menu.show_inactive()
        self._menu_timer.start()

    def toggle_dropdown(self):
        if self.dropdown is not None and self.dropdown.isVisible():
            self._hide_menus()
            return
        self._hide_menus()
        if self.dropdown is None:
            self.dropdown = qt_ui.MenuPopup()
        tb = self.topbar
        self._show_menu(self.dropdown, self._mode_rows(),
                        tb.x() + tb.MARGIN + 30, tb.y() + tb.height() - 4)

    def show_context_menu(self, global_pos):
        self._hide_menus()
        if self.context_menu is None:
            self.context_menu = qt_ui.MenuPopup()
        dark = qt_ui.THEME == "dark"
        rows = [{"kind": "label", "text": "টাইপিং মোড"}] + self._mode_rows() + [
            {"kind": "sep"},
            {"kind": "item", "glyph": "⇄", "text": "কনভার্টার",
             "cb": lambda: self.open_window("converter")},
            {"kind": "item", "glyph": "⌨", "text": "লেআউট চার্ট",
             "cb": lambda: self.open_window("chart")},
            {"kind": "item", "glyph": "⚙", "text": "সেটিংস",
             "cb": lambda: self.open_window("settings")},
            {"kind": "sep"},
            {"kind": "item", "glyph": "◐",
             "text": "লাইট মোড" if dark else "ডার্ক মোড",
             "cb": lambda: self.set_theme("light" if dark else "dark")},
            {"kind": "item", "glyph": "▭",
             "text": "বড় বার" if self.settings.get("topbar_mini") else "ছোট বার",
             "cb": self.toggle_topbar_mini},
            {"kind": "item", "glyph": "↻", "text": "আপডেট চেক করুন",
             "cb": lambda: self.start_update_check(manual=True)},
            {"kind": "item", "glyph": "—", "text": "টুলবার লুকাও",
             "cb": lambda: self.set_topbar_visible(False)},
            {"kind": "item", "glyph": "✕", "text": "বন্ধ করুন",
             "danger": True, "cb": self.quit},
            {"kind": "sep"},
            {"kind": "footer",
             "text": f"{APP_NAME_BN} v{APP_VERSION} · {DEVELOPER_NAME}"}]
        self._show_menu(self.context_menu, rows, global_pos.x(), global_pos.y())

    def _show_indicator(self, mode):
        if self.indicator is None:
            self.indicator = qt_ui.IndicatorPill()
        ind = self.indicator
        ind.set_mode(MODE_LABELS_BN[mode], _hex(K.MODE_COLORS[mode]))
        work = self._screen_work()
        ind.move(work[2] - ind.width() - 12, work[3] - ind.height() - 52)
        ind.show_inactive()
        ind.pop()
        QTimer.singleShot(1300, ind.fade_out)

    # ======================================================================
    # Windows
    # ======================================================================
    def open_window(self, name):
        win = self.windows.get(name)
        if win is None:
            cls = {"settings": W.SettingsWindow, "chart": W.ChartWindow,
                   "converter": W.ConverterWindow}[name]
            win = cls(self)
            win.closed.connect(lambda k: self.windows.pop(k, None))
            self.windows[name] = win
        win.show()
        win.raise_()
        win.activateWindow()

    def show_welcome(self):
        win = self.windows.get("welcome")
        if win is None:
            win = W.WelcomeWindow(self)
            win.closed.connect(lambda k: self.windows.pop(k, None))
            self.windows["welcome"] = win
        win.show()
        win.raise_()
        win.activateWindow()

    def set_theme(self, name):
        self.settings["theme"] = name
        self.save()
        qt_ui.set_theme(name)
        self.qapp.setStyleSheet(W.app_stylesheet())
        reopen = "settings" in self.windows
        for w in list(self.windows.values()):
            w.close()
        self.windows.clear()
        if self.topbar is not None:
            self.topbar.restyle()
            self.topbar.update()
        self._hide_menus()
        if reopen:
            QTimer.singleShot(0, lambda: self.open_window("settings"))

    # -- settings callbacks ----------------------------------------------------
    def autostart_enabled(self):
        return autostart_enabled()

    def set_autostart(self, on):
        set_autostart(bool(on))
        self.refresh_tray()


    # -- ছবি থেকে ফোন নাম্বার (v2.1.6 অটো-কপি) -------------------
    def set_phone_ocr(self, on):
        self.settings["phone_ocr_enabled"] = bool(on)
        self.save()
        if not on:
            self._hide_phone_button()

    # -- স্ট্যাটাস স্ক্রিপ্ট সংযোগ (v2.1.7 localhost bridge) --------
    def _bridge_log(self, message):
        try:
            folder = os.path.dirname(settings_path())
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            with open(os.path.join(folder, "status_bridge.log"), "a",
                      encoding="utf-8") as fh:
                fh.write(f"{stamp} {message}\n")
        except Exception:
            pass

    def set_status_bridge(self, on):
        self.settings["status_bridge_enabled"] = bool(on)
        self.save()
        if on:
            self._bridge.start()
        else:
            self._bridge.stop()

    def _publish_phone(self, phone, order_id, source):
        if self.settings.get("status_bridge_enabled", True):
            self._bridge.publish(phone, order_id=order_id,
                                 source=source)
            # v2.1.8: a text/restore of this same phone within
            # 2 minutes must not republish (image always may).
            self._text_gate.note_published(phone)

    def _clipboard_changed(self):
        # Own auto-copy write: never retrigger OCR (loop guard).
        if self._phone_writing:
            return
        if self.settings.get("phone_ocr_enabled", True) or \
                self.settings.get("status_bridge_enabled", True):
            self._clip_timer.start()

    def _clipboard_check(self):
        """New clipboard image -> OCR off-thread -> auto-copy.
        New clipboard TEXT with a phone (v2.1.7, bridge on) ->
        publish for the status script + popup, clipboard NOT
        overwritten.  Own writes (fast-paste saved message /
        auto-copied number) are ignored by the text gate;
        fast-paste restore only fires while its own text is
        still on the clipboard, so an auto-copied number is
        never clobbered by it."""
        try:
            mime = self.qapp.clipboard().mimeData()
        except Exception:
            return
        if mime is not None and mime.hasImage():
            self._text_gate.note_other()
            if not self.settings.get("phone_ocr_enabled", True):
                return
            try:
                image = self.qapp.clipboard().image()
                if image is None or image.isNull():
                    return
                buf = QBuffer()
                buf.open(QIODevice.WriteOnly)
                image.save(buf, "PNG")
                png = bytes(buf.data())
                buf.close()
            except Exception:
                return
            if not self._phone_gate.accept(png):
                return
            if self._phone_auto.begin(png):
                self._start_phone_ocr(png)
            # else: queued — copying another image mid-OCR updates it
            return
        # text (or other) clipboard content
        self._phone_gate.note_non_image()
        if not self.settings.get("status_bridge_enabled", True):
            return
        try:
            text = self.qapp.clipboard().text()
        except Exception:
            return
        ignore = {e.get("text") for e in self.custom_store.entries}
        if self._phone_auto.is_own_write(text) or \
                clipboard_guard.is_own_write(text):
            ignore.add(text)
        phone = self._text_gate.accept(text, ignore=ignore)
        if phone:
            self._text_phone_found(
                phone, phone_ocr.extract_order_id(text))

    def _start_phone_ocr(self, png):
        def work():
            phone, order_id = None, None
            try:
                phone, order_id = phone_ocr.details_from_png(png)
            except Exception:
                phone, order_id = None, None
            pending = self._phone_auto.finish()
            if phone:
                self.events.put(("phone_found", (phone, order_id)))
            if pending:
                self._start_phone_ocr(pending)

        threading.Thread(target=work, daemon=True,
                         name="kolom-phone-ocr").start()

    def _phone_found(self, phone, order_id=None):
        """Number found in screenshot: copy it NOW (no second
        click), publish for the status script, show popup."""
        if not phone or not self.settings.get("phone_ocr_enabled", True):
            return
        self._phone_auto.note_own_write(phone)
        clipboard_guard.note_own_write(phone)
        self._phone_writing = True
        try:
            self.qapp.clipboard().setText(phone)
        except Exception:
            return
        finally:
            # dataChanged fires synchronously on Windows; release
            # the guard next tick either way.
            QTimer.singleShot(
                0, lambda: setattr(self, "_phone_writing", False))
        self._publish_phone(phone, order_id, "image")
        self._show_phone_popup(phone, order_id, "image")

    def _text_phone_found(self, phone, order_id=None):
        """Number in copied text: publish + popup, but never
        overwrite the text the user just copied."""
        if not phone:
            return
        self._publish_phone(phone, order_id, "text")
        self._show_phone_popup(phone, order_id, "text")

    def _copy_order_id(self, order_id):
        """Popup order-ID row clicked: copy it, card stays."""
        if not order_id:
            return
        clipboard_guard.note_own_write(order_id)
        self._phone_writing = True
        try:
            self.qapp.clipboard().setText(order_id)
        except Exception:
            return
        finally:
            QTimer.singleShot(
                0, lambda: setattr(self, "_phone_writing", False))
        if self.phone_button is not None:
            self.phone_button.mark_order_copied()
        self._phone_hide_timer.start(3500)

    def _show_phone_popup(self, phone, order_id=None, source="image"):
        if self.phone_button is None:
            self.phone_button = qt_ui.PhoneCopiedPopup()
            self.phone_button.clicked.connect(self._hide_phone_button)
            self.phone_button.order_clicked.connect(
                self._copy_order_id)
        btn = self.phone_button
        btn.set_phone(phone, order_id, source)
        # Bottom-right of the cursor's screen, above the taskbar —
        # visible but never covering the chat being read.
        screen = self.qapp.screenAt(QCursor.pos()) \
            or self.qapp.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = geo.right() - btn.width() - 18
            y = geo.bottom() - btn.height() - 18
        else:
            x, y = 40, 40
        btn.show_at(x, y)
        self._phone_hide_timer.start(3500)
        self._menu_timer.start()      # Esc dismiss poll

    def _hide_phone_button(self):
        self._phone_hide_timer.stop()
        if self.phone_button is not None:
            self.phone_button.hide()

    def set_suggestions(self, on):
        self.settings["suggestions_enabled"] = bool(on)
        self.save()
        decision = self.controller.set_suggestions_enabled(bool(on))
        if not on:
            if decision.get("jobs") and self.hook is not None:
                self.hook.enqueue(decision)
            self.show_suggestions([])

    def set_custom_mode(self, on):
        """আমার নিজের সাজেশন toggle: dictionary rows off, saved
        suggestions on (or back).  Popup closes either way."""
        self.settings["custom_suggestions_enabled"] = bool(on)
        self.save()
        decision = self.controller.set_custom_enabled(bool(on))
        if decision.get("jobs") and self.hook is not None:
            self.hook.enqueue(decision)
        self.show_suggestions([])

    # -- আমার নিজের সাজেশন CRUD (settings page calls these) -------------
    def custom_save(self, index, name, text):
        """Add (index None) or update; returns saved index or None
        after warning with the reason."""
        try:
            if index is None:
                return self.custom_store.add(name, text)
            return self.custom_store.update(index, name, text)
        except ValueError as exc:
            self.warn(str(exc))
            return None

    def custom_delete(self, index):
        entry = self.custom_store.entries[index] \
            if 0 <= index < len(self.custom_store.entries) else None
        if entry is None:
            return False
        if not self.ask(f"“{entry['name']}” সাজেশনটি মুছে ফেলবেন?"):
            return False
        return self.custom_store.delete(index)

    def export_custom(self):
        path, _ = QFileDialog.getSaveFileName(
            None, "আমার সাজেশন এক্সপোর্ট", "kolom-custom-suggestions.json",
            "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(custom.export_payload(
                    self.custom_store.entries, APP_VERSION),
                    fh, ensure_ascii=False, indent=2)
            self.info(f"{self.bn(len(self.custom_store.entries))}টি "
                      "সাজেশন এক্সপোর্ট হয়েছে।\n" + path)
        except Exception as exc:
            self.error(detailed_error(
                "এক্সপোর্ট করা যায়নি।", exc,
                log_app_error("custom export failed", exc)))

    def import_custom(self):
        """Merge an exported/seed file: same name updates, new
        names append.  Returns True if the list changed."""
        path, _ = QFileDialog.getOpenFileName(
            None, "আমার সাজেশন ইমপোর্ট", "", "JSON (*.json)")
        if not path:
            return False
        try:
            with open(path, encoding="utf-8") as fh:
                entries = custom.parse_import(fh.read())
        except ValueError as exc:
            self.error(str(exc))
            return False
        except Exception as exc:
            self.error(detailed_error(
                "ইমপোর্ট করা যায়নি।", exc,
                log_app_error("custom import failed", exc)))
            return False
        added, updated = self.custom_store.import_entries(entries)
        self.info(f"ইমপোর্ট হয়েছে: নতুন {self.bn(added)}টি, "
                  f"হালনাগাদ {self.bn(updated)}টি।")
        return bool(added or updated)

    def set_voice_enabled(self, on):
        self.settings["voice_enabled"] = bool(on)
        self.save()
        if not on and self.voice_engine.recording:
            self.voice_engine.cancel()

    def refresh_voice_settings(self):
        win = self.windows.get("settings")
        if win is not None:
            win.refresh_voice()

    def export_settings(self):
        path, _ = QFileDialog.getSaveFileName(
            None, "সেটিংস এক্সপোর্ট", "kolom-settings.json", "JSON (*.json)")
        if not path:
            return
        try:
            payload = polish.export_payload(
                self.settings, self.user_words.counts, APP_VERSION)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            self.info("সেটিংস ও শেখা শব্দ এক্সপোর্ট হয়েছে।\n" + path)
        except Exception as exc:
            self.error(detailed_error("এক্সপোর্ট করা যায়নি।", exc,
                                      log_app_error("settings export failed", exc)))

    def import_settings(self):
        path, _ = QFileDialog.getOpenFileName(
            None, "সেটিংস ইমপোর্ট", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as fh:
                settings, words = polish.parse_import(fh.read(), MODES)
        except ValueError as exc:
            self.error(str(exc))
            return
        except Exception as exc:
            self.error(detailed_error("ইমপোর্ট করা যায়নি।", exc,
                                      log_app_error("settings import failed", exc)))
            return
        self.settings = settings
        self.save()
        polish.merge_user_words(self.user_words.counts, words)
        self.user_words.flush()
        self.per_app = polish.PerAppMemory(self.settings.get("per_app_modes") or {})
        self.controller.set_enabled_modes(self.enabled_modes())
        self.controller.set_suggestions_enabled(
            self.settings.get("suggestions_enabled", True))
        self.controller.set_custom_enabled(
            self.settings.get("custom_suggestions_enabled", False))
        self.controller.set_mode(self.settings["mode"])
        self.set_theme(self.settings.get("theme", "light"))
        self.on_mode_changed(self.controller.mode, remember=False)
        if self.settings.get("topbar", True):
            self.show_topbar()
        self.info("সেটিংস ইমপোর্ট হয়েছে।")

    # ======================================================================
    # Voice typing
    # ======================================================================
    def _toggle_voice(self):
        if self.voice_engine.recording:
            self.voice_engine.stop()
            return
        if self.voice_engine.state != "idle" or self.voice_download_busy:
            return
        if not self.settings.get("voice_enabled", True):
            self.warn("ভয়েস টাইপিং সেটিংস থেকে বন্ধ করা আছে।")
            return
        ok, reason = voice.voice_available(folder=voice.model_dir(),
                                           log_failure=True)
        if not ok:
            self.warn(reason)
            return
        if not voice.model_ready():
            mb = round(voice.MODEL_SIZE_BYTES / 1048576)
            if not self.ask(
                    "বাংলা ভয়েস টাইপিংয়ের জন্য প্রথমবার একটি মডেল ডাউনলোড করতে হবে "
                    f"(প্রায় {mb} MB, একবারই)।\n\nডাউনলোডের পর ভয়েস টাইপিং সম্পূর্ণ "
                    "অফলাইনে চলবে — আপনার অডিও PC-র বাইরে যাবে না।\n\nএখন ডাউনলোড করবেন?"):
                return
            self.start_voice_download(then_start=True)
            return
        self._start_voice()

    def _start_voice(self):
        self._voice_formatter.reset()
        if self.voice_engine.start(voice.model_dir()):
            self.controller.voice_recording = True
            self._voice_started = time.time()
            self.show_suggestions([])
            if self.voice_pill is None:
                self.voice_pill = qt_ui.VoicePill()
                self.voice_pill.stop_clicked.connect(self.voice_engine.stop)
            self.voice_pill.set_partial("")
            self._position_voice_pill()
            self.voice_pill.show_inactive()
            self._voice_rect = self.voice_pill.phys_rect(
                inset=self.voice_pill.MARGIN)
            self.refresh_topbar()
            self.refresh_tray()
            self._voice_timer.start()

    def _position_voice_pill(self):
        pill = self.voice_pill
        work = self._screen_work()
        if self.topbar is not None and self.topbar.isVisible():
            tb = self.topbar
            x = tb.x() + tb.width() - pill.width() + 6
            y = tb.y() + tb.height() - 4
        else:
            x = (work[0] + work[2] - pill.width()) // 2
            y = work[1] + 44
        x = max(work[0], min(x, work[2] - pill.width()))
        y = max(work[1], min(y, work[3] - pill.height()))
        pill.move(x, y)

    def _voice_tick(self):
        if not self.voice_engine.recording or self.voice_pill is None:
            self._voice_timer.stop()
            return
        elapsed = int(time.time() - self._voice_started)
        self.voice_pill.set_status(elapsed, self.voice_engine.level,
                                   elapsed % 2 == 0)

    def _voice_stopped(self, reason):
        self.controller.voice_recording = False
        self._voice_timer.stop()
        if self.voice_pill is not None:
            self.voice_pill.hide()
        self._voice_rect = None
        self.refresh_topbar()
        self.refresh_tray()
        self.refresh_voice_settings()

    def _voice_bounds(self):
        return self._voice_rect

    def _voice_insert(self, raw_text):
        if os.environ.get("KOLOM_DEBUG_VOICE"):
            try:
                path = os.path.join(os.path.dirname(settings_path()),
                                    "voice-raw.log")
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%H:%M:%S')} {raw_text!r}\n")
            except Exception:
                pass
        insert = self._voice_formatter.format(raw_text)
        if not insert:
            return
        encoded = voice.encode_for_mode(insert, self.controller.mode)
        self.controller.reset_buffer()
        self.show_suggestions([])
        if self.hook is None:
            return
        jobs, text = [], []
        for ch in encoded:
            if ch == "\n":
                if text:
                    jobs.append(("text", "".join(text)))
                    text = []
                jobs.append(("key", 0x0D))
            else:
                text.append(ch)
        if text:
            jobs.append(("text", "".join(text)))
        self.hook.enqueue({"jobs": [("sequence", jobs)]})

    def start_voice_download(self, then_start=False):
        if self.voice_download_busy:
            return
        self.voice_download_busy = True
        dlg = W.ProgressDialog("ভয়েস মডেল ডাউনলোড হচ্ছে (প্রায় ৮৩ MB)…")
        self._voice_dialog = dlg
        dlg.show()

        def work():
            try:
                voice.download_model(progress=lambda p: self.events.put(
                    ("voice_dl_progress", p)))
                self.events.put(("voice_dl_done", then_start))
            except Exception as exc:
                lp = voice.log_voice_error("voice model download failed", exc,
                                           folder=voice.model_dir())
                summary = str(exc) if isinstance(exc, voice.VoiceError) \
                    else "মডেল ডাউনলোড ব্যর্থ হয়েছে।"
                self.events.put(("voice_dl_error",
                                 voice.format_voice_error(summary, exc, lp)))

        threading.Thread(target=work, daemon=True,
                         name="kolom-voice-download").start()

    def _voice_download_finish(self):
        self.voice_download_busy = False
        if self._voice_dialog is not None:
            self._voice_dialog.done(0)
            self._voice_dialog = None
        self.refresh_voice_settings()

    def start_voice_self_test(self):
        if self.voice_test_busy:
            return
        if self.voice_engine.recording or self.voice_download_busy:
            self.warn("ভয়েস চলমান/মডেল ডাউনলোডের সময় টেস্ট করা যাবে না।")
            return
        self.voice_test_busy = True
        self.voice_test_result = "ভয়েস টেস্ট চলছে…"
        self.refresh_voice_settings()

        def work():
            try:
                results = voice.run_voice_self_test(folder=voice.model_dir())
                text = voice.format_self_test_results(results,
                                                      voice.voice_log_path())
            except Exception as exc:
                lp = voice.log_voice_error("voice self-test crashed", exc,
                                           folder=voice.model_dir())
                text = voice.format_voice_error(
                    "✗ ভয়েস টেস্ট চালানো যায়নি।", exc, lp)
            self.events.put(("voice_test_done", text))

        threading.Thread(target=work, daemon=True,
                         name="kolom-voice-self-test").start()

    # ======================================================================
    # Updates
    # ======================================================================
    def _auto_update_tick(self):
        try:
            due = time.time() - float(self.settings.get("last_update_check", 0)) \
                > 20 * 3600
            if self.settings.get("auto_update", True) and due \
                    and updater.repo_configured(GITHUB_REPO):
                self.start_update_check(manual=False)
        except Exception:
            pass

    def start_update_check(self, manual):
        if self._update_busy:
            return
        self._update_busy = True
        if not manual:
            self.settings["last_update_check"] = time.time()
            self.save()

        def work():
            try:
                info = updater.fetch_latest(GITHUB_REPO)
                if updater.is_newer(info["version"], APP_VERSION):
                    self.events.put(("update_found", (info, manual)))
                elif manual:
                    self.events.put(("update_none", None))
            except updater.UpdateError as exc:
                if manual:
                    self.events.put(("update_error", str(exc)))
            except Exception as exc:
                lp = updater.log_update_error("update check crashed", exc)
                if manual:
                    self.events.put(("update_error", detailed_error(
                        "আপডেট চেক করা যায়নি।", exc, lp)))
            finally:
                self._update_busy = False

        threading.Thread(target=work, daemon=True, name="kolom-update").start()

    def _on_update_found(self, info, manual):
        if not manual and info["version"] == self.settings.get("skipped_version"):
            return
        notes = info["notes"][:500] + ("…" if len(info["notes"]) > 500 else "")
        text = (f"নতুন সংস্করণ v{info['version']} এসেছে (আপনার v{APP_VERSION})।\n\n"
                + (notes + "\n\n" if notes else "")
                + "এখনই আপডেট করবেন? অ্যাপ নিজেই বন্ধ হয়ে নতুন সংস্করণে আবার চালু "
                  "হবে; আপনার সেটিংস ও শেখা শব্দ থাকবে।")
        if self.ask(text):
            self._start_download(info)
        elif not manual:
            self.settings["skipped_version"] = info["version"]
            self.save()

    def _start_download(self, info):
        dlg = W.ProgressDialog(f"v{info['version']} ডাউনলোড হচ্ছে…")
        self._update_dialog = dlg
        dlg.show()

        def work():
            try:
                path = updater.download(info, progress=lambda p: self.events.put(
                    ("update_progress", p)))
                self.events.put(("update_ready", path))
            except updater.UpdateError as exc:
                self.events.put(("update_progress", -1))
                self.events.put(("update_error", str(exc)))
            except Exception as exc:
                lp = updater.log_update_error("update download crashed", exc)
                self.events.put(("update_progress", -1))
                self.events.put(("update_error", detailed_error(
                    "আপডেট ব্যর্থ হয়েছে।", exc, lp)))

        threading.Thread(target=work, daemon=True, name="kolom-download").start()

    def _update_progress(self, percent):
        dlg = self._update_dialog
        if dlg is None:
            return
        if percent < 0:
            dlg.done(0)
            self._update_dialog = None
        else:
            dlg.set_percent(percent)

    def _install_update(self, path):
        if self._update_dialog is not None:
            self._update_dialog.done(0)
            self._update_dialog = None
        self._updating = True
        try:
            updater.launch_installer(path)
        except Exception as exc:
            lp = updater.log_update_error(
                f"helper spawn failed; staying on v{APP_VERSION}", exc)
            self.warn(detailed_error("ইনস্টলার চালু করা যায়নি।", exc, lp))
            self._updating = False
            return
        updater.log_update("app hard-exiting for update helper")
        updater.hard_exit(cleanup=self.cleanup_before_exit)

    # ======================================================================
    # Tray
    # ======================================================================
    def _build_tray_menu(self):
        import pystray
        put = self.events.put
        return pystray.Menu(
            *[pystray.MenuItem(
                MODE_LABELS_BN[mode],
                (lambda m: lambda icon, item: put(("set_mode", m)))(mode),
                checked=(lambda m: lambda item: self.controller.mode == m)(mode),
                radio=True) for mode in self.enabled_modes()],
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("টপ বার দেখাও/লুকাও",
                             lambda icon, item: put(("topbar_toggle", None)),
                             checked=lambda item: bool(
                                 self.settings.get("topbar", True))),
            pystray.MenuItem("ভয়েস টাইপিং (Ctrl+Alt+V)",
                             lambda icon, item: put(("voice_toggle", None)),
                             checked=lambda item: self.voice_engine.recording),
            pystray.MenuItem("লেআউট চার্ট",
                             lambda icon, item: put(("open", "chart"))),
            pystray.MenuItem("কনভার্টার (ইউনিকোড ↔ বিজয়)",
                             lambda icon, item: put(("open", "converter"))),
            pystray.MenuItem("সেটিংস",
                             lambda icon, item: put(("open", "settings"))),
            pystray.MenuItem("আপডেট চেক করুন",
                             lambda icon, item: put(("update_check", True))),
            pystray.MenuItem("Windows চালুর সঙ্গে অটো-স্টার্ট",
                             lambda icon, item: put(("autostart", None)),
                             checked=lambda item: autostart_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(f"ডেভেলপার: {DEVELOPER_NAME}",
                             lambda icon, item: webbrowser.open(DEVELOPER_URL)),
            pystray.MenuItem("বের হোন", lambda icon, item: put(("quit", None))))

    def _run_tray(self):
        try:
            import pystray
            self.tray = pystray.Icon(
                "kolom-keyboard", tray_image(self.controller.mode),
                f"{APP_NAME_BN} — {MODE_LABELS_BN[self.controller.mode]}",
                self._build_tray_menu())
            self.tray.run()
        except Exception as exc:
            lp = log_app_error("tray icon crashed", exc)
            self.events.put(("error", detailed_error(
                "সিস্টেম ট্রে আইকন চালু হয়নি।", exc, lp)))

    def refresh_tray(self):
        if self.tray:
            try:
                self.tray.icon = tray_image(self.controller.mode)
                self.tray.title = (f"{APP_NAME_BN} — "
                                   f"{MODE_LABELS_BN[self.controller.mode]}")
                self.tray.menu = self._build_tray_menu()
                self.tray.update_menu()
            except Exception:
                pass


def main():
    if "--self-test" in sys.argv:
        from selftest import run_self_test
        return run_self_test()[0]
    if sys.platform != "win32":
        print("Kolom Keyboard is a Windows app.")
        return 1
    try:
        sys.setswitchinterval(0.001)
    except Exception:
        pass
    import app as legacy
    if not legacy._single_instance():
        if "--background" not in sys.argv:
            try:
                import ctypes
                ctypes.WinDLL("user32").MessageBoxW(
                    None, "কলম Keyboard ইতিমধ্যে চলছে (সিস্টেম ট্রে দেখুন)।",
                    APP_NAME_BN, 0x40)
            except Exception:
                pass
        return 0
    try:
        qapp = QApplication(sys.argv)
        qapp.setQuitOnLastWindowClosed(False)
        qapp.setApplicationName(APP_NAME_BN)
        qapp.setStyle("Fusion")
        try:
            qapp.setWindowIcon(QIcon(os.path.join(_base_dir(), "kolom.ico")))
        except Exception:
            pass
        app = KolomQtApp(qapp)
    except Exception as exc:
        log_app_error("Qt UI failed to start; using classic UI", exc)
        return _classic_fallback(legacy)
    try:
        return app.run()
    except Exception as exc:
        log_path = log_app_error("app startup crashed", exc)
        try:
            import ctypes
            ctypes.WinDLL("user32").MessageBoxW(
                None, detailed_error("কলম Keyboard চালু হতে পারেনি।", exc, log_path),
                APP_NAME_BN, 0x10)
        except Exception:
            pass
        return 1


def _classic_fallback(legacy):
    try:
        legacy.KolomApp().run()
        return 0
    except Exception as exc:
        log_app_error("classic UI crashed too", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

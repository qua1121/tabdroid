"""Main multi-tab Qt6 window for TabDroid."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QTabWidget,
    QToolBar,
    QToolButton,
)

from tabdroid.config import AppConfig
from tabdroid.core.device_manager import DeviceManager
from tabdroid.core.display_guard import DisplayStateGuard
from tabdroid.core.session import DeviceSession
from tabdroid.ui.device_tab import DeviceTab
from tabdroid.ui.pairing_dialog import PairingDialog
from tabdroid.ui.settings_dialog import SettingsDialog


class ClipboardSyncCoordinator:
    """Manages bidirectional PC <-> Android clipboard sync with echo/loop suppression."""

    def __init__(self) -> None:
        self._last_synced_from_device: str | None = None
        self._suppress_pc_until: float = 0.0

    def should_forward_pc_change(self, text: str, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        if not text:
            return False
        if ts < self._suppress_pc_until:
            return False
        if text == self._last_synced_from_device:
            return False
        return True

    def mark_received_from_device(self, text: str, current_pc_text: str, now: float | None = None) -> bool:
        """Record text received from device; returns True if PC clipboard should be updated."""
        ts = time.monotonic() if now is None else now
        if not text or text == current_pc_text:
            self._last_synced_from_device = text
            return False
        self._last_synced_from_device = text
        self._suppress_pc_until = ts + 0.5
        return True

    def mark_restore_pc_clipboard(self, text: str, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        self._last_synced_from_device = text
        self._suppress_pc_until = ts + 0.5


class MainWindow(QMainWindow):
    """Multi-tab Android device viewer and controller main window."""

    def __init__(
        self,
        config: AppConfig,
        device_manager: DeviceManager,
        display_guard: DisplayStateGuard,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._dm = device_manager
        self._display_guard = display_guard
        self._clipboard_coord = ClipboardSyncCoordinator()

        self.setWindowTitle("TabDroid — 멀티탭 안드로이드 제어")
        self.resize(1040, 760)

        self._build_toolbar()
        self._build_tabs()
        self._setup_shortcuts()

        # Recover orphaned snapshots on startup & whenever a device comes back online
        self._dm.device_appeared_online.connect(self._on_device_online)

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_pc_clipboard_changed)

        self.add_new_tab()

    def _build_toolbar(self) -> None:
        tb = QToolBar("주 도구 모음", self)
        tb.setMovable(False)
        self.addToolBar(tb)

        act_new_tab = QAction("+ 새 탭", self)
        act_new_tab.triggered.connect(self.add_new_tab)
        tb.addAction(act_new_tab)

        act_pair = QAction("Wi-Fi 페어링", self)
        act_pair.triggered.connect(self.open_pairing_dialog)
        tb.addAction(act_pair)

        act_settings = QAction("설정", self)
        act_settings.triggered.connect(self.open_settings_dialog)
        tb.addAction(act_settings)

    def _build_tabs(self) -> None:
        self._tabs = QTabWidget(self)
        self._tabs.setTabsClosable(True)
        self._tabs.setMovable(True)
        self._tabs.setDocumentMode(True)
        self._tabs.tabCloseRequested.connect(self.close_tab_at)

        plus_btn = QToolButton(self._tabs)
        plus_btn.setText("+")
        plus_btn.setToolTip("새 탭 추가 (Ctrl+T)")
        plus_btn.clicked.connect(self.add_new_tab)
        self._tabs.setCornerWidget(plus_btn, Qt.Corner.TopRightCorner)

        self.setCentralWidget(self._tabs)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+T"), self, activated=self.add_new_tab)
        QShortcut(QKeySequence("Ctrl+W"), self, activated=self._close_current_tab)
        QShortcut(QKeySequence("Ctrl+Tab"), self, activated=self._next_tab)

    def add_new_tab(self) -> DeviceTab:
        tab = DeviceTab(self._dm, self._config, self._display_guard, self)
        idx = self._tabs.addTab(tab, "새 기기 연결")
        tab.title_changed.connect(lambda title, w=tab: self._update_tab_title(w, title))
        tab.switch_to_tab_requested.connect(self._switch_to_tab_id)
        tab.pairing_requested.connect(self.open_pairing_dialog)
        tab.device_clipboard_received.connect(self._on_device_clipboard_received)
        tab.ime_clipboard_restore_requested.connect(self._on_ime_clipboard_restore)
        self._tabs.setCurrentIndex(idx)
        return tab

    def _update_tab_title(self, tab_widget: DeviceTab, title: str) -> None:
        idx = self._tabs.indexOf(tab_widget)
        if idx >= 0:
            self._tabs.setTabText(idx, title)

    def _switch_to_tab_id(self, target_tab_id: str) -> None:
        for i in range(self._tabs.count()):
            w = self._tabs.widget(i)
            if isinstance(w, DeviceTab) and w.tab_id == target_tab_id:
                self._tabs.setCurrentIndex(i)
                return

    def close_tab_at(self, index: int) -> None:
        w = self._tabs.widget(index)
        if isinstance(w, DeviceTab):
            w.disconnect_session(wait_cleanup=True)
        if self._tabs.count() <= 1:
            # Keep at least one empty selector tab open unless window is closing
            return
        self._tabs.removeTab(index)
        if w is not None:
            w.deleteLater()

    def _close_current_tab(self) -> None:
        idx = self._tabs.currentIndex()
        if idx >= 0:
            self.close_tab_at(idx)

    def _next_tab(self) -> None:
        count = self._tabs.count()
        if count > 1:
            self._tabs.setCurrentIndex((self._tabs.currentIndex() + 1) % count)

    def open_pairing_dialog(self) -> None:
        dlg = PairingDialog(self._dm, self)
        dlg.exec()

    def open_settings_dialog(self) -> None:
        dlg = SettingsDialog(self._config, self)
        dlg.exec()

    # --- Clipboard Synchronization ---

    def _current_active_session(self) -> DeviceSession | None:
        w = self._tabs.currentWidget()
        if isinstance(w, DeviceTab):
            return w.active_session
        return None

    def _on_pc_clipboard_changed(self) -> None:
        if not self._config.clipboard_autosync:
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        text = clipboard.text()
        if not self._clipboard_coord.should_forward_pc_change(text):
            return
        session = self._current_active_session()
        if session is not None:
            session.send_clipboard_to_device(text)

    def _on_device_clipboard_received(self, session: DeviceSession, text: str) -> None:
        if not self._config.clipboard_autosync:
            return
        if session is not self._current_active_session():
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        if self._clipboard_coord.mark_received_from_device(text, clipboard.text()):
            clipboard.setText(text)

    def _on_ime_clipboard_restore(self, session: DeviceSession, prev_text: str) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        self._clipboard_coord.mark_restore_pc_clipboard(prev_text)
        clipboard.setText(prev_text)

    def _on_device_online(self, serial: str) -> None:
        self._display_guard.recover_orphaned_snapshots({serial})

    def shutdown_all_sessions(self) -> None:
        for i in range(self._tabs.count()):
            w = self._tabs.widget(i)
            if isinstance(w, DeviceTab):
                w.disconnect_session(wait_cleanup=True)
        self._dm.stop()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.shutdown_all_sessions()
        event.accept()

"""Per-tab view managing device selection, live control session, and file transfer UI."""

from __future__ import annotations

import threading
import uuid

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tabdroid.config import AppConfig, RESOLUTION_PRESETS
from tabdroid.core.device_manager import DeviceInfo, DeviceManager
from tabdroid.core.display_guard import DisplayStateGuard
from tabdroid.core.file_transfer import FileTransferWorker
from tabdroid.core.scrcpy_protocol import (
    AKEYCODE_APP_SWITCH,
    AKEYCODE_BACK,
    AKEYCODE_HOME,
    AKEY_EVENT_ACTION_DOWN,
    AKEY_EVENT_ACTION_UP,
)
from tabdroid.core.session import DeviceSession
from tabdroid.ui.screen_canvas import ScreenCanvas


class DeviceTab(QWidget):
    """Single tab allowing device selection by friendly name and independent screen control."""

    title_changed = Signal(str)
    switch_to_tab_requested = Signal(str)  # target tab_id
    pairing_requested = Signal()
    device_clipboard_received = Signal(object, str)  # session, text
    ime_clipboard_restore_requested = Signal(object, str)  # session, text
    _wifi_connect_done = Signal(bool, str, object)  # ok, msg, DeviceInfo

    def __init__(
        self,
        device_manager: DeviceManager,
        config: AppConfig,
        display_guard: DisplayStateGuard,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.tab_id = uuid.uuid4().hex[:12]
        self._dm = device_manager
        self._config = config
        self._display_guard = display_guard

        self._session: DeviceSession | None = None
        self._finishing_sessions: list[DeviceSession] = []
        self._claimed_serial: str | None = None
        self._connected_device: DeviceInfo | None = None
        self._connected_name: str = ""
        self._resolution_preset: str = config.resolution_preset
        self._use_samsung_dex: bool = False
        self._pending_reconnect_device: DeviceInfo | None = None
        self._devices: list[DeviceInfo] = []
        self._transfer_worker: FileTransferWorker | None = None

        self._stack = QStackedWidget(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._stack)

        self._build_selector_page()
        self._build_control_page()

        self._dm.devices_changed.connect(self._on_devices_changed)
        self._wifi_connect_done.connect(self._on_wifi_connect_done)
        self._on_devices_changed(self._dm.get_devices())

    # --- Page 0: Device Selector ---

    def _build_selector_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        header = QLabel("<b>제어할 안드로이드 기기를 선택하세요</b>")
        header.setStyleSheet("font-size: 16px;")
        layout.addWidget(header)

        sub = QLabel(
            "USB 또는 같은 Wi-Fi(무선 디버깅)에 연결된 기기의 이름이 아래에 표시됩니다. "
            "더블클릭하거나 선택 후 '연결'을 누르세요."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #64748B;")
        layout.addWidget(sub)

        self._device_list = QListWidget()
        self._device_list.setAlternatingRowColors(True)
        self._device_list.setStyleSheet("QListWidget::item { padding: 10px 8px; }")
        self._device_list.itemDoubleClicked.connect(lambda _: self._connect_selected())
        self._device_list.itemSelectionChanged.connect(self._update_selector_buttons)
        layout.addWidget(self._device_list, 1)

        self._selector_status = QLabel("")
        self._selector_status.setStyleSheet("color: #64748B;")
        layout.addWidget(self._selector_status)

        btn_row = QHBoxLayout()
        self._refresh_btn = QPushButton("새로고침")
        self._refresh_btn.clicked.connect(self._dm.refresh_now)
        self._pair_btn = QPushButton("Wi-Fi 기기 페어링...")
        self._pair_btn.clicked.connect(self.pairing_requested.emit)
        btn_row.addWidget(self._refresh_btn)
        btn_row.addWidget(self._pair_btn)
        btn_row.addStretch()

        res_label = QLabel("화면 해상도:")
        self._selector_res_combo = QComboBox()
        for key, label, _ in RESOLUTION_PRESETS:
            self._selector_res_combo.addItem(label, key)
        idx = self._selector_res_combo.findData(self._resolution_preset)
        if idx >= 0:
            self._selector_res_combo.setCurrentIndex(idx)
        self._selector_res_combo.currentIndexChanged.connect(
            lambda _: self._set_resolution_preset(self._selector_res_combo.currentData(), reconnect=False)
        )
        btn_row.addWidget(res_label)
        btn_row.addWidget(self._selector_res_combo)

        self._connect_btn = QPushButton("선택한 기기 연결")
        self._connect_btn.setEnabled(False)
        self._connect_btn.clicked.connect(self._connect_selected)
        btn_row.addWidget(self._connect_btn)
        layout.addLayout(btn_row)

        self._stack.addWidget(page)

    # --- Page 1: Active Control View ---

    def _build_control_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Top control bar
        bar = QWidget()
        bar.setStyleSheet("background-color: #1E293B; color: #F8FAFC; padding: 4px;")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(8)

        self._active_title = QLabel("연결 중...")
        self._active_title.setStyleSheet("font-weight: bold;")
        bar_layout.addWidget(self._active_title)
        bar_layout.addStretch()

        self._toolbar_res_combo = QComboBox()
        self._toolbar_res_combo.setStyleSheet("background-color: #334155; color: #F8FAFC; padding: 3px 6px;")
        for key, label, _ in RESOLUTION_PRESETS:
            self._toolbar_res_combo.addItem(label, key)
        idx = self._toolbar_res_combo.findData(self._resolution_preset)
        if idx >= 0:
            self._toolbar_res_combo.setCurrentIndex(idx)
        self._toolbar_res_combo.currentIndexChanged.connect(
            lambda _: self._set_resolution_preset(self._toolbar_res_combo.currentData(), reconnect=True)
        )
        bar_layout.addWidget(self._toolbar_res_combo)

        self._btn_back = QPushButton("뒤로")
        self._btn_home = QPushButton("홈")
        self._btn_recent = QPushButton("최근 앱")
        self._btn_rotate = QPushButton("회전")
        self._btn_dex_mode = QPushButton("Samsung DeX")
        self._btn_dex_mode.setVisible(False)
        self._btn_display_mode = QPushButton("화면 끄기 ↔ 최소 밝기")
        self._btn_disconnect = QPushButton("연결 해제")
        self._btn_disconnect.setStyleSheet("background-color: #DC2626; color: white; padding: 4px 10px;")

        for b in (
            self._btn_back,
            self._btn_home,
            self._btn_recent,
            self._btn_rotate,
            self._btn_dex_mode,
            self._btn_display_mode,
        ):
            b.setStyleSheet("background-color: #334155; color: #F8FAFC; padding: 4px 8px;")
            bar_layout.addWidget(b)
        bar_layout.addWidget(self._btn_disconnect)

        self._btn_back.clicked.connect(lambda: self._send_nav_key(AKEYCODE_BACK))
        self._btn_home.clicked.connect(lambda: self._send_nav_key(AKEYCODE_HOME))
        self._btn_recent.clicked.connect(lambda: self._send_nav_key(AKEYCODE_APP_SWITCH))
        self._btn_rotate.clicked.connect(lambda: self._session.rotate_device() if self._session else None)
        self._btn_dex_mode.clicked.connect(self._toggle_dex_mode)
        self._btn_display_mode.clicked.connect(self._toggle_display_mode)
        self._btn_disconnect.clicked.connect(self.disconnect_session)

        layout.addWidget(bar)

        self._canvas = ScreenCanvas(page)
        self._canvas.files_dropped.connect(self._on_files_dropped)
        layout.addWidget(self._canvas, 1)

        # Bottom status + file transfer bar
        footer = QWidget()
        footer.setStyleSheet("background-color: #0F172A; color: #CBD5E1;")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(10, 4, 10, 4)

        self._status_label = QLabel("대기 중")
        footer_layout.addWidget(self._status_label, 1)

        self._transfer_bar = QProgressBar()
        self._transfer_bar.setMaximumWidth(220)
        self._transfer_bar.setVisible(False)
        footer_layout.addWidget(self._transfer_bar)

        layout.addWidget(footer)
        self._stack.addWidget(page)

    # --- Device List & Selection ---

    @property
    def active_session(self) -> DeviceSession | None:
        return self._session

    def _on_devices_changed(self, devices: list[DeviceInfo]) -> None:
        self._devices = list(devices)
        selected_serial = self._current_selected_serial()
        self._device_list.clear()

        if not devices:
            placeholder = QListWidgetItem("연결되거나 탐색된 안드로이드 기기가 없습니다. (USB 디버깅 또는 Wi-Fi 페어링 확인)")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self._device_list.addItem(placeholder)
            self._connect_btn.setEnabled(False)
            return

        reselect_row = -1
        for idx, dev in enumerate(devices):
            badge = "[Wi-Fi]" if dev.connection_type == "wifi" else "[USB]"
            dex_badge = " [Samsung DeX]" if dev.supports_samsung_dex else ""
            owner = self._dm.get_claiming_tab(dev.serial)
            if owner is not None and owner != self.tab_id:
                suffix = " — (다른 탭에서 연결 중)"
            elif dev.state == "unauthorized":
                suffix = " — (기기 화면에서 USB 디버깅 허용 필요)"
            elif dev.state == "offline":
                suffix = " — (오프라인)"
            elif dev.state == "discovered_wifi":
                suffix = " — (Wi-Fi 자동 탐색됨 · 클릭하여 연결)"
            else:
                suffix = " — (연결 가능)"

            label = f"{badge}{dex_badge}  {dev.display_name}   ({dev.serial}){suffix}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, idx)
            self._device_list.addItem(item)
            if selected_serial and dev.serial == selected_serial:
                reselect_row = idx

        if reselect_row >= 0:
            self._device_list.setCurrentRow(reselect_row)
        self._update_selector_buttons()

    def _current_selected_serial(self) -> str | None:
        row = self._device_list.currentRow()
        if 0 <= row < len(self._devices):
            return self._devices[row].serial
        return None

    def _selected_device(self) -> DeviceInfo | None:
        item = self._device_list.currentItem()
        if not item:
            return None
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is None or not (0 <= idx < len(self._devices)):
            return None
        return self._devices[idx]

    def _update_selector_buttons(self) -> None:
        dev = self._selected_device()
        if dev is None:
            self._connect_btn.setEnabled(False)
            return
        owner = self._dm.get_claiming_tab(dev.serial)
        if owner is not None and owner != self.tab_id:
            self._connect_btn.setText("연결된 탭으로 이동")
            self._connect_btn.setEnabled(True)
        elif dev.state in ("device", "discovered_wifi"):
            self._connect_btn.setText("선택한 기기 연결")
            self._connect_btn.setEnabled(True)
        else:
            self._connect_btn.setText("선택한 기기 연결")
            self._connect_btn.setEnabled(False)

    def _connect_selected(self) -> None:
        dev = self._selected_device()
        if dev is None:
            return

        owner = self._dm.get_claiming_tab(dev.serial)
        if owner is not None and owner != self.tab_id:
            self.switch_to_tab_requested.emit(owner)
            return

        if dev.state == "discovered_wifi":
            self._connect_btn.setEnabled(False)
            self._selector_status.setText(f"{dev.display_name} 에 Wi-Fi로 연결하는 중...")

            def _connect_worker() -> None:
                ok, msg = self._dm.adb.connect(dev.host, dev.port)
                self._dm.refresh_now()
                self._wifi_connect_done.emit(ok, msg, dev)

            threading.Thread(target=_connect_worker, daemon=True).start()
            return

        if dev.state != "device":
            QMessageBox.warning(self, "연결 불가", "기기에서 디버깅 권한을 허용한 뒤 다시 시도해 주세요.")
            return

        self._start_session(dev)

    def _on_wifi_connect_done(self, ok: bool, msg: str, dev: DeviceInfo) -> None:
        self._update_selector_buttons()
        if not ok:
            self._selector_status.setText(f"Wi-Fi 연결 실패: {msg}")
            return
        self._selector_status.setText("")
        self._start_session(dev)

    # --- Session Lifecycle ---

    def _start_session(self, dev: DeviceInfo, use_dex_override: bool | None = None) -> None:
        if self._session is not None:
            return
        if not self._dm.claim_device(dev.serial, self.tab_id):
            owner = self._dm.get_claiming_tab(dev.serial)
            if owner:
                self.switch_to_tab_requested.emit(owner)
            return

        self._claimed_serial = dev.serial
        self._connected_device = dev
        self._connected_name = dev.display_name
        if use_dex_override is not None:
            self._use_samsung_dex = use_dex_override and dev.supports_samsung_dex
        elif self._resolution_preset == "dex":
            self._use_samsung_dex = True
        else:
            self._use_samsung_dex = dev.supports_samsung_dex and self._config.samsung_dex_enabled and self._resolution_preset == "auto"

        if self._use_samsung_dex and self._resolution_preset != "dex":
            self._sync_resolution_combos("dex")

        self._btn_dex_mode.setVisible(dev.supports_samsung_dex)
        self._btn_dex_mode.setText("DeX → 일반 화면" if self._use_samsung_dex else "일반 → Samsung DeX")

        session = DeviceSession(
            adb=self._dm.adb,
            serial=dev.serial,
            config=self._config,
            display_guard=self._display_guard,
            resolution_preset=self._resolution_preset,
            use_samsung_dex=self._use_samsung_dex,
            parent=self,
        )
        self._session = session
        self._canvas.set_session(session)

        session.connected.connect(self._on_session_connected)
        session.frame_ready.connect(self._canvas.update_frame)
        session.video_size_changed.connect(self._on_video_size_changed)
        session.display_mode_changed.connect(self._on_display_mode_changed)
        session.device_clipboard_received.connect(lambda text: self.device_clipboard_received.emit(session, text))
        session.ime_clipboard_restore_requested.connect(
            lambda text: self.ime_clipboard_restore_requested.emit(session, text)
        )
        session.error_occurred.connect(self._on_session_error)
        session.disconnected.connect(self._on_session_disconnected)
        session.cleanup_finished.connect(lambda ok, s=session: self._on_session_cleanup_finished(s, ok))

        badge = "Wi-Fi" if dev.connection_type == "wifi" else "USB"
        self._active_title.setText(f"{dev.display_name} [{badge}]")
        self._status_label.setText("세션을 시작하고 화면을 연결하는 중...")
        self.title_changed.emit(f"{dev.display_name} ({badge})")
        self._stack.setCurrentIndex(1)
        self._canvas.setFocus()
        session.start()

    def _on_session_connected(self, serial: str, effective_mode: str) -> None:
        self._update_display_mode_button(effective_mode)
        mode_text = "물리 화면 꺼짐" if effective_mode == "off" else "최소 밝기 적용"
        lock_text = " · 자동 잠금 방지 활성" if self._config.prevent_auto_lock else ""
        dex_text = (
            f"Samsung DeX (Display #{self._session.active_display_id}) · "
            if self._session and self._session.use_samsung_dex
            else ""
        )
        self._status_label.setText(f"{dex_text}연결됨 · {mode_text}{lock_text} · 파일 드래그 앤 드롭 지원")

    def _toggle_dex_mode(self) -> None:
        if not self._session or not self._connected_device:
            return
        next_preset = "auto" if self._use_samsung_dex else "dex"
        self._set_resolution_preset(next_preset, reconnect=True)

    def _on_video_size_changed(self, w: int, h: int) -> None:
        mode = self._session.applied_display_mode if self._session else "none"
        mode_text = "화면 꺼짐" if mode == "off" else "최소 밝기"
        self._status_label.setText(f"해상도 {w}x{h} · {mode_text}")

    def _on_display_mode_changed(self, mode: str, notice: str) -> None:
        self._update_display_mode_button(mode)
        if notice:
            self._status_label.setText(notice)

    def _update_display_mode_button(self, mode: str) -> None:
        if mode == "off":
            self._btn_display_mode.setText("화면: 꺼짐 (최소 밝기로 전환)")
        else:
            self._btn_display_mode.setText("화면: 최소 밝기 (끄기로 전환)")

    def _toggle_display_mode(self) -> None:
        if not self._session:
            return
        next_mode = "min_brightness" if self._session.applied_display_mode == "off" else "off"
        effective = self._session.switch_display_mode(next_mode)
        mode_text = "물리 화면 꺼짐" if effective == "off" else "최소 밝기 적용"
        self._status_label.setText(f"화면 모드 변경됨: {mode_text}")

    def _send_nav_key(self, keycode: int) -> None:
        if not self._session:
            return
        self._session.inject_keycode(AKEY_EVENT_ACTION_DOWN, keycode)
        self._session.inject_keycode(AKEY_EVENT_ACTION_UP, keycode)
        self._canvas.setFocus()

    def _on_session_error(self, msg: str) -> None:
        self._status_label.setText(f"오류: {msg}")

    def _sync_resolution_combos(self, preset: str) -> None:
        self._resolution_preset = preset
        for combo in (self._selector_res_combo, self._toolbar_res_combo):
            idx = combo.findData(preset)
            if idx >= 0 and combo.currentIndex() != idx:
                combo.blockSignals(True)
                combo.setCurrentIndex(idx)
                combo.blockSignals(False)

    def _set_resolution_preset(self, preset: str, reconnect: bool) -> None:
        if not preset or preset == self._resolution_preset:
            return
        self._sync_resolution_combos(preset)
        self._use_samsung_dex = preset == "dex"

        if reconnect and self._session is not None and self._connected_device is not None:
            self._pending_reconnect_device = self._connected_device
            self._status_label.setText("해상도/모드 변경을 적용하기 위해 다시 연결하는 중...")
            self._session.stop("해상도 변경을 위해 재연결 중...", wait_cleanup=True)

    def _on_session_cleanup_finished(self, session: DeviceSession, restored_ok: bool) -> None:
        if session in self._finishing_sessions:
            self._finishing_sessions.remove(session)
        if self._session is None and self._pending_reconnect_device is None:
            if restored_ok:
                self._selector_status.setText("연결이 깔끔하게 종료되었습니다. 보조 디스플레이와 화면 설정이 복원되었습니다.")
            else:
                self._selector_status.setText(
                    "연결이 종료되었습니다. 기기가 다시 연결되면 남은 보조 디스플레이와 화면 설정이 자동 복구됩니다."
                )

    def _on_session_disconnected(self, reason: str) -> None:
        self._canvas.set_session(None)
        if self._session is not None and self._session not in self._finishing_sessions:
            self._finishing_sessions.append(self._session)
        if self._claimed_serial:
            self._dm.release_device(self._claimed_serial, self.tab_id)
            self._claimed_serial = None
        self._session = None
        self._connected_device = None
        self._connected_name = ""

        pending = self._pending_reconnect_device
        self._pending_reconnect_device = None
        if pending is not None:
            use_dex = self._use_samsung_dex
            QTimer.singleShot(150, lambda d=pending, dex=use_dex: self._start_session(d, use_dex_override=dex))
            return

        self.title_changed.emit("새 기기 연결")
        self._selector_status.setText(reason)
        self._stack.setCurrentIndex(0)
        self._on_devices_changed(self._dm.get_devices())

    def disconnect_session(self, wait_cleanup: bool = False) -> None:
        self._pending_reconnect_device = None
        if self._session is not None:
            self._status_label.setText("연결 해제 및 보조 디스플레이·화면 복구 중...")
            self._session.stop(
                "연결 해제 중... 보조 디스플레이와 기기 화면 설정을 정리하고 있습니다.",
                wait_cleanup=wait_cleanup,
            )
        if wait_cleanup:
            for finishing in list(self._finishing_sessions):
                finishing.stop(wait_cleanup=True)

    # --- Drag & Drop File Transfer ---

    def _on_files_dropped(self, paths: list[str]) -> None:
        if not self._session or not self._claimed_serial:
            return
        if self._transfer_worker and self._transfer_worker.isRunning():
            QMessageBox.information(self, "전송 중", "현재 파일 전송이 진행 중입니다. 잠시 후 다시 시도해 주세요.")
            return

        worker = FileTransferWorker(
            adb=self._dm.adb,
            serial=self._claimed_serial,
            file_paths=paths,
            remote_dir=self._config.download_dir,
            scan_file_fn=self._session.scan_file,
            parent=self,
        )
        self._transfer_worker = worker
        self._transfer_bar.setValue(0)
        self._transfer_bar.setVisible(True)

        worker.file_started.connect(
            lambda name, idx, total: self._status_label.setText(f"파일 전송 중 ({idx}/{total}): {name} → Download/")
        )
        worker.progress_changed.connect(self._transfer_bar.setValue)
        worker.file_finished.connect(
            lambda name, ok, msg: self._status_label.setText(f"{name}: {msg}")
        )
        worker.all_finished.connect(self._on_transfer_finished)
        worker.start()

    def _on_transfer_finished(self, succeeded: int, total: int) -> None:
        self._transfer_bar.setVisible(False)
        self._status_label.setText(f"파일 전송 완료: {succeeded}/{total}개 → 내장 저장공간 Download 폴더")
        self._transfer_worker = None

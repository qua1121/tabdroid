"""Android 11+ Wi-Fi Wireless Debugging pairing dialog with mDNS discovery."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from tabdroid.core.device_manager import DeviceManager
from tabdroid.core.mdns_discovery import MdnsEndpoint


class PairingDialog(QDialog):
    """Guides users through Android 11+ wireless debugging pairing and connection."""

    _pair_finished = Signal(bool, str, str)  # success, message, host

    def __init__(self, device_manager: DeviceManager, parent=None) -> None:
        super().__init__(parent)
        self._dm = device_manager
        self._endpoints: list[MdnsEndpoint] = []

        self.setWindowTitle("Wi-Fi 무선 디버깅 페어링")
        self.resize(480, 440)

        layout = QVBoxLayout(self)

        guide = QLabel(
            "1. 안드로이드 기기에서 <b>설정 → 개발자 옵션 → 무선 디버깅</b>을 켭니다.<br>"
            "2. <b>'페어링 코드로 기기 페어링'</b>을 누르면 아래 목록에 기기가 자동으로 나타납니다.<br>"
            "3. 기기를 선택하고 화면에 표시된 <b>6자리 페어링 코드</b>를 입력하세요."
        )
        guide.setWordWrap(True)
        layout.addWidget(guide)

        # Discovered mDNS pairing devices
        disc_box = QGroupBox("자동 탐색된 페어링 대기 기기 (mDNS)")
        disc_layout = QVBoxLayout(disc_box)
        self._list = QListWidget()
        self._list.itemClicked.connect(self._on_endpoint_clicked)
        disc_layout.addWidget(self._list)
        layout.addWidget(disc_box)

        # Manual/selected fields
        form_box = QGroupBox("페어링 정보 입력")
        form = QFormLayout(form_box)
        self._host_edit = QLineEdit()
        self._host_edit.setPlaceholderText("예: 192.168.0.15")
        self._port_edit = QLineEdit()
        self._port_edit.setPlaceholderText("예: 37123 (페어링 포트)")
        self._code_edit = QLineEdit()
        self._code_edit.setPlaceholderText("6자리 숫자 코드")
        self._code_edit.setMaxLength(12)
        form.addRow("IP 주소:", self._host_edit)
        form.addRow("페어링 포트:", self._port_edit)
        form.addRow("페어링 코드:", self._code_edit)
        layout.addWidget(form_box)

        # Optional direct connect IP:port section
        direct_box = QGroupBox("이미 페어링된 기기 직접 연결 (선택)")
        direct_layout = QHBoxLayout(direct_box)
        self._direct_edit = QLineEdit()
        self._direct_edit.setPlaceholderText("IP:포트 (예: 192.168.0.15:41235)")
        self._direct_btn = QPushButton("직접 연결")
        self._direct_btn.clicked.connect(self._on_direct_connect)
        direct_layout.addWidget(self._direct_edit)
        direct_layout.addWidget(self._direct_btn)
        layout.addWidget(direct_box)

        self._status_label = QLabel("")
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._pair_btn = QPushButton("페어링 및 연결")
        self._pair_btn.setDefault(True)
        self._pair_btn.clicked.connect(self._on_pair_clicked)
        self._close_btn = QPushButton("닫기")
        self._close_btn.clicked.connect(self.reject)
        btn_row.addWidget(self._pair_btn)
        btn_row.addWidget(self._close_btn)
        layout.addLayout(btn_row)

        self._pair_finished.connect(self._handle_pair_result)
        self._dm.pairing_endpoints_changed.connect(self._update_endpoints)
        self._update_endpoints(self._dm.get_pairing_endpoints())

    def _update_endpoints(self, endpoints: list[MdnsEndpoint]) -> None:
        self._endpoints = list(endpoints)
        self._list.clear()
        if not endpoints:
            empty = QListWidgetItem("페어링 대기 중인 기기를 찾는 중...")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self._list.addItem(empty)
            return
        for idx, ep in enumerate(endpoints):
            item = QListWidgetItem(f"{ep.display_name}  ({ep.host}:{ep.port})")
            item.setData(Qt.ItemDataRole.UserRole, idx)
            self._list.addItem(item)
        if not self._host_edit.text().strip():
            self._fill_from_endpoint(endpoints[0])

    def _on_endpoint_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is not None and 0 <= idx < len(self._endpoints):
            self._fill_from_endpoint(self._endpoints[idx])

    def _fill_from_endpoint(self, ep: MdnsEndpoint) -> None:
        self._host_edit.setText(ep.host)
        self._port_edit.setText(str(ep.port))
        self._code_edit.setFocus()

    def _on_pair_clicked(self) -> None:
        host = self._host_edit.text().strip()
        port_s = self._port_edit.text().strip()
        code = self._code_edit.text().strip()
        if not host or not port_s.isdigit() or not code:
            self._status_label.setText("IP 주소, 숫자 포트, 페어링 코드를 모두 입력해 주세요.")
            return

        port = int(port_s)
        self._pair_btn.setEnabled(False)
        self._status_label.setText("페어링 중입니다...")

        def _worker() -> None:
            ok, msg = self._dm.adb.pair(host, port, code)
            if ok:
                # Try connecting immediately to any mDNS connect endpoint matching host
                for ep in self._dm._mdns.get_connect_endpoints():
                    if ep.host == host:
                        self._dm.adb.connect(ep.host, ep.port)
                self._dm.refresh_now()
            self._pair_finished.emit(ok, msg, host)

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_pair_result(self, ok: bool, msg: str, host: str) -> None:
        self._pair_btn.setEnabled(True)
        self._direct_btn.setEnabled(True)
        if ok:
            self._status_label.setText(f"연결 성공! ({host}) — 기기 목록에 곧 표시됩니다.")
        else:
            self._status_label.setText(f"실패: {msg}")

    def _on_direct_connect(self) -> None:
        raw = self._direct_edit.text().strip()
        if ":" not in raw:
            self._status_label.setText("IP:포트 형식으로 입력해 주세요. (예: 192.168.0.15:41235)")
            return
        host, _, port_s = raw.rpartition(":")
        if not port_s.isdigit():
            self._status_label.setText("올바른 포트 번호를 입력해 주세요.")
            return
        self._direct_btn.setEnabled(False)
        self._status_label.setText("연결 중입니다...")

        def _worker() -> None:
            ok, msg = self._dm.adb.connect(host.strip(), int(port_s))
            self._dm.refresh_now()
            self._pair_finished.emit(ok, msg, host.strip())

        threading.Thread(target=_worker, daemon=True).start()

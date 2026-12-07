"""Application settings dialog for TabDroid."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QVBoxLayout,
)

from tabdroid.config import AppConfig, RESOLUTION_PRESETS


class SettingsDialog(QDialog):
    """Configures default screen protection mode, stream quality, and clipboard behavior."""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self._config = config
        self.setWindowTitle("TabDroid 설정")
        self.resize(420, 320)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._display_mode = QComboBox()
        self._display_mode.addItem("물리 화면 끄기 (기본, 미지원 시 최소 밝기)", "off")
        self._display_mode.addItem("최소 밝기로 어둡게 하기", "min_brightness")
        idx = self._display_mode.findData(config.display_mode)
        if idx >= 0:
            self._display_mode.setCurrentIndex(idx)
        form.addRow("연결 중 기기 화면:", self._display_mode)

        self._resolution_preset = QComboBox()
        for key, label, _ in RESOLUTION_PRESETS:
            self._resolution_preset.addItem(label, key)
        idx = self._resolution_preset.findData(config.resolution_preset)
        if idx >= 0:
            self._resolution_preset.setCurrentIndex(idx)
        form.addRow("기본 화면 해상도:", self._resolution_preset)

        self._max_size = QComboBox()
        for label, val in [("원본 해상도", 0), ("1920px", 1920), ("1600px (권장)", 1600), ("1280px", 1280), ("1024px", 1024)]:
            self._max_size.addItem(label, val)
        idx = self._max_size.findData(config.max_size)
        if idx >= 0:
            self._max_size.setCurrentIndex(idx)
        form.addRow("최대 해상도:", self._max_size)

        self._bitrate = QComboBox()
        for label, val in [("4 Mbps (저대역폭)", 4_000_000), ("8 Mbps (권장)", 8_000_000), ("12 Mbps (고화질)", 12_000_000), ("16 Mbps", 16_000_000)]:
            self._bitrate.addItem(label, val)
        idx = self._bitrate.findData(config.video_bit_rate)
        if idx >= 0:
            self._bitrate.setCurrentIndex(idx)
        form.addRow("비디오 비트레이트:", self._bitrate)

        self._fps = QComboBox()
        for fps in (30, 60, 90, 120):
            self._fps.addItem(f"{fps} FPS", fps)
        idx = self._fps.findData(config.max_fps)
        if idx >= 0:
            self._fps.setCurrentIndex(idx)
        form.addRow("최대 FPS:", self._fps)

        self._clipboard_sync = QCheckBox("PC ↔ 안드로이드 클립보드 양방향 동기화")
        self._clipboard_sync.setChecked(config.clipboard_autosync)
        form.addRow("", self._clipboard_sync)

        self._restore_clip = QCheckBox("한글 입력 후 기존 PC 클립보드 복원")
        self._restore_clip.setChecked(config.restore_clipboard_after_ime)
        form.addRow("", self._restore_clip)

        self._prevent_auto_lock = QCheckBox("연결 중 기기 자동 잠금 방지 (15초 보안 정책 대응)")
        self._prevent_auto_lock.setChecked(config.prevent_auto_lock)
        form.addRow("", self._prevent_auto_lock)

        self._samsung_dex = QCheckBox("삼성 기기 연결 시 자동으로 Samsung DeX 사용")
        self._samsung_dex.setChecked(config.samsung_dex_enabled)
        form.addRow("", self._samsung_dex)

        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        self._config.display_mode = self._display_mode.currentData()
        self._config.resolution_preset = self._resolution_preset.currentData()
        self._config.max_size = int(self._max_size.currentData())
        self._config.video_bit_rate = int(self._bitrate.currentData())
        self._config.max_fps = int(self._fps.currentData())
        self._config.clipboard_autosync = self._clipboard_sync.isChecked()
        self._config.restore_clipboard_after_ime = self._restore_clip.isChecked()
        self._config.prevent_auto_lock = self._prevent_auto_lock.isChecked()
        self._config.samsung_dex_enabled = self._samsung_dex.isChecked()
        self._config.save()
        self.accept()

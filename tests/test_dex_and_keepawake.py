"""Unit tests for Keep-Awake (15s MDM policy) and automatic Samsung DeX integration."""

from pathlib import Path

from tabdroid.config import AppConfig
from tabdroid.core.adb_client import AdbClient, parse_scrcpy_displays_output
from tabdroid.core.display_guard import DisplayStateGuard, snapshot_path_for
from tabdroid.core.session import build_scrcpy_server_args


SAMPLE_LIST_DISPLAYS = """[server] INFO: List of displays:
    --display-id=0    (1080x2400)
    --display-id=2    (1920x1080)
"""


def test_parse_scrcpy_displays_output():
    displays = parse_scrcpy_displays_output(SAMPLE_LIST_DISPLAYS)
    assert len(displays) == 2
    assert displays[0].display_id == 0
    assert (displays[0].width, displays[0].height) == (1080, 2400)
    assert displays[1].display_id == 2
    assert (displays[1].width, displays[1].height) == (1920, 1080)


def test_build_scrcpy_server_args_keep_awake_and_modes():
    cfg = AppConfig(prevent_auto_lock=True, max_size=1600, video_bit_rate=8_000_000, max_fps=60)

    # Normal primary display
    cmd_norm = build_scrcpy_server_args("/data/local/tmp/s.jar", "12345678", cfg)
    assert "keep_active=true" in cmd_norm
    assert "stay_awake=true" in cmd_norm
    assert "max_size=1600" in cmd_norm
    assert "power_on=true" in cmd_norm

    # Samsung DeX secondary display
    cmd_dex = build_scrcpy_server_args("/data/local/tmp/s.jar", "12345678", cfg, display_id=2)
    assert "keep_active=true" in cmd_dex
    assert "stay_awake=true" in cmd_dex
    assert "display_id=2" in cmd_dex
    assert "power_on=false" in cmd_dex
    assert "new_display=" not in cmd_dex

    # Auto-lock prevention disabled
    cfg_off = AppConfig(prevent_auto_lock=False)
    cmd_off = build_scrcpy_server_args("/data/local/tmp/s.jar", "12345678", cfg_off, new_display_size="1280x720")
    assert "keep_active=true" not in cmd_off
    assert "stay_awake=true" not in cmd_off
    assert "new_display=1280x720" in cmd_off


class _FakeOverlayAdb(AdbClient):
    def __init__(self, initial_overlay: str | None = None) -> None:
        super().__init__(adb_path="/usr/bin/adb")
        self.overlay = initial_overlay
        self.brightness = 120
        self.brightness_mode = 1

    def shell(self, serial: str, command, timeout: float = 5.0):
        cmd = " ".join(command) if isinstance(command, list) else command
        if "settings get global overlay_display_devices" in cmd:
            return 0, f"{self.overlay if self.overlay is not None else 'null'}\n", ""
        if "settings put global overlay_display_devices" in cmd:
            self.overlay = cmd.split()[-1]
            return 0, "", ""
        if "settings delete global overlay_display_devices" in cmd:
            self.overlay = None
            return 0, "", ""
        if "settings get system screen_brightness_mode" in cmd:
            return 0, f"{self.brightness_mode}\n", ""
        if "settings get system screen_brightness" in cmd:
            return 0, f"{self.brightness}\n", ""
        if "settings put system screen_brightness_mode" in cmd:
            self.brightness_mode = int(cmd.split()[-1])
            return 0, "", ""
        if "settings put system screen_brightness" in cmd:
            self.brightness = int(cmd.split()[-1])
            return 0, "", ""
        if "dumpsys power" in cmd:
            return 0, "mWakefulness=Awake\n", ""
        return 0, "", ""


def test_display_guard_overlay_enable_restore_and_orphan_recovery(tmp_path: Path):
    adb = _FakeOverlayAdb(initial_overlay=None)
    guard = DisplayStateGuard(adb, snapshots_dir=tmp_path)

    snap = guard.capture_snapshot("SAMSUNG1")
    assert snap.original_overlay_display_devices is None
    assert snap.managed_overlay is False

    assert guard.enable_simulated_secondary_display(snap, "1920x1080/320,secure") is True
    assert adb.overlay == "1920x1080/320,secure"
    assert snap.managed_overlay is True

    guard.restore(snap)
    assert adb.overlay is None
    assert not snapshot_path_for("SAMSUNG1", tmp_path).exists()

    # Orphan crash recovery restores overlay_display_devices
    snap2 = guard.capture_snapshot("SAMSUNG2")
    guard.enable_simulated_secondary_display(snap2, "1280x720/213,secure")
    assert adb.overlay == "1280x720/213,secure"

    guard_after_restart = DisplayStateGuard(adb, snapshots_dir=tmp_path)
    recovered = guard_after_restart.recover_orphaned_snapshots({"SAMSUNG2"})
    assert recovered == ["SAMSUNG2"]
    assert adb.overlay is None


def test_display_guard_preserves_manual_overlay(tmp_path: Path):
    adb = _FakeOverlayAdb(initial_overlay="1920x1080/320,secure")
    guard = DisplayStateGuard(adb, snapshots_dir=tmp_path)

    snap = guard.capture_snapshot("SAMSUNG_MANUAL")
    # managed_overlay remains False because user manually enabled it
    guard.restore(snap)
    assert adb.overlay == "1920x1080/320,secure"


def test_config_persists_keep_awake_and_samsung_dex(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    monkeypatch.setattr(AppConfig, "config_path", classmethod(lambda cls: cfg_file))

    cfg = AppConfig(prevent_auto_lock=False, samsung_dex_enabled=False)
    cfg.save()
    loaded = AppConfig.load()
    assert loaded.prevent_auto_lock is False
    assert loaded.samsung_dex_enabled is False

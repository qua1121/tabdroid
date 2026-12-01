"""Unit tests for DisplayStateGuard snapshot, fallback, restoration, and orphan recovery."""

from pathlib import Path

from tabdroid.core.adb_client import AdbClient
from tabdroid.core.display_guard import DisplayStateGuard, snapshot_path_for


class FakeAdbClient(AdbClient):
    def __init__(self) -> None:
        super().__init__(adb_path="/usr/bin/adb")
        self.brightness = 142
        self.brightness_mode = 1
        self.wakefulness = "Awake"
        self.commands: list[str] = []

    def shell(self, serial: str, command, timeout: float = 5.0):
        cmd_str = " ".join(command) if isinstance(command, list) else command
        self.commands.append(cmd_str)
        if "settings get system screen_brightness_mode" in cmd_str:
            return 0, f"{self.brightness_mode}\n", ""
        if "settings get system screen_brightness" in cmd_str:
            return 0, f"{self.brightness}\n", ""
        if "dumpsys power" in cmd_str:
            return 0, f"mWakefulness={self.wakefulness}\n", ""
        if "settings put system screen_brightness_mode" in cmd_str:
            self.brightness_mode = int(cmd_str.split()[-1])
            return 0, "", ""
        if "settings put system screen_brightness" in cmd_str:
            self.brightness = int(cmd_str.split()[-1])
            return 0, "", ""
        return 0, "", ""


def test_screen_off_and_clean_restore(tmp_path: Path):
    adb = FakeAdbClient()
    guard = DisplayStateGuard(adb, snapshots_dir=tmp_path)
    power_calls: list[bool] = []

    snap = guard.capture_snapshot("SERIAL1")
    assert snap.original_brightness == 142
    assert snap.original_brightness_mode == 1
    assert snap.original_screen_on is True
    assert snapshot_path_for("SERIAL1", tmp_path).is_file()

    mode = guard.apply_mode(snap, "off", set_display_power_fn=lambda on: (power_calls.append(on), True)[1])
    assert mode == "off"
    assert power_calls == [False]

    guard.restore(snap, set_display_power_fn=lambda on: (power_calls.append(on), True)[1])
    assert power_calls == [False, True]
    assert adb.brightness == 142
    assert adb.brightness_mode == 1
    assert not snapshot_path_for("SERIAL1", tmp_path).exists()


def test_fallback_to_min_brightness_and_restore(tmp_path: Path):
    adb = FakeAdbClient()
    guard = DisplayStateGuard(adb, snapshots_dir=tmp_path)

    snap = guard.capture_snapshot("SERIAL2")
    # Simulate control failure on SET_DISPLAY_POWER
    mode = guard.apply_mode(snap, "off", set_display_power_fn=lambda _on: False)
    assert mode == "min_brightness"
    assert adb.brightness == 0
    assert adb.brightness_mode == 0

    guard.restore(snap, set_display_power_fn=None)
    assert adb.brightness == 142
    assert adb.brightness_mode == 1
    assert not snapshot_path_for("SERIAL2", tmp_path).exists()


def test_recover_orphaned_snapshots_after_crash(tmp_path: Path):
    adb = FakeAdbClient()
    guard = DisplayStateGuard(adb, snapshots_dir=tmp_path)

    snap = guard.capture_snapshot("SERIAL_CRASH")
    guard.apply_mode(snap, "min_brightness")
    assert adb.brightness == 0
    assert adb.brightness_mode == 0

    # Simulate fresh process startup with new DisplayStateGuard instance
    guard2 = DisplayStateGuard(adb, snapshots_dir=tmp_path)
    recovered = guard2.recover_orphaned_snapshots(online_serials={"SERIAL_CRASH"})
    assert recovered == ["SERIAL_CRASH"]
    assert adb.brightness == 142
    assert adb.brightness_mode == 1
    assert not snapshot_path_for("SERIAL_CRASH", tmp_path).exists()

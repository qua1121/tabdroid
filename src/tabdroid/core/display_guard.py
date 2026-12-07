"""Device display state snapshot, screen-off / min-brightness control, and guaranteed restoration."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Callable

from tabdroid.config import get_snapshots_dir
from tabdroid.core.adb_client import AdbClient


@dataclass
class DisplaySnapshot:
    """Pre-session device display settings saved for clean restoration."""

    serial: str
    original_brightness: int | None
    original_brightness_mode: int | None
    original_screen_on: bool | None
    applied_mode: str = "none"  # "off" | "min_brightness" | "none"
    original_overlay_display_devices: str | None = None
    managed_overlay: bool = False
    used_dex_secondary_display: bool = False
    timestamp: float = 0.0

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> "DisplaySnapshot":
        data = json.loads(raw)
        valid_fields = {
            "serial",
            "original_brightness",
            "original_brightness_mode",
            "original_screen_on",
            "applied_mode",
            "original_overlay_display_devices",
            "managed_overlay",
            "used_dex_secondary_display",
            "timestamp",
        }
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


def snapshot_path_for(serial: str, snapshots_dir: Path | None = None) -> Path:
    base = snapshots_dir or get_snapshots_dir()
    digest = hashlib.sha256(serial.encode("utf-8")).hexdigest()[:16]
    return base / f"{digest}.json"


def _parse_int_setting(stdout: str) -> int | None:
    val = stdout.strip()
    if val.isdigit():
        return int(val)
    return None


def _parse_screen_on(dumpsys_out: str) -> bool | None:
    m = re.search(r"mWakefulness=(\w+)", dumpsys_out)
    if m:
        return m.group(1).lower() in ("awake", "dreaming")
    m2 = re.search(r"Display Power:\s*state=(\w+)", dumpsys_out)
    if m2:
        return m2.group(1).upper() == "ON"
    return None


class DisplayStateGuard:
    """Controls device screen power/brightness during a session and guarantees restoration."""

    def __init__(self, adb: AdbClient, snapshots_dir: Path | None = None) -> None:
        self.adb = adb
        self._snapshots_dir = snapshots_dir or get_snapshots_dir()
        self._snapshots_dir.mkdir(parents=True, exist_ok=True)

    def capture_snapshot(self, serial: str) -> DisplaySnapshot:
        """Read current brightness, auto-brightness, overlay display, and screen power state."""
        rc_b, out_b, _ = self.adb.shell(serial, ["settings", "get", "system", "screen_brightness"], timeout=3.0)
        rc_m, out_m, _ = self.adb.shell(serial, ["settings", "get", "system", "screen_brightness_mode"], timeout=3.0)
        rc_p, out_p, _ = self.adb.shell(serial, "dumpsys power | grep -E 'mWakefulness=|Display Power:' | head -n 5", timeout=3.0)
        rc_o, out_o, _ = self.adb.shell(serial, ["settings", "get", "global", "overlay_display_devices"], timeout=3.0)

        orig_overlay: str | None = None
        if rc_o == 0:
            val_o = out_o.strip()
            if val_o and val_o.lower() != "null":
                orig_overlay = val_o

        snap = DisplaySnapshot(
            serial=serial,
            original_brightness=_parse_int_setting(out_b) if rc_b == 0 else None,
            original_brightness_mode=_parse_int_setting(out_m) if rc_m == 0 else None,
            original_screen_on=_parse_screen_on(out_p) if rc_p == 0 else None,
            applied_mode="none",
            original_overlay_display_devices=orig_overlay,
            managed_overlay=False,
            timestamp=time.time(),
        )
        self._save_snapshot(snap)
        return snap

    def mark_dex_secondary_display_used(self, snap: DisplaySnapshot) -> None:
        """Record that this session used a DeX secondary display so it is always turned off on disconnect."""
        snap.used_dex_secondary_display = True
        self._save_snapshot(snap)

    def enable_simulated_secondary_display(self, snap: DisplaySnapshot, overlay_spec: str) -> bool:
        """Enable Android Developer Options 'Simulate secondary displays' for Samsung DeX."""
        rc, _, _ = self.adb.shell(
            snap.serial,
            ["settings", "put", "global", "overlay_display_devices", overlay_spec],
            timeout=3.0,
        )
        if rc == 0:
            snap.managed_overlay = True
            snap.used_dex_secondary_display = True
            self._save_snapshot(snap)
            return True
        return False

    def disable_simulated_secondary_display(self, serial: str) -> bool:
        """Turn off simulated secondary display and verify it is cleared (with empty-string fallback)."""
        rc_del, _, _ = self.adb.shell(
            serial,
            ["settings", "delete", "global", "overlay_display_devices"],
            timeout=3.0,
        )
        rc_get, out_get, _ = self.adb.shell(
            serial,
            ["settings", "get", "global", "overlay_display_devices"],
            timeout=3.0,
        )
        if rc_get == 0:
            val = out_get.strip()
            if not val or val.lower() == "null":
                return True
            # Still non-empty on some OEMs -> explicitly set empty string to trigger ContentObserver
            rc_put, _, _ = self.adb.shell(
                serial,
                ["settings", "put", "global", "overlay_display_devices", ""],
                timeout=3.0,
            )
            return rc_put == 0
        return rc_del == 0

    def apply_mode(
        self,
        snap: DisplaySnapshot,
        requested_mode: str,
        set_display_power_fn: Callable[[bool], bool] | None = None,
    ) -> str:
        """Apply 'off' (with min_brightness fallback) or 'min_brightness' to the device."""
        if requested_mode == "off" and set_display_power_fn is not None:
            # Ensure brightness is restored first if switching from min_brightness -> off
            if snap.applied_mode == "min_brightness":
                self._restore_brightness(snap)
            if set_display_power_fn(False):
                snap.applied_mode = "off"
                self._save_snapshot(snap)
                return "off"

        # Fallback or explicit min_brightness
        if snap.applied_mode == "off" and set_display_power_fn is not None:
            set_display_power_fn(True)
        self._apply_min_brightness(snap.serial)
        snap.applied_mode = "min_brightness"
        self._save_snapshot(snap)
        return "min_brightness"

    def fallback_to_min_brightness(self, snap: DisplaySnapshot) -> str:
        """Called when scrcpy-server reports display power off failed at runtime."""
        self._apply_min_brightness(snap.serial)
        snap.applied_mode = "min_brightness"
        self._save_snapshot(snap)
        return "min_brightness"

    def restore(
        self,
        snap: DisplaySnapshot,
        set_display_power_fn: Callable[[bool], bool] | None = None,
    ) -> bool:
        """Restore secondary display (turn off DeX overlay first), display power, and brightness.

        Returns True if all ADB restore operations succeeded; keeps the snapshot on disk if the
        device was unreachable so `recover_orphaned_snapshots()` can clean up on reconnect.
        """
        overlay_ok = self._restore_overlay(snap)

        if snap.applied_mode == "off" and set_display_power_fn is not None:
            target_on = True if snap.original_screen_on is None else snap.original_screen_on
            set_display_power_fn(target_on)

        brightness_ok = self._restore_brightness(snap)

        # Fallback wake-up if original screen was ON and control channel was already closed
        if snap.applied_mode == "off" and set_display_power_fn is None and snap.original_screen_on is True:
            self.adb.shell(snap.serial, ["input", "keyevent", "224"], timeout=3.0)  # KEYCODE_WAKEUP

        all_ok = overlay_ok and brightness_ok
        if all_ok:
            self._delete_snapshot(snap.serial)
            snap.applied_mode = "none"
            snap.managed_overlay = False
            snap.used_dex_secondary_display = False
        return all_ok

    def _apply_min_brightness(self, serial: str) -> None:
        self.adb.shell(serial, ["settings", "put", "system", "screen_brightness_mode", "0"], timeout=3.0)
        self.adb.shell(serial, ["settings", "put", "system", "screen_brightness", "0"], timeout=3.0)

    def _restore_overlay(self, snap: DisplaySnapshot) -> bool:
        if not (snap.used_dex_secondary_display or snap.managed_overlay):
            return True
        return self.disable_simulated_secondary_display(snap.serial)

    def _restore_brightness(self, snap: DisplaySnapshot) -> bool:
        ok = True
        if snap.original_brightness is not None:
            rc, _, _ = self.adb.shell(
                snap.serial,
                ["settings", "put", "system", "screen_brightness", str(snap.original_brightness)],
                timeout=3.0,
            )
            ok = ok and (rc == 0)
        if snap.original_brightness_mode is not None:
            rc, _, _ = self.adb.shell(
                snap.serial,
                ["settings", "put", "system", "screen_brightness_mode", str(snap.original_brightness_mode)],
                timeout=3.0,
            )
            ok = ok and (rc == 0)
        return ok

    def _save_snapshot(self, snap: DisplaySnapshot) -> None:
        path = snapshot_path_for(snap.serial, self._snapshots_dir)
        path.write_text(snap.to_json(), encoding="utf-8")

    def _delete_snapshot(self, serial: str) -> None:
        path = snapshot_path_for(serial, self._snapshots_dir)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def recover_orphaned_snapshots(self, online_serials: set[str] | None = None) -> list[str]:
        """Restore brightness for any leftover snapshots from previous abnormal exits."""
        if online_serials is None:
            online_serials = {d.serial for d in self.adb.list_devices() if d.state == "device"}

        recovered: list[str] = []
        for path in list(self._snapshots_dir.glob("*.json")):
            try:
                snap = DisplaySnapshot.from_json(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                path.unlink(missing_ok=True)
                continue

            if snap.serial not in online_serials:
                continue

            overlay_ok = self._restore_overlay(snap)
            brightness_ok = self._restore_brightness(snap)
            if snap.applied_mode == "off" and snap.original_screen_on is True:
                self.adb.shell(snap.serial, ["input", "keyevent", "224"], timeout=3.0)
            if overlay_ok and brightness_ok:
                recovered.append(snap.serial)
                path.unlink(missing_ok=True)
        return recovered

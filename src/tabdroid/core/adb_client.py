"""ADB subprocess wrapper, friendly device naming, and port forwarding."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shlex
import socket
import subprocess
import threading
from typing import Callable

from tabdroid.config import (
    DEFAULT_DOWNLOAD_DIR,
    SCRCPY_SERVER_FILENAME,
    SCRCPY_SERVER_VERSION,
    find_adb_binary,
)


@dataclass(frozen=True)
class ScrcpyDisplayInfo:
    """Display entry parsed from `scrcpy-server` `list_displays=true` output."""

    display_id: int
    width: int = 0
    height: int = 0


_DISPLAY_LINE_RE = re.compile(r"--display-id=(\d+)\s*(?:\((\d+)x(\d+)\))?")


def parse_scrcpy_displays_output(output: str) -> list[ScrcpyDisplayInfo]:
    """Parse display IDs and optional resolutions from scrcpy list_displays output."""
    displays: list[ScrcpyDisplayInfo] = []
    seen: set[int] = set()
    for match in _DISPLAY_LINE_RE.finditer(output):
        did = int(match.group(1))
        if did in seen:
            continue
        seen.add(did)
        w = int(match.group(2)) if match.group(2) else 0
        h = int(match.group(3)) if match.group(3) else 0
        displays.append(ScrcpyDisplayInfo(display_id=did, width=w, height=h))
    return displays


@dataclass(frozen=True)
class AdbDeviceRaw:
    """Raw device entry parsed from `adb devices -l`."""

    serial: str
    state: str  # "device" | "unauthorized" | "offline" | ...
    connection_type: str  # "usb" | "wifi"
    model: str = ""
    product: str = ""
    device: str = ""
    transport_id: str = ""


_IP_PORT_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}:\d+$")


def classify_connection_type(serial: str) -> str:
    """Determine whether an ADB serial represents a Wi-Fi or USB connection."""
    if _IP_PORT_RE.match(serial) or "._adb-tls-connect._tcp" in serial or serial.startswith("adb-"):
        if "._adb-tls-connect._tcp" in serial or _IP_PORT_RE.match(serial):
            return "wifi"
    return "usb"


def parse_adb_devices_output(output: str) -> list[AdbDeviceRaw]:
    """Parse `adb devices -l` stdout into structured entries."""
    devices: list[AdbDeviceRaw] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        state = parts[1]
        attrs: dict[str, str] = {}
        for token in parts[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                attrs[k] = v
        devices.append(
            AdbDeviceRaw(
                serial=serial,
                state=state,
                connection_type=classify_connection_type(serial),
                model=attrs.get("model", "").replace("_", " "),
                product=attrs.get("product", ""),
                device=attrs.get("device", ""),
                transport_id=attrs.get("transport_id", ""),
            )
        )
    return devices


class AdbClient:
    """Thread-safe ADB CLI wrapper."""

    def __init__(self, adb_path: str | None = None) -> None:
        self._adb_path = adb_path
        self._name_cache: dict[str, str] = {}
        self._dex_cache: dict[str, bool] = {}
        self._lock = threading.Lock()

    @property
    def adb_path(self) -> str:
        if self._adb_path:
            return self._adb_path
        resolved = find_adb_binary()
        if not resolved:
            raise FileNotFoundError("adb 실행 파일을 찾을 수 없습니다. install.sh를 다시 실행해 주세요.")
        self._adb_path = resolved
        return resolved

    def _run(self, args: list[str], timeout: float = 8.0) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                [self.adb_path, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            return proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"ADB 명령 시간 초과 ({timeout}s): {' '.join(args)}"
        except OSError as exc:
            return 127, "", str(exc)

    def start_server(self) -> bool:
        rc, _, _ = self._run(["start-server"], timeout=10.0)
        return rc == 0

    def list_devices(self) -> list[AdbDeviceRaw]:
        rc, out, _ = self._run(["devices", "-l"], timeout=5.0)
        if rc != 0:
            return []
        return parse_adb_devices_output(out)

    def shell(self, serial: str, command: str | list[str], timeout: float = 5.0) -> tuple[int, str, str]:
        if isinstance(command, list):
            cmd_str = " ".join(shlex.quote(c) for c in command)
        else:
            cmd_str = command
        return self._run(["-s", serial, "shell", cmd_str], timeout=timeout)

    def get_friendly_name(self, serial: str, fallback_model: str = "") -> str:
        """Query user-facing device name with manufacturer/model fallbacks and caching."""
        with self._lock:
            cached = self._name_cache.get(serial)
        if cached:
            return cached

        name = self._query_friendly_name(serial, fallback_model)
        if name:
            with self._lock:
                self._name_cache[serial] = name
        return name or fallback_model or serial

    def invalidate_name_cache(self, serial: str | None = None) -> None:
        with self._lock:
            if serial is None:
                self._name_cache.clear()
            else:
                self._name_cache.pop(serial, None)

    def _query_friendly_name(self, serial: str, fallback_model: str) -> str:
        rc, out, _ = self.shell(serial, ["settings", "get", "global", "device_name"], timeout=3.0)
        if rc == 0:
            val = out.strip()
            if val and val.lower() != "null":
                return val

        rc, market, _ = self.shell(serial, ["getprop", "ro.product.marketname"], timeout=3.0)
        if rc == 0 and market.strip():
            return market.strip()

        _, mfg, _ = self.shell(serial, ["getprop", "ro.product.manufacturer"], timeout=3.0)
        _, model, _ = self.shell(serial, ["getprop", "ro.product.model"], timeout=3.0)
        mfg_s = mfg.strip()
        model_s = model.strip() or fallback_model
        if mfg_s and model_s:
            if model_s.lower().startswith(mfg_s.lower()):
                return model_s
            return f"{mfg_s.capitalize()} {model_s}"
        return model_s or fallback_model or serial

    def pair(self, host: str, port: int, code: str) -> tuple[bool, str]:
        rc, out, err = self._run(["pair", f"{host}:{port}", code.strip()], timeout=15.0)
        msg = (out + "\n" + err).strip()
        return rc == 0 and "successfully paired" in msg.lower(), msg

    def connect(self, host: str, port: int) -> tuple[bool, str]:
        rc, out, err = self._run(["connect", f"{host}:{port}"], timeout=10.0)
        msg = (out + "\n" + err).strip()
        ok = rc == 0 and ("connected to" in msg.lower() or "already connected" in msg.lower())
        return ok, msg

    def disconnect(self, serial: str) -> tuple[bool, str]:
        rc, out, err = self._run(["disconnect", serial], timeout=5.0)
        return rc == 0, (out + "\n" + err).strip()

    @staticmethod
    def allocate_local_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    def forward(self, serial: str, local_port: int, remote: str) -> tuple[bool, str]:
        rc, out, err = self._run(["-s", serial, "forward", f"tcp:{local_port}", remote], timeout=5.0)
        return rc == 0, (out + "\n" + err).strip()

    def remove_forward(self, serial: str, local_port: int) -> None:
        self._run(["-s", serial, "forward", "--remove", f"tcp:{local_port}"], timeout=3.0)

    def ensure_remote_dir(self, serial: str, remote_dir: str = DEFAULT_DOWNLOAD_DIR) -> bool:
        rc, _, _ = self.shell(serial, ["mkdir", "-p", remote_dir], timeout=4.0)
        return rc == 0

    def push_file(
        self,
        serial: str,
        local_path: str | Path,
        remote_dir: str = DEFAULT_DOWNLOAD_DIR,
        progress_cb: Callable[[int], None] | None = None,
    ) -> tuple[bool, str, str]:
        """Push a local file into the device's internal Download directory."""
        src = Path(local_path)
        if not src.is_file():
            return False, "", f"파일을 찾을 수 없습니다: {src}"

        self.ensure_remote_dir(serial, remote_dir)
        remote_path = f"{remote_dir.rstrip('/')}/{src.name}"

        proc = subprocess.Popen(
            [self.adb_path, "-s", serial, "push", "-p", str(src), remote_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        last_lines: list[str] = []
        assert proc.stdout is not None
        for chunk in iter(lambda: proc.stdout.readline(), ""):
            line = chunk.strip()
            if line:
                last_lines.append(line)
                if progress_cb:
                    m = re.search(r"(\d{1,3})%", line)
                    if m:
                        progress_cb(min(100, int(m.group(1))))
        rc = proc.wait(timeout=300)
        if rc == 0 and progress_cb:
            progress_cb(100)
        return rc == 0, remote_path, "\n".join(last_lines[-3:])

    def push_server_jar(self, serial: str, local_jar: Path, remote_path: str) -> tuple[bool, str]:
        """Push scrcpy-server jar only if missing or size differs."""
        local_size = local_jar.stat().st_size
        rc, out, _ = self.shell(serial, f"stat -c %s {shlex.quote(remote_path)} 2>/dev/null || true", timeout=4.0)
        if rc == 0 and out.strip().isdigit() and int(out.strip()) == local_size:
            return True, remote_path
        rc_push, out_p, err_p = self._run(["-s", serial, "push", str(local_jar), remote_path], timeout=20.0)
        return rc_push == 0, (out_p + "\n" + err_p).strip()

    def is_samsung_dex_supported(self, serial: str) -> bool:
        """Return True if the device is a Samsung phone (supports One UI / Samsung DeX)."""
        with self._lock:
            if serial in self._dex_cache:
                return self._dex_cache[serial]

        rc_m, mfg, _ = self.shell(serial, ["getprop", "ro.product.manufacturer"], timeout=3.0)
        supported = rc_m == 0 and "samsung" in mfg.strip().lower()

        with self._lock:
            self._dex_cache[serial] = supported
        return supported

    def list_scrcpy_displays(self, serial: str, local_jar: Path) -> list[ScrcpyDisplayInfo]:
        """Query current displays via scrcpy-server `list_displays=true cleanup=false`."""
        remote_jar = f"/data/local/tmp/{SCRCPY_SERVER_FILENAME}"
        ok, _ = self.push_server_jar(serial, local_jar, remote_jar)
        if not ok:
            return []
        cmd = (
            f"CLASSPATH={remote_jar} app_process / com.genymobile.scrcpy.Server "
            f"{SCRCPY_SERVER_VERSION} list_displays=true cleanup=false"
        )
        _rc, out, err = self.shell(serial, cmd, timeout=8.0)
        return parse_scrcpy_displays_output(out + "\n" + err)

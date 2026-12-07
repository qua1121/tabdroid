"""Unified USB + Wi-Fi device discovery and tab-claim tracking."""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time

from PySide6.QtCore import QObject, Signal

from tabdroid.core.adb_client import AdbClient, AdbDeviceRaw
from tabdroid.core.mdns_discovery import MdnsDiscovery, MdnsEndpoint


@dataclass(frozen=True)
class DeviceInfo:
    """User-facing Android device descriptor shown in each tab."""

    serial: str
    display_name: str
    connection_type: str  # "usb" | "wifi"
    state: str  # "device" | "unauthorized" | "offline" | "discovered_wifi"
    host: str = ""
    port: int = 0
    model: str = ""
    supports_samsung_dex: bool = False


def merge_devices(
    raw_devices: list[AdbDeviceRaw],
    connect_endpoints: list[MdnsEndpoint],
    name_lookup: dict[str, str],
    dex_lookup: dict[str, bool] | None = None,
) -> list[DeviceInfo]:
    """Merge connected ADB devices with discovered mDNS Wi-Fi endpoints."""
    result: list[DeviceInfo] = []
    known_hosts: set[tuple[str, int]] = set()
    known_mdns_prefixes: set[str] = set()

    for raw in raw_devices:
        host = ""
        port = 0
        if ":" in raw.serial and raw.connection_type == "wifi":
            h, _, p = raw.serial.rpartition(":")
            if p.isdigit():
                host = h
                port = int(p)
                known_hosts.add((host, port))
        if "._adb-tls-connect._tcp" in raw.serial:
            known_mdns_prefixes.add(raw.serial.split("._adb-tls-connect", 1)[0])

        friendly = name_lookup.get(raw.serial) or raw.model or raw.serial
        result.append(
            DeviceInfo(
                serial=raw.serial,
                display_name=friendly,
                connection_type=raw.connection_type,
                state=raw.state,
                host=host,
                port=port,
                model=raw.model,
                supports_samsung_dex=bool((dex_lookup or {}).get(raw.serial, False)),
            )
        )

    for ep in connect_endpoints:
        short_id = ep.service_name.split(".", 1)[0]
        if (ep.host, ep.port) in known_hosts or short_id in known_mdns_prefixes:
            continue
        serial_key = f"{ep.host}:{ep.port}"
        friendly = ep.display_name
        if friendly.startswith("adb-"):
            friendly = f"Wi-Fi 기기 ({ep.host}:{ep.port})"
        result.append(
            DeviceInfo(
                serial=serial_key,
                display_name=friendly,
                connection_type="wifi",
                state="discovered_wifi",
                host=ep.host,
                port=ep.port,
            )
        )

    # Sort online devices first, then discovered Wi-Fi, then unauthorized/offline
    priority = {"device": 0, "discovered_wifi": 1, "unauthorized": 2, "offline": 3}
    result.sort(key=lambda d: (priority.get(d.state, 9), d.display_name.lower(), d.serial))
    return result


class DeviceManager(QObject):
    """Background poller & state tracker for USB and Wi-Fi Android devices."""

    devices_changed = Signal(list)
    pairing_endpoints_changed = Signal(list)
    device_appeared_online = Signal(str)

    def __init__(self, adb: AdbClient, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.adb = adb
        self._mdns = MdnsDiscovery(on_change=self._on_mdns_changed)
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._devices: list[DeviceInfo] = []
        self._claimed_by_tab: dict[str, str] = {}  # serial -> tab_id
        self._known_online_serials: set[str] = set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._mdns.start()
        self._thread = threading.Thread(target=self._poll_loop, name="DevicePoller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        self._mdns.stop()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def refresh_now(self) -> None:
        self._wake_event.set()

    def get_devices(self) -> list[DeviceInfo]:
        with self._lock:
            return list(self._devices)

    def get_pairing_endpoints(self) -> list[MdnsEndpoint]:
        return self._mdns.get_pairing_endpoints()

    def claim_device(self, serial: str, tab_id: str) -> bool:
        with self._lock:
            owner = self._claimed_by_tab.get(serial)
            if owner is not None and owner != tab_id:
                return False
            self._claimed_by_tab[serial] = tab_id
            return True

    def release_device(self, serial: str, tab_id: str) -> None:
        with self._lock:
            if self._claimed_by_tab.get(serial) == tab_id:
                del self._claimed_by_tab[serial]

    def get_claiming_tab(self, serial: str) -> str | None:
        with self._lock:
            return self._claimed_by_tab.get(serial)

    def _on_mdns_changed(self) -> None:
        self.pairing_endpoints_changed.emit(self._mdns.get_pairing_endpoints())
        self._wake_event.set()

    def _poll_loop(self) -> None:
        self.adb.start_server()
        last_signature: list[DeviceInfo] | None = None

        while not self._stop_event.is_set():
            try:
                raw_list = self.adb.list_devices()
                name_map: dict[str, str] = {}
                dex_map: dict[str, bool] = {}
                online_now: set[str] = set()

                for raw in raw_list:
                    if raw.state == "device":
                        online_now.add(raw.serial)
                        name_map[raw.serial] = self.adb.get_friendly_name(raw.serial, raw.model)
                        dex_map[raw.serial] = self.adb.is_samsung_dex_supported(raw.serial)

                newly_online = online_now - self._known_online_serials
                self._known_online_serials = online_now
                for s in newly_online:
                    self.device_appeared_online.emit(s)

                merged = merge_devices(raw_list, self._mdns.get_connect_endpoints(), name_map, dex_map)
                with self._lock:
                    self._devices = merged

                if merged != last_signature:
                    last_signature = merged
                    self.devices_changed.emit(merged)
            except Exception:
                pass

            self._wake_event.wait(timeout=2.0)
            self._wake_event.clear()

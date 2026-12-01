"""Android 11+ Wireless Debugging mDNS discovery via zeroconf."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import threading
from typing import Callable

from zeroconf import ServiceBrowser, ServiceInfo, ServiceListener, Zeroconf

SERVICE_CONNECT = "_adb-tls-connect._tcp.local."
SERVICE_PAIRING = "_adb-tls-pairing._tcp.local."


@dataclass(frozen=True)
class MdnsEndpoint:
    """Discovered wireless ADB endpoint."""

    service_type: str  # SERVICE_CONNECT or SERVICE_PAIRING
    service_name: str
    host: str
    port: int
    display_name: str


def _pick_ipv4(info: ServiceInfo) -> str | None:
    for addr_bytes in info.addresses:
        try:
            addr = ipaddress.ip_address(addr_bytes)
            if isinstance(addr, ipaddress.IPv4Address) and not addr.is_loopback:
                return str(addr)
        except ValueError:
            continue
    return None


class _AdbMdnsListener(ServiceListener):
    def __init__(self, owner: "MdnsDiscovery", service_type: str) -> None:
        self._owner = owner
        self._service_type = service_type

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name, timeout=2000)
        if info:
            self._owner._on_resolved(self._service_type, name, info)

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name, timeout=2000)
        if info:
            self._owner._on_resolved(self._service_type, name, info)

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self._owner._on_removed(name)


class MdnsDiscovery:
    """Background mDNS browser for Android 11+ wireless debugging services."""

    def __init__(self, on_change: Callable[[], None] | None = None) -> None:
        self._on_change = on_change
        self._lock = threading.Lock()
        self._endpoints: dict[str, MdnsEndpoint] = {}
        self._zc: Zeroconf | None = None
        self._browsers: list[ServiceBrowser] = []
        self._started = False

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        try:
            zc = Zeroconf()
            self._zc = zc
            self._browsers = [
                ServiceBrowser(zc, SERVICE_CONNECT, _AdbMdnsListener(self, SERVICE_CONNECT)),
                ServiceBrowser(zc, SERVICE_PAIRING, _AdbMdnsListener(self, SERVICE_PAIRING)),
            ]
        except Exception:
            # Do not crash app if mDNS multicast is unavailable in sandbox/VM
            self._zc = None
            self._browsers = []

    def stop(self) -> None:
        with self._lock:
            zc = self._zc
            self._zc = None
            self._browsers = []
            self._started = False
        if zc is not None:
            try:
                zc.close()
            except Exception:
                pass

    def _on_resolved(self, service_type: str, full_name: str, info: ServiceInfo) -> None:
        host = _pick_ipv4(info)
        if not host or not info.port:
            return
        short_name = full_name.split(".", 1)[0]
        props = {
            (k.decode("utf-8", errors="ignore") if isinstance(k, bytes) else str(k)): (
                v.decode("utf-8", errors="ignore") if isinstance(v, bytes) else str(v)
            )
            for k, v in (info.properties or {}).items()
            if v is not None
        }
        friendly = props.get("name") or short_name
        endpoint = MdnsEndpoint(
            service_type=service_type,
            service_name=full_name,
            host=host,
            port=int(info.port),
            display_name=friendly,
        )
        with self._lock:
            self._endpoints[full_name] = endpoint
        if self._on_change:
            self._on_change()

    def _on_removed(self, full_name: str) -> None:
        removed = False
        with self._lock:
            if full_name in self._endpoints:
                del self._endpoints[full_name]
                removed = True
        if removed and self._on_change:
            self._on_change()

    def get_connect_endpoints(self) -> list[MdnsEndpoint]:
        with self._lock:
            return [ep for ep in self._endpoints.values() if ep.service_type == SERVICE_CONNECT]

    def get_pairing_endpoints(self) -> list[MdnsEndpoint]:
        with self._lock:
            return [ep for ep in self._endpoints.values() if ep.service_type == SERVICE_PAIRING]

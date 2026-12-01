"""Unit tests for ADB output parsing, friendly naming, and device merging."""

from tabdroid.core.adb_client import AdbClient, classify_connection_type, parse_adb_devices_output
from tabdroid.core.device_manager import merge_devices
from tabdroid.core.mdns_discovery import MdnsEndpoint, SERVICE_CONNECT


SAMPLE_ADB_DEVICES = """List of devices attached
R3CW10ABCDE            device usb:1-2 product:e1qksx model:SM_S921N device:e1q transport_id:1
192.168.0.25:41235     device product:oriole model:Pixel_6 device:oriole transport_id:2
adb-99999-xyz._adb-tls-connect._tcp device product:lynx model:Pixel_7a device:lynx transport_id:3
ABC12345               unauthorized usb:1-3 transport_id:4
"""


def test_parse_adb_devices_and_connection_types():
    parsed = parse_adb_devices_output(SAMPLE_ADB_DEVICES)
    assert len(parsed) == 4

    assert parsed[0].serial == "R3CW10ABCDE"
    assert parsed[0].state == "device"
    assert parsed[0].connection_type == "usb"
    assert parsed[0].model == "SM S921N"

    assert parsed[1].serial == "192.168.0.25:41235"
    assert parsed[1].connection_type == "wifi"

    assert parsed[2].serial == "adb-99999-xyz._adb-tls-connect._tcp"
    assert parsed[2].connection_type == "wifi"

    assert parsed[3].serial == "ABC12345"
    assert parsed[3].state == "unauthorized"
    assert classify_connection_type("ABC12345") == "usb"


def test_friendly_name_priority_and_fallback(monkeypatch):
    client = AdbClient(adb_path="/usr/bin/adb")

    responses = {
        ("S1", "settings"): (0, "민수의 갤럭시 S24\n", ""),
        ("S2", "settings"): (0, "null\n", ""),
        ("S2", "ro.product.marketname"): (0, "Galaxy Z Fold6\n", ""),
        ("S3", "settings"): (1, "", ""),
        ("S3", "ro.product.marketname"): (0, "", ""),
        ("S3", "ro.product.manufacturer"): (0, "google\n", ""),
        ("S3", "ro.product.model"): (0, "Pixel 8\n", ""),
    }

    def fake_shell(serial, cmd, timeout=5.0):
        joined = " ".join(cmd) if isinstance(cmd, list) else cmd
        for key_token in ("settings", "ro.product.marketname", "ro.product.manufacturer", "ro.product.model"):
            if key_token in joined:
                return responses.get((serial, key_token), (1, "", ""))
        return (1, "", "")

    monkeypatch.setattr(client, "shell", fake_shell)

    assert client.get_friendly_name("S1") == "민수의 갤럭시 S24"
    assert client.get_friendly_name("S2") == "Galaxy Z Fold6"
    assert client.get_friendly_name("S3") == "Google Pixel 8"


def test_merge_devices_deduplicates_mdns_already_connected():
    raw = parse_adb_devices_output(SAMPLE_ADB_DEVICES)
    mdns = [
        MdnsEndpoint(SERVICE_CONNECT, "adb-192._adb-tls-connect._tcp.local.", "192.168.0.25", 41235, "Pixel 6"),
        MdnsEndpoint(SERVICE_CONNECT, "adb-new._adb-tls-connect._tcp.local.", "192.168.0.99", 39999, "Galaxy Tab S9"),
    ]
    names = {
        "R3CW10ABCDE": "내 폰",
        "192.168.0.25:41235": "Pixel 6",
        "adb-99999-xyz._adb-tls-connect._tcp": "Pixel 7a",
    }
    merged = merge_devices(raw, mdns, names)
    serials = [d.serial for d in merged]
    assert "192.168.0.99:39999" in serials
    assert serials.count("192.168.0.25:41235") == 1
    discovered = [d for d in merged if d.serial == "192.168.0.99:39999"][0]
    assert discovered.state == "discovered_wifi"
    assert discovered.display_name == "Galaxy Tab S9"

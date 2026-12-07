"""Unit tests for resolution presets, RGB24 fallback conversion, and non-blocking session stop."""

import errno
from pathlib import Path
from unittest.mock import MagicMock

from tabdroid.config import AppConfig, RESOLUTION_PRESET_MAP
from tabdroid.core.adb_client import AdbClient
from tabdroid.core.display_guard import DisplayStateGuard
from tabdroid.core.session import DeviceSession
from tabdroid.core.video_decoder import frame_to_rgb24


def test_resolution_presets_and_config_validation(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    monkeypatch.setattr(AppConfig, "config_path", classmethod(lambda cls: cfg_file))

    assert RESOLUTION_PRESET_MAP["dex"][1] == "1920x1080"
    assert RESOLUTION_PRESET_MAP["landscape_hd"][1] == "1280x720"
    assert RESOLUTION_PRESET_MAP["landscape_fhd"][1] == "1920x1080"
    assert RESOLUTION_PRESET_MAP["portrait_hd"][1] == "720x1280"
    assert RESOLUTION_PRESET_MAP["portrait_fhd"][1] == "1080x1920"

    cfg = AppConfig(resolution_preset="portrait_fhd")
    cfg.save()
    loaded = AppConfig.load()
    assert loaded.resolution_preset == "portrait_fhd"

    cfg_file.write_text('{"resolution_preset": "invalid_key"}', encoding="utf-8")
    assert AppConfig.load().resolution_preset == "auto"


def test_frame_to_rgb24_fallback_on_enotsup():
    fake_rgb = object()
    calls = []

    class FakeFrame:
        def reformat(self, **kwargs):
            calls.append(kwargs)
            if "src_colorspace" not in kwargs:
                raise OSError(errno.EOPNOTSUPP, "Operation not supported")
            return fake_rgb

    out = frame_to_rgb24(FakeFrame())
    assert out is fake_rgb
    assert len(calls) == 2
    assert calls[1]["src_colorspace"] == "ITU709"
    assert calls[1]["src_color_range"] == "MPEG"


def test_session_stop_idempotent_and_non_deadlocking(tmp_path: Path):
    adb = MagicMock(spec=AdbClient)
    guard = DisplayStateGuard(adb, snapshots_dir=tmp_path)
    sess = DeviceSession(adb, "TEST_SERIAL", AppConfig(), guard, resolution_preset="dex")
    assert sess.uses_virtual_display is True
    assert sess.use_samsung_dex is True

    reasons = []
    sess.disconnected.connect(lambda r: reasons.append(r))

    sess.stop("first", wait_cleanup=True)
    sess.stop("second", wait_cleanup=True)
    assert reasons == ["first"]

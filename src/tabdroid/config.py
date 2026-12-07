"""Application configuration and path resolution for TabDroid."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import shutil

SCRCPY_SERVER_VERSION = "5.0.1"
SCRCPY_SERVER_FILENAME = f"scrcpy-server-v{SCRCPY_SERVER_VERSION}.jar"
DEFAULT_DOWNLOAD_DIR = "/storage/emulated/0/Download"

RESOLUTION_PRESETS: list[tuple[str, str, str | None]] = [
    ("auto", "기본 (기기 원본)", None),
    ("dex", "Samsung DeX (1920×1080)", "1920x1080"),
    ("landscape_hd", "가로 HD (1280×720)", "1280x720"),
    ("landscape_fhd", "가로 FHD (1920×1080)", "1920x1080"),
    ("portrait_hd", "세로 HD (720×1280)", "720x1280"),
    ("portrait_fhd", "세로 FHD (1080×1920)", "1080x1920"),
]
RESOLUTION_PRESET_MAP: dict[str, tuple[str, str | None]] = {
    key: (label, size) for key, label, size in RESOLUTION_PRESETS
}

DEX_OVERLAY_SPEC = "1920x1080/160,secure,own_content_only,should_show_system_decorations"
DEX_OVERLAY_SPECS: dict[str, str] = {
    key: DEX_OVERLAY_SPEC for key, _, _ in RESOLUTION_PRESETS
}


@dataclass
class AppConfig:
    """User-configurable TabDroid preferences persisted as JSON."""

    display_mode: str = "off"  # "off" | "min_brightness"
    resolution_preset: str = "auto"  # key in RESOLUTION_PRESET_MAP
    prevent_auto_lock: bool = True
    samsung_dex_enabled: bool = True
    max_size: int = 1600  # 0 = native resolution (used when resolution_preset == "auto")
    video_bit_rate: int = 8_000_000
    max_fps: int = 60
    clipboard_autosync: bool = True
    restore_clipboard_after_ime: bool = True
    download_dir: str = DEFAULT_DOWNLOAD_DIR

    @classmethod
    def config_path(cls) -> Path:
        return Path.home() / ".config" / "tabdroid" / "config.json"

    @classmethod
    def load(cls) -> "AppConfig":
        path = cls.config_path()
        if not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        defaults = asdict(cls())
        filtered = {k: data.get(k, v) for k, v in defaults.items()}
        if filtered["display_mode"] not in ("off", "min_brightness"):
            filtered["display_mode"] = "off"
        if filtered["resolution_preset"] not in RESOLUTION_PRESET_MAP:
            filtered["resolution_preset"] = "auto"
        return cls(**filtered)

    def save(self) -> None:
        path = self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")


def get_cache_dir() -> Path:
    """Return TabDroid cache directory."""
    cache = Path.home() / ".cache" / "tabdroid"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def get_snapshots_dir() -> Path:
    """Return directory storing pre-session display state snapshots."""
    snap = get_cache_dir() / "snapshots"
    snap.mkdir(parents=True, exist_ok=True)
    return snap


def find_project_root() -> Path:
    """Locate repository root directory from package location."""
    return Path(__file__).resolve().parents[2]


def find_scrcpy_server_jar() -> Path | None:
    """Locate scrcpy-server jar in project assets or XDG data directory."""
    candidates = [
        find_project_root() / "assets" / SCRCPY_SERVER_FILENAME,
        Path.home() / ".local" / "share" / "tabdroid" / SCRCPY_SERVER_FILENAME,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_adb_binary() -> str | None:
    """Resolve the adb executable path reliably."""
    found = shutil.which("adb")
    if found:
        return found
    candidates = [
        Path.home() / ".local" / "bin" / "adb",
        Path.home() / "Android" / "Sdk" / "platform-tools" / "adb",
        Path.home() / ".local" / "share" / "tabdroid" / "platform-tools" / "adb",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None

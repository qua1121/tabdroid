"""scrcpy-server v5.0.1 binary wire protocol encoders, decoders, and Android keycodes."""

from __future__ import annotations

from dataclasses import dataclass
import struct

from PySide6.QtCore import Qt

# Video stream flags (12-byte frame header)
PACKET_FLAG_SESSION = 1 << 63
PACKET_FLAG_CONFIG = 1 << 62
PACKET_FLAG_KEY_FRAME = 1 << 61
CODEC_ID_H264 = 0x68323634  # "h264"

# Control message types (Client -> Server)
TYPE_INJECT_KEYCODE = 0
TYPE_INJECT_TEXT = 1
TYPE_INJECT_TOUCH_EVENT = 2
TYPE_INJECT_SCROLL_EVENT = 3
TYPE_BACK_OR_SCREEN_ON = 4
TYPE_EXPAND_NOTIFICATION_PANEL = 5
TYPE_EXPAND_SETTINGS_PANEL = 6
TYPE_COLLAPSE_PANELS = 7
TYPE_GET_CLIPBOARD = 8
TYPE_SET_CLIPBOARD = 9
TYPE_SET_DISPLAY_POWER = 10
TYPE_ROTATE_DEVICE = 11
TYPE_SCAN_FILE = 22

# Device message types (Server -> Client)
DEVICE_MSG_TYPE_CLIPBOARD = 0
DEVICE_MSG_TYPE_ACK_CLIPBOARD = 1
DEVICE_MSG_TYPE_UHID_OUTPUT = 2

# Android KeyEvent / MotionEvent constants
AKEY_EVENT_ACTION_DOWN = 0
AKEY_EVENT_ACTION_UP = 1

AMOTION_EVENT_ACTION_DOWN = 0
AMOTION_EVENT_ACTION_UP = 1
AMOTION_EVENT_ACTION_MOVE = 2

AMOTION_EVENT_BUTTON_PRIMARY = 1 << 0
AMOTION_EVENT_BUTTON_SECONDARY = 1 << 1
AMOTION_EVENT_BUTTON_TERTIARY = 1 << 2

POINTER_ID_MOUSE = 0xFFFFFFFFFFFFFFFF  # -1 as uint64

AMETA_NONE = 0
AMETA_ALT_ON = 0x02
AMETA_ALT_LEFT_ON = 0x10
AMETA_SHIFT_ON = 0x01
AMETA_SHIFT_LEFT_ON = 0x40
AMETA_CTRL_ON = 0x1000
AMETA_CTRL_LEFT_ON = 0x2000

INJECT_TEXT_MAX_BYTES = 300
CLIPBOARD_TEXT_MAX_BYTES = (1 << 18) - 14

# Android KeyCodes
AKEYCODE_HOME = 3
AKEYCODE_BACK = 4
AKEYCODE_0 = 7
AKEYCODE_A = 29
AKEYCODE_DPAD_UP = 19
AKEYCODE_DPAD_DOWN = 20
AKEYCODE_DPAD_LEFT = 21
AKEYCODE_DPAD_RIGHT = 22
AKEYCODE_VOLUME_UP = 24
AKEYCODE_VOLUME_DOWN = 25
AKEYCODE_POWER = 26
AKEYCODE_TAB = 61
AKEYCODE_SPACE = 62
AKEYCODE_ENTER = 66
AKEYCODE_DEL = 67  # Backspace
AKEYCODE_ESCAPE = 111
AKEYCODE_FORWARD_DEL = 112
AKEYCODE_MOVE_HOME = 122
AKEYCODE_MOVE_END = 123
AKEYCODE_PAGE_UP = 92
AKEYCODE_PAGE_DOWN = 93
AKEYCODE_APP_SWITCH = 187

_QT_KEY_MAP: dict[int, int] = {
    int(Qt.Key.Key_Backspace): AKEYCODE_DEL,
    int(Qt.Key.Key_Return): AKEYCODE_ENTER,
    int(Qt.Key.Key_Enter): AKEYCODE_ENTER,
    int(Qt.Key.Key_Tab): AKEYCODE_TAB,
    int(Qt.Key.Key_Escape): AKEYCODE_ESCAPE,
    int(Qt.Key.Key_Delete): AKEYCODE_FORWARD_DEL,
    int(Qt.Key.Key_Space): AKEYCODE_SPACE,
    int(Qt.Key.Key_Left): AKEYCODE_DPAD_LEFT,
    int(Qt.Key.Key_Up): AKEYCODE_DPAD_UP,
    int(Qt.Key.Key_Right): AKEYCODE_DPAD_RIGHT,
    int(Qt.Key.Key_Down): AKEYCODE_DPAD_DOWN,
    int(Qt.Key.Key_Home): AKEYCODE_MOVE_HOME,
    int(Qt.Key.Key_End): AKEYCODE_MOVE_END,
    int(Qt.Key.Key_PageUp): AKEYCODE_PAGE_UP,
    int(Qt.Key.Key_PageDown): AKEYCODE_PAGE_DOWN,
}
for _i in range(26):
    _QT_KEY_MAP[int(Qt.Key.Key_A) + _i] = AKEYCODE_A + _i
for _i in range(10):
    _QT_KEY_MAP[int(Qt.Key.Key_0) + _i] = AKEYCODE_0 + _i


@dataclass(frozen=True)
class VideoPacketHeader:
    """Decoded 12-byte scrcpy v5.0.1 video header."""

    is_session_meta: bool
    is_config: bool
    is_keyframe: bool
    pts: int
    payload_size: int
    width: int = 0
    height: int = 0
    is_client_resize: bool = False


def parse_video_packet_header(hdr12: bytes) -> VideoPacketHeader:
    """Parse a 12-byte scrcpy v5.0.1 stream header."""
    if len(hdr12) != 12:
        raise ValueError(f"Expected 12-byte header, got {len(hdr12)}")
    pts_and_flags, size = struct.unpack(">QI", hdr12)
    if pts_and_flags & PACKET_FLAG_SESSION:
        flags, width, height = struct.unpack(">III", hdr12)
        return VideoPacketHeader(
            is_session_meta=True,
            is_config=False,
            is_keyframe=False,
            pts=0,
            payload_size=0,
            width=width,
            height=height,
            is_client_resize=bool(flags & 1),
        )
    is_config = bool(pts_and_flags & PACKET_FLAG_CONFIG)
    is_keyframe = bool(pts_and_flags & PACKET_FLAG_KEY_FRAME)
    pts = pts_and_flags & ~(PACKET_FLAG_SESSION | PACKET_FLAG_CONFIG | PACKET_FLAG_KEY_FRAME)
    return VideoPacketHeader(
        is_session_meta=False,
        is_config=is_config,
        is_keyframe=is_keyframe,
        pts=pts,
        payload_size=size,
    )


def qt_key_to_android(qt_key: int) -> int | None:
    """Map Qt.Key integer code to Android AKEYCODE if supported."""
    return _QT_KEY_MAP.get(int(qt_key))


def qt_modifiers_to_android(mods: Qt.KeyboardModifier) -> int:
    """Convert Qt KeyboardModifiers to Android KeyEvent metaState bitmask."""
    meta = AMETA_NONE
    if mods & Qt.KeyboardModifier.ShiftModifier:
        meta |= AMETA_SHIFT_ON | AMETA_SHIFT_LEFT_ON
    if mods & Qt.KeyboardModifier.ControlModifier:
        meta |= AMETA_CTRL_ON | AMETA_CTRL_LEFT_ON
    if mods & Qt.KeyboardModifier.AltModifier:
        meta |= AMETA_ALT_ON | AMETA_ALT_LEFT_ON
    return meta


def encode_inject_keycode(action: int, keycode: int, repeat: int = 0, meta_state: int = 0) -> bytes:
    return struct.pack(">BBiii", TYPE_INJECT_KEYCODE, action & 0xFF, keycode, repeat, meta_state)


def encode_inject_text(text: str) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > INJECT_TEXT_MAX_BYTES:
        raw = raw[:INJECT_TEXT_MAX_BYTES]
    return struct.pack(">BI", TYPE_INJECT_TEXT, len(raw)) + raw


def encode_inject_touch(
    action: int,
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    pointer_id: int = POINTER_ID_MOUSE,
    pressure: float = 1.0,
    action_button: int = AMOTION_EVENT_BUTTON_PRIMARY,
    buttons: int = AMOTION_EVENT_BUTTON_PRIMARY,
) -> bytes:
    pressure_u16 = max(0, min(0xFFFF, int(round(pressure * 0xFFFF))))
    clamped_x = max(0, min(screen_w, int(x)))
    clamped_y = max(0, min(screen_h, int(y)))
    return struct.pack(
        ">BBQiiHHHII",
        TYPE_INJECT_TOUCH_EVENT,
        action & 0xFF,
        pointer_id & 0xFFFFFFFFFFFFFFFF,
        clamped_x,
        clamped_y,
        max(1, int(screen_w)) & 0xFFFF,
        max(1, int(screen_h)) & 0xFFFF,
        pressure_u16,
        action_button,
        buttons,
    )


def _float_to_i16_scroll(value: float) -> int:
    clamped = max(-16.0, min(16.0, float(value)))
    scaled = int(round((clamped / 16.0) * 32767.0))
    return max(-32768, min(32767, scaled))


def encode_inject_scroll(
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    h_scroll: float,
    v_scroll: float,
    buttons: int = 0,
) -> bytes:
    clamped_x = max(0, min(screen_w, int(x)))
    clamped_y = max(0, min(screen_h, int(y)))
    return struct.pack(
        ">BiiHHhhI",
        TYPE_INJECT_SCROLL_EVENT,
        clamped_x,
        clamped_y,
        max(1, int(screen_w)) & 0xFFFF,
        max(1, int(screen_h)) & 0xFFFF,
        _float_to_i16_scroll(h_scroll),
        _float_to_i16_scroll(v_scroll),
        buttons,
    )


def encode_back_or_screen_on(action: int = AKEY_EVENT_ACTION_DOWN) -> bytes:
    return struct.pack(">BB", TYPE_BACK_OR_SCREEN_ON, action & 0xFF)


def encode_set_clipboard(text: str, sequence: int, paste: bool = False) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > CLIPBOARD_TEXT_MAX_BYTES:
        # Truncate cleanly on UTF-8 boundary
        raw = raw[:CLIPBOARD_TEXT_MAX_BYTES]
        while raw and (raw[-1] & 0xC0) == 0x80:
            raw = raw[:-1]
        if raw and (raw[-1] & 0x80):
            # Drop potentially incomplete multibyte lead byte
            raw = raw[:-1]
    return struct.pack(">BQBI", TYPE_SET_CLIPBOARD, sequence & 0xFFFFFFFFFFFFFFFF, 1 if paste else 0, len(raw)) + raw


def encode_set_display_power(on: bool) -> bytes:
    return struct.pack(">BB", TYPE_SET_DISPLAY_POWER, 1 if on else 0)


def encode_rotate_device() -> bytes:
    return struct.pack(">B", TYPE_ROTATE_DEVICE)


def encode_scan_file(remote_path: str) -> bytes:
    raw = remote_path.encode("utf-8")
    return struct.pack(">BI", TYPE_SCAN_FILE, len(raw)) + raw

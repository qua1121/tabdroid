"""Unit tests for scrcpy v5.0.1 binary wire protocol encoding and header parsing."""

import struct

from PySide6.QtCore import Qt

from tabdroid.core.scrcpy_protocol import (
    AKEYCODE_A,
    AKEYCODE_ENTER,
    AKEY_EVENT_ACTION_DOWN,
    AMETA_CTRL_LEFT_ON,
    AMETA_CTRL_ON,
    AMOTION_EVENT_ACTION_DOWN,
    AMOTION_EVENT_BUTTON_PRIMARY,
    PACKET_FLAG_CONFIG,
    PACKET_FLAG_KEY_FRAME,
    PACKET_FLAG_SESSION,
    POINTER_ID_MOUSE,
    TYPE_INJECT_KEYCODE,
    TYPE_INJECT_SCROLL_EVENT,
    TYPE_INJECT_TEXT,
    TYPE_INJECT_TOUCH_EVENT,
    TYPE_SCAN_FILE,
    TYPE_SET_CLIPBOARD,
    TYPE_SET_DISPLAY_POWER,
    encode_inject_keycode,
    encode_inject_scroll,
    encode_inject_text,
    encode_inject_touch,
    encode_scan_file,
    encode_set_clipboard,
    encode_set_display_power,
    parse_video_packet_header,
    qt_key_to_android,
    qt_modifiers_to_android,
)


def test_parse_session_meta_header():
    flags = (PACKET_FLAG_SESSION >> 32) | 1
    hdr = struct.pack(">III", flags, 1080, 2400)
    parsed = parse_video_packet_header(hdr)
    assert parsed.is_session_meta is True
    assert parsed.payload_size == 0
    assert parsed.width == 1080
    assert parsed.height == 2400
    assert parsed.is_client_resize is True


def test_parse_config_and_keyframe_headers():
    hdr_cfg = struct.pack(">QI", PACKET_FLAG_CONFIG, 42)
    cfg = parse_video_packet_header(hdr_cfg)
    assert cfg.is_session_meta is False
    assert cfg.is_config is True
    assert cfg.is_keyframe is False
    assert cfg.payload_size == 42

    hdr_kf = struct.pack(">QI", PACKET_FLAG_KEY_FRAME | 123456, 8192)
    kf = parse_video_packet_header(hdr_kf)
    assert kf.is_session_meta is False
    assert kf.is_config is False
    assert kf.is_keyframe is True
    assert kf.pts == 123456
    assert kf.payload_size == 8192


def test_encode_inject_touch():
    pkt = encode_inject_touch(
        action=AMOTION_EVENT_ACTION_DOWN,
        x=540,
        y=1200,
        screen_w=1080,
        screen_h=2400,
    )
    assert len(pkt) == 32
    msg_type, action, pointer_id, x, y, w, h, pressure, act_btn, btns = struct.unpack(">BBQiiHHHII", pkt)
    assert msg_type == TYPE_INJECT_TOUCH_EVENT
    assert action == AMOTION_EVENT_ACTION_DOWN
    assert pointer_id == POINTER_ID_MOUSE
    assert (x, y, w, h) == (540, 1200, 1080, 2400)
    assert pressure == 0xFFFF
    assert act_btn == AMOTION_EVENT_BUTTON_PRIMARY
    assert btns == AMOTION_EVENT_BUTTON_PRIMARY


def test_encode_inject_scroll():
    pkt = encode_inject_scroll(100, 200, 1080, 2400, h_scroll=0.0, v_scroll=16.0)
    assert len(pkt) == 21
    msg_type, x, y, w, h, hs, vs, btns = struct.unpack(">BiiHHhhI", pkt)
    assert msg_type == TYPE_INJECT_SCROLL_EVENT
    assert (x, y, w, h) == (100, 200, 1080, 2400)
    assert hs == 0
    assert vs == 32767
    assert btns == 0


def test_encode_inject_keycode_and_text():
    pkt_key = encode_inject_keycode(AKEY_EVENT_ACTION_DOWN, AKEYCODE_ENTER, 0, AMETA_CTRL_ON)
    assert len(pkt_key) == 14
    assert struct.unpack(">BBiii", pkt_key) == (TYPE_INJECT_KEYCODE, 0, AKEYCODE_ENTER, 0, AMETA_CTRL_ON)

    pkt_txt = encode_inject_text("hello")
    assert pkt_txt[:5] == struct.pack(">BI", TYPE_INJECT_TEXT, 5)
    assert pkt_txt[5:] == b"hello"


def test_encode_clipboard_display_power_and_scan_file():
    pkt_clip = encode_set_clipboard("안녕하세요", sequence=77, paste=True)
    raw = "안녕하세요".encode("utf-8")
    assert pkt_clip[:14] == struct.pack(">BQBI", TYPE_SET_CLIPBOARD, 77, 1, len(raw))
    assert pkt_clip[14:] == raw

    assert encode_set_display_power(False) == struct.pack(">BB", TYPE_SET_DISPLAY_POWER, 0)
    assert encode_set_display_power(True) == struct.pack(">BB", TYPE_SET_DISPLAY_POWER, 1)

    path = "/storage/emulated/0/Download/test.png"
    pkt_scan = encode_scan_file(path)
    assert pkt_scan == struct.pack(">BI", TYPE_SCAN_FILE, len(path.encode("utf-8"))) + path.encode("utf-8")


def test_qt_key_and_modifier_mapping():
    assert qt_key_to_android(int(Qt.Key.Key_A)) == AKEYCODE_A
    assert qt_key_to_android(int(Qt.Key.Key_Return)) == AKEYCODE_ENTER
    meta = qt_modifiers_to_android(Qt.KeyboardModifier.ControlModifier)
    assert (meta & (AMETA_CTRL_ON | AMETA_CTRL_LEFT_ON)) == (AMETA_CTRL_ON | AMETA_CTRL_LEFT_ON)

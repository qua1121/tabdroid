"""Unit tests for Hangul/English IME routing, coordinate mapping, and clipboard loop prevention."""

from PySide6.QtCore import QRect

from tabdroid.core.session import is_pure_ascii_injectable
from tabdroid.ui.main_window import ClipboardSyncCoordinator
from tabdroid.ui.screen_canvas import map_widget_to_device


def test_ascii_vs_hangul_routing():
    assert is_pure_ascii_injectable("hello world 123!") is True
    assert is_pure_ascii_injectable("a") is True
    assert is_pure_ascii_injectable("가") is False
    assert is_pure_ascii_injectable("한글abc") is False
    assert is_pure_ascii_injectable("") is False


def test_clipboard_loop_suppression():
    coord = ClipboardSyncCoordinator()

    # Normal PC copy should be forwarded
    assert coord.should_forward_pc_change("hello", now=10.0) is True

    # Device sends "from_phone" while PC has "hello" -> update PC clipboard and suppress echo
    assert coord.mark_received_from_device("from_phone", "hello", now=10.0) is True
    assert coord.should_forward_pc_change("from_phone", now=10.1) is False
    # Even after suppression window expires, identical text isn't re-forwarded
    assert coord.should_forward_pc_change("from_phone", now=12.0) is False

    # User copies new text on PC after suppression window -> forwarded
    assert coord.should_forward_pc_change("new_pc_copy", now=12.0) is True

    # IME restore suppresses echo of restored text
    coord.mark_restore_pc_clipboard("new_pc_copy", now=20.0)
    assert coord.should_forward_pc_change("new_pc_copy", now=20.1) is False


def test_widget_to_device_coordinate_mapping():
    draw_rect = QRect(100, 50, 400, 800)
    assert map_widget_to_device(100, 50, draw_rect, 1080, 2160) == (0, 0)
    assert map_widget_to_device(300, 450, draw_rect, 1080, 2160) == (540, 1080)
    # Outside letterbox area returns None
    assert map_widget_to_device(10, 10, draw_rect, 1080, 2160) is None

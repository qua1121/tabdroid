"""Interactive Android screen canvas with touch/scroll, Linux IME (Hangul/English), and drag-and-drop."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QImage,
    QInputMethodEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QApplication, QWidget

from tabdroid.core.scrcpy_protocol import (
    AKEYCODE_BACK,
    AKEY_EVENT_ACTION_DOWN,
    AKEY_EVENT_ACTION_UP,
    AMOTION_EVENT_ACTION_DOWN,
    AMOTION_EVENT_ACTION_MOVE,
    AMOTION_EVENT_ACTION_UP,
    AMOTION_EVENT_BUTTON_PRIMARY,
    AMOTION_EVENT_BUTTON_SECONDARY,
    AMOTION_EVENT_BUTTON_TERTIARY,
    qt_key_to_android,
    qt_modifiers_to_android,
)
from tabdroid.core.session import DeviceSession, is_pure_ascii_injectable

if TYPE_CHECKING:
    pass


def map_widget_to_device(
    wx: float,
    wy: float,
    draw_rect: QRect,
    video_w: int,
    video_h: int,
) -> tuple[int, int] | None:
    """Map widget coordinates to Android video coordinates; returns None if outside screen rect."""
    if draw_rect.isEmpty() or video_w <= 0 or video_h <= 0:
        return None
    if not draw_rect.contains(int(wx), int(wy)):
        return None
    rel_x = (wx - draw_rect.x()) / max(1, draw_rect.width())
    rel_y = (wy - draw_rect.y()) / max(1, draw_rect.height())
    dx = max(0, min(video_w - 1, int(rel_x * video_w)))
    dy = max(0, min(video_h - 1, int(rel_y * video_h)))
    return dx, dy


def _qt_buttons_to_android(buttons: Qt.MouseButton) -> int:
    mask = 0
    if buttons & Qt.MouseButton.LeftButton:
        mask |= AMOTION_EVENT_BUTTON_PRIMARY
    if buttons & Qt.MouseButton.RightButton:
        mask |= AMOTION_EVENT_BUTTON_SECONDARY
    if buttons & Qt.MouseButton.MiddleButton:
        mask |= AMOTION_EVENT_BUTTON_TERTIARY
    return mask


def _qt_button_to_android(button: Qt.MouseButton) -> int:
    if button == Qt.MouseButton.LeftButton:
        return AMOTION_EVENT_BUTTON_PRIMARY
    if button == Qt.MouseButton.RightButton:
        return AMOTION_EVENT_BUTTON_SECONDARY
    if button == Qt.MouseButton.MiddleButton:
        return AMOTION_EVENT_BUTTON_TERTIARY
    return 0


class ScreenCanvas(QWidget):
    """Renders Android video frames and translates mouse, keyboard/IME, and file drops."""

    files_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: DeviceSession | None = None
        self._frame: QImage | None = None
        self._video_w = 0
        self._video_h = 0
        self._draw_rect = QRect()
        self._preedit_text = ""
        self._drag_active = False
        self._left_pressed = False

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setAcceptDrops(True)
        self.setMouseTracking(False)
        self.setMinimumSize(320, 480)

    def set_session(self, session: DeviceSession | None) -> None:
        self._session = session
        if session is None:
            self._frame = None
            self._video_w = 0
            self._video_h = 0
            self._preedit_text = ""
        self.update()

    def update_frame(self, img: QImage, w: int, h: int) -> None:
        self._frame = img
        self._video_w = w
        self._video_h = h
        self.update()

    def _compute_draw_rect(self) -> QRect:
        if self._video_w <= 0 or self._video_h <= 0:
            return QRect()
        ww = self.width()
        wh = self.height()
        if ww <= 0 or wh <= 0:
            return QRect()
        scale = min(ww / self._video_w, wh / self._video_h)
        dw = max(1, int(self._video_w * scale))
        dh = max(1, int(self._video_h * scale))
        dx = (ww - dw) // 2
        dy = (wh - dh) // 2
        return QRect(dx, dy, dw, dh)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0F172A"))

        if self._frame is not None and not self._frame.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._draw_rect = self._compute_draw_rect()
            painter.drawImage(self._draw_rect, self._frame)
        else:
            self._draw_rect = QRect()
            painter.setPen(QColor("#94A3B8"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "기기 화면을 불러오는 중...")

        # Linux IME Hangul pre-edit composition preview badge
        if self._preedit_text:
            font = QFont(self.font())
            font.setPointSize(13)
            font.setBold(True)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            text_w = metrics.horizontalAdvance(self._preedit_text) + 28
            text_h = metrics.height() + 14
            box = QRect(
                max(12, (self.width() - text_w) // 2),
                max(12, self.height() - text_h - 18),
                min(self.width() - 24, text_w),
                text_h,
            )
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(QColor(15, 23, 42, 220))
            painter.setPen(QPen(QColor("#38BDF8"), 1.5))
            painter.drawRoundedRect(box, 8, 8)
            painter.setPen(QColor("#F8FAFC"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self._preedit_text)

        # Drag-and-drop overlay
        if self._drag_active:
            painter.fillRect(self.rect(), QColor(14, 165, 233, 45))
            pen = QPen(QColor("#38BDF8"), 3, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(self.rect().adjusted(8, 8, -8, -8))
            font = QFont(self.font())
            font.setPointSize(14)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#E0F2FE"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "여기에 파일을 놓으면 기기의 내장 Download 폴더로 전송됩니다",
            )

    # --- Mouse & Touch ---

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus()
        if not self._session:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._session.inject_keycode(AKEY_EVENT_ACTION_DOWN, AKEYCODE_BACK)
            self._session.inject_keycode(AKEY_EVENT_ACTION_UP, AKEYCODE_BACK)
            return

        coords = map_widget_to_device(
            event.position().x(),
            event.position().y(),
            self._draw_rect,
            self._video_w,
            self._video_h,
        )
        if coords is None:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._left_pressed = True
        x, y = coords
        self._session.inject_touch(
            action=AMOTION_EVENT_ACTION_DOWN,
            x=x,
            y=y,
            pressure=1.0,
            action_button=_qt_button_to_android(event.button()),
            buttons=_qt_buttons_to_android(event.buttons()),
        )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._session or not self._left_pressed:
            return
        # Clamp move coordinates to draw_rect even if pointer drags slightly outside
        if self._draw_rect.isEmpty():
            return
        cx = max(self._draw_rect.left(), min(self._draw_rect.right(), int(event.position().x())))
        cy = max(self._draw_rect.top(), min(self._draw_rect.bottom(), int(event.position().y())))
        coords = map_widget_to_device(cx, cy, self._draw_rect, self._video_w, self._video_h)
        if coords is None:
            return
        x, y = coords
        self._session.inject_touch(
            action=AMOTION_EVENT_ACTION_MOVE,
            x=x,
            y=y,
            pressure=1.0,
            action_button=0,
            buttons=_qt_buttons_to_android(event.buttons()),
        )

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self._session or event.button() == Qt.MouseButton.RightButton:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._left_pressed = False
        if self._draw_rect.isEmpty():
            return
        cx = max(self._draw_rect.left(), min(self._draw_rect.right(), int(event.position().x())))
        cy = max(self._draw_rect.top(), min(self._draw_rect.bottom(), int(event.position().y())))
        coords = map_widget_to_device(cx, cy, self._draw_rect, self._video_w, self._video_h)
        if coords is None:
            return
        x, y = coords
        self._session.inject_touch(
            action=AMOTION_EVENT_ACTION_UP,
            x=x,
            y=y,
            pressure=0.0,
            action_button=_qt_button_to_android(event.button()),
            buttons=_qt_buttons_to_android(event.buttons()),
        )

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self._session:
            return
        coords = map_widget_to_device(
            event.position().x(),
            event.position().y(),
            self._draw_rect,
            self._video_w,
            self._video_h,
        )
        if coords is None:
            return
        delta = event.angleDelta()
        h_scroll = max(-16.0, min(16.0, delta.x() / 120.0))
        v_scroll = max(-16.0, min(16.0, delta.y() / 120.0))
        if h_scroll == 0.0 and v_scroll == 0.0:
            return
        self._session.inject_scroll(coords[0], coords[1], h_scroll, v_scroll, _qt_buttons_to_android(event.buttons()))

    # --- Keyboard & Linux IME (Hangul / English) ---

    def inputMethodQuery(self, query: Qt.InputMethodQuery):
        if query == Qt.InputMethodQuery.ImCursorRectangle:
            return QRect(max(0, self.width() // 2), max(0, self.height() - 48), 2, 24)
        return super().inputMethodQuery(query)

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        self._preedit_text = event.preeditString() or ""
        commit = event.commitString()
        if commit and self._session:
            prev_clip = QApplication.clipboard().text()
            self._session.inject_ime_text(commit, previous_pc_clipboard=prev_clip)
        self.update()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._session:
            super().keyPressEvent(event)
            return

        mods = event.modifiers()
        qt_key = event.key()
        android_key = qt_key_to_android(qt_key)
        android_meta = qt_modifiers_to_android(mods)

        # Ctrl/Alt shortcuts or non-printable navigation/control keys -> INJECT_KEYCODE
        has_ctrl_or_alt = bool(mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier))
        text = event.text()

        if has_ctrl_or_alt or not text or ord(text[0]) < 0x20 or qt_key in (
            int(Qt.Key.Key_Return),
            int(Qt.Key.Key_Enter),
            int(Qt.Key.Key_Backspace),
            int(Qt.Key.Key_Tab),
            int(Qt.Key.Key_Escape),
            int(Qt.Key.Key_Delete),
        ):
            if android_key is not None:
                self._session.inject_keycode(
                    AKEY_EVENT_ACTION_DOWN,
                    android_key,
                    repeat=1 if event.isAutoRepeat() else 0,
                    meta_state=android_meta,
                )
                event.accept()
                return

        if text and is_pure_ascii_injectable(text):
            self._session.inject_text(text)
            event.accept()
            return

        if text:
            # Non-ASCII committed outside inputMethodEvent (e.g., direct dead-key / compose)
            prev_clip = QApplication.clipboard().text()
            self._session.inject_ime_text(text, previous_pc_clipboard=prev_clip)
            event.accept()
            return

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if not self._session:
            super().keyReleaseEvent(event)
            return
        mods = event.modifiers()
        qt_key = event.key()
        android_key = qt_key_to_android(qt_key)
        has_ctrl_or_alt = bool(mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier))
        text = event.text()
        if (has_ctrl_or_alt or not text or ord(text[0]) < 0x20 or qt_key in (
            int(Qt.Key.Key_Return),
            int(Qt.Key.Key_Enter),
            int(Qt.Key.Key_Backspace),
            int(Qt.Key.Key_Tab),
            int(Qt.Key.Key_Escape),
            int(Qt.Key.Key_Delete),
        )) and android_key is not None:
            self._session.inject_keycode(
                AKEY_EVENT_ACTION_UP,
                android_key,
                repeat=0,
                meta_state=qt_modifiers_to_android(mods),
            )
            event.accept()
            return
        super().keyReleaseEvent(event)

    # --- Drag and Drop ---

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._session and event.mimeData().hasUrls():
            local_files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if local_files:
                self._drag_active = True
                self.update()
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drag_active = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._drag_active = False
        self.update()
        if not self._session or not event.mimeData().hasUrls():
            event.ignore()
            return
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            event.ignore()

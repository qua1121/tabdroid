"""Low-latency H.264 video stream reader and PyAV decoder worker for scrcpy-server v5.0.1."""

from __future__ import annotations

import socket
import struct
import threading
from typing import Callable

import av
from PySide6.QtGui import QImage

from tabdroid.core.scrcpy_protocol import CODEC_ID_H264, parse_video_packet_header


def recv_exact(sock: socket.socket, n: int) -> bytes:
    """Read exactly `n` bytes from socket, or raise EOFError if closed early."""
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("Video socket closed")
        buf.extend(chunk)
    return bytes(buf)


def frame_to_rgb24(frame: av.VideoFrame) -> av.VideoFrame:
    """Convert an av.VideoFrame to rgb24, falling back to explicit BT.709/MPEG if swscale rejects metadata."""
    try:
        return frame.reformat(format="rgb24")
    except (av.FFmpegError, OSError):
        return frame.reformat(format="rgb24", src_colorspace="ITU709", src_color_range="MPEG")


class VideoDecoderWorker:
    """Decodes scrcpy-server H.264 stream on a standard daemon thread without QThread deadlocks."""

    def __init__(
        self,
        sock: socket.socket,
        on_frame: Callable[[QImage, int, int], None],
        on_size: Callable[[int, int], None],
        on_error: Callable[[str], None],
        on_closed: Callable[[], None],
    ) -> None:
        self._sock = sock
        self._on_frame = on_frame
        self._on_size = on_size
        self._on_error = on_error
        self._on_closed = on_closed

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.device_name = ""
        self.width = 0
        self.height = 0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="VideoDecoder", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 1.5) -> None:
        self._stop_event.set()
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
        t = self._thread
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout=timeout)

    def _run(self) -> None:
        try:
            # 1. Dummy byte
            dummy = recv_exact(self._sock, 1)
            if dummy != b"\x00":
                raise RuntimeError(f"예상치 못한 scrcpy 핸드셰이크 바이트: {dummy!r}")

            # 2. 64-byte UTF-8 null-padded device name
            raw_name = recv_exact(self._sock, 64)
            self.device_name = raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="replace")

            # 3. 4-byte codec ID
            codec_id = struct.unpack(">I", recv_exact(self._sock, 4))[0]
            if codec_id == 0:
                raise RuntimeError("기기에서 비디오 스트림이 비활성화되었습니다.")
            if codec_id == 1:
                raise RuntimeError("기기 비디오 인코더 구성 오류가 발생했습니다.")
            if codec_id != CODEC_ID_H264:
                raise RuntimeError(f"지원하지 않는 비디오 코덱 ID: 0x{codec_id:08x}")

            codec = av.CodecContext.create("h264", "r")
            codec.thread_count = 1
            pending_config = b""

            while not self._stop_event.is_set():
                hdr_bytes = recv_exact(self._sock, 12)
                hdr = parse_video_packet_header(hdr_bytes)

                if hdr.is_session_meta:
                    self.width = hdr.width
                    self.height = hdr.height
                    self._on_size(hdr.width, hdr.height)
                    continue

                if hdr.payload_size <= 0:
                    continue

                payload = recv_exact(self._sock, hdr.payload_size)

                if hdr.is_config:
                    pending_config = payload
                    try:
                        codec.decode(av.Packet(payload))
                    except (av.FFmpegError, OSError):
                        pass
                    continue

                if pending_config:
                    data = pending_config + payload
                    pending_config = b""
                else:
                    data = payload

                try:
                    packets = codec.decode(av.Packet(data))
                except (av.FFmpegError, OSError):
                    continue

                if not packets:
                    continue

                frame = packets[-1]
                rgb_frame = frame_to_rgb24(frame)
                plane = rgb_frame.planes[0]
                img = QImage(
                    bytes(plane),
                    rgb_frame.width,
                    rgb_frame.height,
                    plane.line_size,
                    QImage.Format.Format_RGB888,
                ).copy()
                self._on_frame(img, rgb_frame.width, rgb_frame.height)
        except (EOFError, OSError):
            if not self._stop_event.is_set():
                self._on_closed()
        except Exception as exc:
            if not self._stop_event.is_set():
                self._on_error(str(exc))

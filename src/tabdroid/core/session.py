"""DeviceSession orchestrating scrcpy-server lifecycle, input, clipboard, and clean teardown."""

from __future__ import annotations

import secrets
import socket
import struct
import subprocess
import threading
import time

from PySide6.QtCore import QObject, Signal

from tabdroid.config import (
    AppConfig,
    DEX_OVERLAY_SPEC,
    RESOLUTION_PRESET_MAP,
    SCRCPY_SERVER_FILENAME,
    SCRCPY_SERVER_VERSION,
    find_scrcpy_server_jar,
)
from tabdroid.core.adb_client import AdbClient
from tabdroid.core.display_guard import DisplaySnapshot, DisplayStateGuard
from tabdroid.core.scrcpy_protocol import (
    DEVICE_MSG_TYPE_ACK_CLIPBOARD,
    DEVICE_MSG_TYPE_CLIPBOARD,
    DEVICE_MSG_TYPE_UHID_OUTPUT,
    encode_back_or_screen_on,
    encode_inject_keycode,
    encode_inject_scroll,
    encode_inject_text,
    encode_inject_touch,
    encode_rotate_device,
    encode_scan_file,
    encode_set_clipboard,
    encode_set_display_power,
)
from tabdroid.core.video_decoder import VideoDecoderWorker, recv_exact


def is_pure_ascii_injectable(text: str) -> bool:
    """Return True if text can be injected directly via scrcpy TYPE_INJECT_TEXT."""
    if not text:
        return False
    return all(0x20 <= ord(ch) <= 0x7E for ch in text)


def build_scrcpy_server_args(
    remote_jar: str,
    scid_hex: str,
    config: AppConfig,
    display_id: int = 0,
    new_display_size: str | None = None,
) -> str:
    """Build the remote `app_process ... com.genymobile.scrcpy.Server` command string."""
    parts = [
        f"CLASSPATH={remote_jar} app_process / com.genymobile.scrcpy.Server {SCRCPY_SERVER_VERSION}",
        f"scid={scid_hex}",
        "tunnel_forward=true",
        "audio=false",
        "video=true",
        "control=true",
        "cleanup=true",
        "clipboard_autosync=true",
    ]
    if config.prevent_auto_lock:
        parts.append("keep_active=true")
        parts.append("stay_awake=true")

    if display_id > 0:
        parts.append(f"display_id={display_id}")
        parts.append("power_on=false")
    elif new_display_size is not None:
        parts.append(f"new_display={new_display_size}")
        parts.append("power_on=false")
    else:
        parts.append(f"max_size={config.max_size}")
        parts.append("power_on=true")

    parts.append(f"video_bit_rate={config.video_bit_rate}")
    parts.append(f"max_fps={config.max_fps}")
    return " ".join(parts)


class DeviceSession(QObject):
    """Owns a single isolated scrcpy-server connection and display guard for one tab."""

    connected = Signal(str, str)  # serial, effective_display_mode
    frame_ready = Signal(object, int, int)  # QImage, w, h
    video_size_changed = Signal(int, int)
    display_mode_changed = Signal(str, str)  # mode, notice
    device_clipboard_received = Signal(str)
    ime_clipboard_restore_requested = Signal(str)
    error_occurred = Signal(str)
    disconnected = Signal(str)
    cleanup_finished = Signal(bool)  # True if display/overlay restore succeeded

    def __init__(
        self,
        adb: AdbClient,
        serial: str,
        config: AppConfig,
        display_guard: DisplayStateGuard,
        resolution_preset: str | None = None,
        use_samsung_dex: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.config = config
        self.display_guard = display_guard
        preset = resolution_preset if resolution_preset is not None else config.resolution_preset
        self.resolution_preset = preset if preset in RESOLUTION_PRESET_MAP else "auto"
        self.use_samsung_dex = use_samsung_dex or (self.resolution_preset == "dex")
        self._new_display_size: str | None = (
            None if self.use_samsung_dex else RESOLUTION_PRESET_MAP[self.resolution_preset][1]
        )
        self._active_display_id: int = 0

        self._scid = secrets.randbelow(0x7FFFFFFF)
        self._scid_hex = f"{self._scid:08x}"
        self._local_port: int | None = None
        self._server_proc: subprocess.Popen[str] | None = None
        self._video_sock: socket.socket | None = None
        self._control_sock: socket.socket | None = None
        self._control_lock = threading.Lock()
        self._decoder: VideoDecoderWorker | None = None
        self._ctrl_reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._cleanup_thread: threading.Thread | None = None
        self._snapshot: DisplaySnapshot | None = None

        self._stopping = threading.Event()
        self._stopped = False
        self._stop_lock = threading.Lock()

        self._seq_counter = 100
        self._ime_sequences: dict[int, str | None] = {}
        self._video_w = 0
        self._video_h = 0

    @property
    def video_size(self) -> tuple[int, int]:
        return self._video_w, self._video_h

    @property
    def applied_display_mode(self) -> str:
        return self._snapshot.applied_mode if self._snapshot else "none"

    @property
    def uses_virtual_display(self) -> bool:
        return self._new_display_size is not None or self.use_samsung_dex

    @property
    def active_display_id(self) -> int:
        return self._active_display_id

    def start(self) -> None:
        """Start the scrcpy-server connection asynchronously on a worker thread."""
        threading.Thread(target=self._start_worker, name=f"SessionStart-{self._scid_hex}", daemon=True).start()

    def _start_worker(self) -> None:
        try:
            jar_path = find_scrcpy_server_jar()
            if jar_path is None:
                raise FileNotFoundError(
                    f"{SCRCPY_SERVER_FILENAME} 파일을 찾을 수 없습니다. install.sh를 실행해 주세요."
                )

            remote_jar = f"/data/local/tmp/{SCRCPY_SERVER_FILENAME}"
            ok_push, push_msg = self.adb.push_server_jar(self.serial, jar_path, remote_jar)
            if not ok_push:
                raise RuntimeError(f"scrcpy-server 전송 실패: {push_msg}")

            local_port = self.adb.allocate_local_port()
            self._local_port = local_port
            ok_fwd, fwd_msg = self.adb.forward(self.serial, local_port, f"localabstract:scrcpy_{self._scid_hex}")
            if not ok_fwd:
                raise RuntimeError(f"ADB 포트 포워딩 실패: {fwd_msg}")

            # Capture display state BEFORE launching scrcpy or altering brightness/power/overlay
            self._snapshot = self.display_guard.capture_snapshot(self.serial)

            if self.use_samsung_dex:
                self._active_display_id = self._prepare_samsung_dex_display(jar_path)
            else:
                self._active_display_id = 0

            server_cmd = build_scrcpy_server_args(
                remote_jar=remote_jar,
                scid_hex=self._scid_hex,
                config=self.config,
                display_id=self._active_display_id,
                new_display_size=self._new_display_size,
            )

            cmd = [
                self.adb.adb_path,
                "-s",
                self.serial,
                "shell",
                server_cmd,
            ]
            self._server_proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            self._stderr_thread = threading.Thread(
                target=self._monitor_server_output,
                name=f"ServerLog-{self._scid_hex}",
                daemon=True,
            )
            self._stderr_thread.start()

            video_sock, control_sock = self._connect_sockets_with_retry(local_port)
            if self._stopping.is_set():
                video_sock.close()
                control_sock.close()
                return

            self._video_sock = video_sock
            self._control_sock = control_sock

            self._decoder = VideoDecoderWorker(
                sock=video_sock,
                on_frame=self._on_frame_ready,
                on_size=self._on_video_size_changed,
                on_error=self._on_stream_error,
                on_closed=self._on_stream_closed,
            )
            self._decoder.start()

            self._ctrl_reader_thread = threading.Thread(
                target=self._read_control_loop,
                name=f"CtrlRead-{self._scid_hex}",
                daemon=True,
            )
            self._ctrl_reader_thread.start()

            # When using new_display or Samsung DeX (display_id > 0), SET_DISPLAY_POWER targets
            # the virtual/secondary display, not the physical screen; dim physical display instead.
            if self.uses_virtual_display:
                effective = self.display_guard.apply_mode(
                    self._snapshot,
                    "min_brightness",
                    set_display_power_fn=None,
                )
            else:
                effective = self.display_guard.apply_mode(
                    self._snapshot,
                    self.config.display_mode,
                    set_display_power_fn=self.set_display_power,
                )
            self.connected.emit(self.serial, effective)
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            self.stop("연결 시작 중 오류가 발생했습니다.")

    def _prepare_samsung_dex_display(self, jar_path) -> int:
        """Locate an active secondary display or enable simulated secondary display for Samsung DeX."""
        assert self._snapshot is not None
        displays = self.adb.list_scrcpy_displays(self.serial, jar_path)
        secondary = [d.display_id for d in displays if d.display_id != 0]
        if secondary:
            self.display_guard.mark_dex_secondary_display_used(self._snapshot)
            return secondary[-1]

        overlay_spec = DEX_OVERLAY_SPEC
        ok = self.display_guard.enable_simulated_secondary_display(self._snapshot, overlay_spec)
        if not ok:
            raise RuntimeError(
                "ADB로 보조 디스플레이 시뮬레이션을 켤 수 없습니다. "
                "기기에서 '개발자 옵션 → 보조 디스플레이 시뮬레이션 (external,secure)'을 직접 켠 뒤 다시 연결해 주세요."
            )

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not self._stopping.is_set():
            time.sleep(0.4)
            displays = self.adb.list_scrcpy_displays(self.serial, jar_path)
            secondary = [d.display_id for d in displays if d.display_id != 0]
            if secondary:
                return secondary[-1]

        raise RuntimeError(
            "Samsung DeX 보조 디스플레이를 찾지 못했습니다. "
            "기기에서 '개발자 옵션 → 보조 디스플레이 시뮬레이션 (external,secure)'을 확인해 주세요."
        )

    def _connect_sockets_with_retry(self, local_port: int) -> tuple[socket.socket, socket.socket]:
        """Connect video socket first, then control socket, waiting for server readiness."""
        deadline = time.monotonic() + 10.0
        last_err: Exception | None = None
        while time.monotonic() < deadline and not self._stopping.is_set():
            if self._server_proc and self._server_proc.poll() is not None:
                raise RuntimeError("기기의 scrcpy-server가 예기치 않게 종료되었습니다.")
            video_sock: socket.socket | None = None
            control_sock: socket.socket | None = None
            try:
                video_sock = socket.create_connection(("127.0.0.1", local_port), timeout=2.0)
                video_sock.settimeout(None)
                peek = video_sock.recv(1, socket.MSG_PEEK)
                if not peek:
                    raise EOFError("scrcpy-server video socket not ready yet")

                control_sock = socket.create_connection(("127.0.0.1", local_port), timeout=2.0)
                control_sock.settimeout(None)
                return video_sock, control_sock
            except Exception as exc:
                last_err = exc
                for s in (control_sock, video_sock):
                    if s is not None:
                        try:
                            s.close()
                        except OSError:
                            pass
                time.sleep(0.15)
        raise RuntimeError(f"기기와 소켓 연결을 맺지 못했습니다: {last_err}")

    def _monitor_server_output(self) -> None:
        proc = self._server_proc
        if not proc:
            return
        streams = [s for s in (proc.stderr, proc.stdout) if s is not None]

        def _drain(stream) -> None:
            for line in iter(stream.readline, ""):
                low = line.lower()
                if (
                    "setdisplaypower" in low
                    or "could not change display power" in low
                    or ("display power" in low and "error" in low)
                ):
                    if (
                        not self._stopping.is_set()
                        and self._snapshot is not None
                        and self._snapshot.applied_mode == "off"
                    ):
                        mode = self.display_guard.fallback_to_min_brightness(self._snapshot)
                        self.display_mode_changed.emit(
                            mode,
                            "이 기기는 물리 화면 끄기를 지원하지 않아 최소 밝기 모드로 자동 전환했습니다.",
                        )

        threads = [threading.Thread(target=_drain, args=(st,), daemon=True) for st in streams]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    def _read_control_loop(self) -> None:
        sock = self._control_sock
        if not sock:
            return
        try:
            while not self._stopping.is_set():
                msg_type = recv_exact(sock, 1)[0]
                if msg_type == DEVICE_MSG_TYPE_CLIPBOARD:
                    length = struct.unpack(">I", recv_exact(sock, 4))[0]
                    raw = recv_exact(sock, length) if length > 0 else b""
                    text = raw.decode("utf-8", errors="replace")
                    if self.config.clipboard_autosync and text:
                        self.device_clipboard_received.emit(text)
                elif msg_type == DEVICE_MSG_TYPE_ACK_CLIPBOARD:
                    seq = struct.unpack(">Q", recv_exact(sock, 8))[0]
                    restore_prev = self._ime_sequences.pop(seq, None)
                    if restore_prev is not None and self.config.restore_clipboard_after_ime:
                        self.ime_clipboard_restore_requested.emit(restore_prev)
                elif msg_type == DEVICE_MSG_TYPE_UHID_OUTPUT:
                    _id, dlen = struct.unpack(">HH", recv_exact(sock, 4))
                    if dlen > 0:
                        recv_exact(sock, dlen)
                else:
                    break
        except (EOFError, OSError):
            pass

    def _on_frame_ready(self, img, w: int, h: int) -> None:
        self._video_w = w
        self._video_h = h
        self.frame_ready.emit(img, w, h)

    def _on_video_size_changed(self, w: int, h: int) -> None:
        self._video_w = w
        self._video_h = h
        self.video_size_changed.emit(w, h)

    def _on_stream_error(self, msg: str) -> None:
        if not self._stopping.is_set():
            self.error_occurred.emit(msg)
            self.stop(msg)

    def _on_stream_closed(self) -> None:
        if not self._stopping.is_set():
            self.stop("기기와의 화면 스트림 연결이 종료되었습니다.")

    def _send_control(self, payload: bytes) -> bool:
        sock = self._control_sock
        if sock is None or self._stopping.is_set():
            return False
        with self._control_lock:
            try:
                sock.sendall(payload)
                return True
            except OSError:
                return False

    # --- Public Control Actions ---

    def set_display_power(self, on: bool) -> bool:
        return self._send_control(encode_set_display_power(on))

    def switch_display_mode(self, mode: str) -> str:
        if self._snapshot is None:
            return mode
        if self.uses_virtual_display and mode == "off":
            self.display_mode_changed.emit(
                "min_brightness",
                "Samsung DeX 또는 고정 해상도 모드에서는 물리 화면 보호를 위해 최소 밝기가 유지됩니다.",
            )
            return "min_brightness"
        effective = self.display_guard.apply_mode(
            self._snapshot,
            mode,
            set_display_power_fn=self.set_display_power,
        )
        self.display_mode_changed.emit(effective, "")
        return effective

    def inject_touch(
        self,
        action: int,
        x: int,
        y: int,
        pressure: float,
        action_button: int,
        buttons: int,
    ) -> None:
        if self._video_w <= 0 or self._video_h <= 0:
            return
        self._send_control(
            encode_inject_touch(
                action=action,
                x=x,
                y=y,
                screen_w=self._video_w,
                screen_h=self._video_h,
                pressure=pressure,
                action_button=action_button,
                buttons=buttons,
            )
        )

    def inject_scroll(self, x: int, y: int, h_scroll: float, v_scroll: float, buttons: int = 0) -> None:
        if self._video_w <= 0 or self._video_h <= 0:
            return
        self._send_control(
            encode_inject_scroll(
                x=x,
                y=y,
                screen_w=self._video_w,
                screen_h=self._video_h,
                h_scroll=h_scroll,
                v_scroll=v_scroll,
                buttons=buttons,
            )
        )

    def inject_keycode(self, action: int, keycode: int, repeat: int = 0, meta_state: int = 0) -> None:
        self._send_control(encode_inject_keycode(action, keycode, repeat, meta_state))

    def inject_text(self, text: str) -> None:
        if not text:
            return
        self._send_control(encode_inject_text(text))

    def inject_ime_text(self, text: str, previous_pc_clipboard: str | None = None) -> None:
        """Route ASCII text directly and non-ASCII (e.g. Hangul) via clipboard paste."""
        if not text:
            return
        if is_pure_ascii_injectable(text):
            self.inject_text(text)
            return

        with self._control_lock:
            self._seq_counter += 1
            seq = self._seq_counter
            if previous_pc_clipboard is not None:
                self._ime_sequences[seq] = previous_pc_clipboard
        self._send_control(encode_set_clipboard(text, sequence=seq, paste=True))

    def send_clipboard_to_device(self, text: str) -> None:
        if not text:
            return
        with self._control_lock:
            self._seq_counter += 1
            seq = self._seq_counter
        self._send_control(encode_set_clipboard(text, sequence=seq, paste=False))

    def press_back_or_screen_on(self, action: int) -> None:
        self._send_control(encode_back_or_screen_on(action))

    def rotate_device(self) -> None:
        self._send_control(encode_rotate_device())

    def scan_file(self, remote_path: str) -> None:
        self._send_control(encode_scan_file(remote_path))

    # --- Clean Non-Blocking Teardown ---

    def stop(self, reason: str = "연결을 종료했습니다.", wait_cleanup: bool = False) -> None:
        with self._stop_lock:
            already_stopped = self._stopped
            if not already_stopped:
                self._stopped = True
                self._stopping.set()
                # Fast-path: restore display power over control socket before closing sockets
                if (
                    self._snapshot is not None
                    and self._snapshot.applied_mode == "off"
                    and self._control_sock is not None
                ):
                    target_on = True if self._snapshot.original_screen_on is None else self._snapshot.original_screen_on
                    self._send_control_raw(target_on)

                # Close sockets immediately so decoder & control reader threads unblock without stalling
                ctrl_sock = self._control_sock
                vid_sock = self._video_sock
                self._control_sock = None
                self._video_sock = None
                for sock in (ctrl_sock, vid_sock):
                    if sock is not None:
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                        try:
                            sock.close()
                        except OSError:
                            pass

                self._cleanup_thread = threading.Thread(
                    target=self._cleanup_worker,
                    name=f"SessionCleanup-{self._scid_hex}",
                    daemon=True,
                )
                self._cleanup_thread.start()

        if not already_stopped:
            self.disconnected.emit(reason)

        if wait_cleanup and self._cleanup_thread is not None:
            if threading.current_thread() is not self._cleanup_thread:
                self._cleanup_thread.join(timeout=4.0)

    def _cleanup_worker(self) -> None:
        restored_ok = True
        # 1. Restore DeX secondary display (turn off overlay_display_devices) & brightness FIRST
        try:
            if self._snapshot is not None:
                restored_ok = self.display_guard.restore(self._snapshot, set_display_power_fn=None)
        except Exception:
            restored_ok = False

        # 2. Stop video decoder worker
        try:
            if self._decoder is not None:
                self._decoder.stop(timeout=1.0)
        except Exception:
            pass

        # 3. Terminate remote scrcpy-server process
        proc = self._server_proc
        self._server_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.8)
                except Exception:
                    pass

        try:
            self.adb.shell(self.serial, f"pkill -f 'scid={self._scid_hex}' 2>/dev/null || true", timeout=2.0)
        except Exception:
            pass

        # 4. Remove ADB port forward
        if self._local_port is not None:
            try:
                self.adb.remove_forward(self.serial, self._local_port)
            except Exception:
                pass
            self._local_port = None

        self.cleanup_finished.emit(restored_ok)

    def _send_control_raw(self, on: bool) -> bool:
        """Send display power packet during teardown (ignoring _stopping flag)."""
        sock = self._control_sock
        if sock is None:
            return False
        with self._control_lock:
            try:
                sock.sendall(encode_set_display_power(on))
                return True
            except OSError:
                return False

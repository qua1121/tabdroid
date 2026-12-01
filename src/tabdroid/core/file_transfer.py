"""Background worker for drag-and-drop file transfer to Android internal Download folder."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Signal

from tabdroid.config import DEFAULT_DOWNLOAD_DIR
from tabdroid.core.adb_client import AdbClient


class FileTransferWorker(QThread):
    """Pushes local files to `/storage/emulated/0/Download/` and triggers media scan."""

    file_started = Signal(str, int, int)  # filename, index (1-based), total
    progress_changed = Signal(int)  # 0..100 overall or current file
    file_finished = Signal(str, bool, str)  # filename, success, message
    all_finished = Signal(int, int)  # succeeded_count, total_count

    def __init__(
        self,
        adb: AdbClient,
        serial: str,
        file_paths: list[str],
        remote_dir: str = DEFAULT_DOWNLOAD_DIR,
        scan_file_fn: Callable[[str], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._adb = adb
        self._serial = serial
        self._file_paths = file_paths
        self._remote_dir = remote_dir
        self._scan_file_fn = scan_file_fn

    def run(self) -> None:
        total = len(self._file_paths)
        succeeded = 0
        for idx, raw_path in enumerate(self._file_paths, start=1):
            p = Path(raw_path)
            self.file_started.emit(p.name, idx, total)
            self.progress_changed.emit(0)

            ok, remote_path, detail = self._adb.push_file(
                self._serial,
                p,
                remote_dir=self._remote_dir,
                progress_cb=lambda pct: self.progress_changed.emit(pct),
            )
            if ok:
                succeeded += 1
                if self._scan_file_fn is not None:
                    try:
                        self._scan_file_fn(remote_path)
                    except Exception:
                        pass
                else:
                    self._adb.shell(
                        self._serial,
                        f'am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "file://{remote_path}"',
                        timeout=4.0,
                    )
                self.file_finished.emit(p.name, True, f"저장 완료: {remote_path}")
            else:
                self.file_finished.emit(p.name, False, detail or "전송 실패")

        self.all_finished.emit(succeeded, total)

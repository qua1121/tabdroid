"""TabDroid application entry point."""

from __future__ import annotations

import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from tabdroid.config import AppConfig, find_project_root
from tabdroid.core.adb_client import AdbClient
from tabdroid.core.device_manager import DeviceManager
from tabdroid.core.display_guard import DisplayStateGuard
from tabdroid.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("TabDroid")
    app.setDesktopFileName("tabdroid")

    icon_path = find_project_root() / "assets" / "tabdroid.svg"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))

    config = AppConfig.load()
    adb = AdbClient()
    display_guard = DisplayStateGuard(adb)

    # Restore brightness/screen if a previous run exited abnormally while devices are still connected
    try:
        display_guard.recover_orphaned_snapshots()
    except Exception:
        pass

    device_manager = DeviceManager(adb)
    window = MainWindow(config=config, device_manager=device_manager, display_guard=display_guard)

    # Ensure SIGINT / SIGTERM cleanly closes sessions & restores device display states
    def _handle_sig(*_args) -> None:
        window.close()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    # Periodic no-op timer allows Python signal handlers to fire inside Qt event loop
    sig_timer = QTimer()
    sig_timer.start(250)
    sig_timer.timeout.connect(lambda: None)

    device_manager.start()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

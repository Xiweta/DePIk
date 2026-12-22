"""Entry point for the DePik Windows desktop application."""

from __future__ import annotations

import sys

from app.controller import DePikController
from app.ui import DePikApp


def _setup_windows_shell() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        # Ensures Windows taskbar shows DePik's own icon instead of python.exe icon.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
            "DePik.Desktop.App"
        )
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    _setup_windows_shell()
    controller = DePikController()
    app = DePikApp(controller)
    app.mainloop()


if __name__ == "__main__":
    main()

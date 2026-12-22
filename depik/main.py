"""Entry point for the DePik Windows desktop application."""

from __future__ import annotations

import sys

from app.controller import DePikController
from app.ui import DePikApp


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    _enable_windows_dpi_awareness()
    controller = DePikController()
    app = DePikApp(controller)
    app.mainloop()


if __name__ == "__main__":
    main()

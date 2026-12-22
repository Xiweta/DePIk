"""System tray integration using pystray and Pillow."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Callable, Optional


def create_depik_icon_image(active: bool = False, size: int = 64):
    """Draw a clean geometric DePik shield/split-packet icon in memory."""
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bg_color = (26, 30, 38, 255)
    accent = (34, 197, 94, 255) if active else (59, 130, 246, 255)
    border = (48, 56, 70, 255)

    pad = 4
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=16,
        fill=bg_color,
        outline=border,
        width=2,
    )
    # Split geometric wave/bar symbolizing fragmented TLS ClientHello packets.
    draw.rounded_rectangle([14, 18, 30, 27], radius=4, fill=accent)
    draw.rounded_rectangle([35, 18, 50, 27], radius=4, fill=(243, 244, 246, 255))
    draw.rounded_rectangle([14, 33, 24, 42], radius=4, fill=(243, 244, 246, 255))
    draw.rounded_rectangle([29, 33, 50, 42], radius=4, fill=accent)
    return img


def save_icon_ico(output_path: Path) -> None:
    """Save a multi-size Windows .ico file for PyInstaller packaging."""
    img = create_depik_icon_image(active=True, size=256)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(
        output_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


class TrayManager:
    """Runs a pystray system tray icon on a dedicated daemon thread."""

    def __init__(
        self,
        on_show: Callable[[], None],
        on_toggle: Callable[[], None],
        on_exit: Callable[[], None],
        is_running: Callable[[], bool],
    ) -> None:
        self._on_show = on_show
        self._on_toggle = on_toggle
        self._on_exit = on_exit
        self._is_running = is_running
        self._icon = None
        self._thread: Optional[threading.Thread] = None

    @property
    def is_available(self) -> bool:
        try:
            import pystray  # noqa: F401  # type: ignore[import-not-found]
            from PIL import Image  # noqa: F401  # type: ignore[import-not-found]

            return True
        except Exception:  # noqa: BLE001
            return False

    def start(self) -> bool:
        if self._icon is not None:
            return True
        if not self.is_available:
            return False

        import pystray  # type: ignore[import-not-found]

        def toggle_label(_item) -> str:
            return "Durdur" if self._is_running() else "DePİkle"

        menu = pystray.Menu(
            pystray.MenuItem("Göster", lambda _i, _m: self._on_show(), default=True),
            pystray.MenuItem(toggle_label, lambda _i, _m: self._on_toggle()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Çıkış", lambda _i, _m: self._on_exit()),
        )
        image = create_depik_icon_image(active=self._is_running())
        self._icon = pystray.Icon("DePik", image, "DePİk", menu)
        self._thread = threading.Thread(target=self._icon.run, daemon=True)
        self._thread.start()
        return True

    def update_state(self, active: bool) -> None:
        if self._icon is None:
            return
        try:
            self._icon.icon = create_depik_icon_image(active=active)
            self._icon.title = "DePİk — Çalışıyor" if active else "DePİk — Durduruldu"
            self._icon.update_menu()
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        if self._icon is None:
            return
        try:
            self._icon.stop()
        except Exception:  # noqa: BLE001
            pass
        self._icon = None

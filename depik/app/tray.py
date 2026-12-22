"""System tray and icon/logo helper using pystray and Pillow."""

from __future__ import annotations

from pathlib import Path
import sys
import threading
from typing import Callable, Optional


def get_resource_path(relative_path: str) -> Path:
    """Resolve asset paths in both source mode and frozen PyInstaller DePik.exe."""
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base_dir / relative_path


def get_logo_path() -> Optional[Path]:
    """Return path to the bundled DePik logo image if present."""
    for candidate in ("assets/depik_logo.png", "assets/depik_logo.jpg"):
        path = get_resource_path(candidate)
        if path.exists():
            return path
    return None


def _apply_rounded_mask(img, radius: int):
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    mask = Image.new("L", img.size, 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([0, 0, img.size[0] - 1, img.size[1] - 1], radius=radius, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def _draw_fallback_kick_icon(active: bool, size: int):
    """Draw a minimal kicking-packets fallback icon if the bundled image is absent."""
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bg = (17, 19, 24, 255)
    accent = (34, 197, 94, 255) if active else (59, 130, 246, 255)
    white = (243, 244, 246, 255)

    scale = size / 64.0

    def s(val: float) -> int:
        return int(round(val * scale))

    draw.rounded_rectangle(
        [s(2), s(2), s(62), s(62)],
        radius=s(14),
        fill=bg,
        outline=(42, 48, 60, 255),
        width=max(1, s(2)),
    )
    # Minimal monitor frame on the right
    draw.line([(s(42), s(16)), (s(54), s(12)), (s(54), s(48)), (s(42), s(44))], fill=white, width=max(2, s(4)))
    # Minimal kicking leg / boot
    draw.line([(s(14), s(34)), (s(28), s(31)), (s(35), s(36))], fill=white, width=max(2, s(5)))
    draw.ellipse([s(14), s(14), s(24), s(24)], fill=white)
    # Fragmented network packets flying into monitor
    draw.rectangle([s(36), s(22), s(42), s(28)], fill=accent)
    draw.rectangle([s(44), s(27), s(50), s(33)], fill=(59, 130, 246, 255))
    draw.rectangle([s(38), s(35), s(43), s(40)], fill=accent)
    return img


def create_depik_icon_image(
    active: bool = False,
    size: int = 64,
    show_status_dot: bool = False,
):
    """Build a crisp rounded DePik icon image from the bundled logo or fallback."""
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    logo_path = get_logo_path()
    if logo_path is not None:
        raw = Image.open(logo_path).convert("RGBA")
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
        resized = raw.resize((size, size), resample)
        radius = max(4, int(size * 0.22))
        img = _apply_rounded_mask(resized, radius=radius)
        if show_status_dot:
            draw = ImageDraw.Draw(img)
            dot_r = max(4, int(size * 0.14))
            dot_color = (34, 197, 94, 255) if active else (107, 114, 128, 255)
            pad = max(1, int(size * 0.04))
            bbox = [
                size - (dot_r * 2) - pad,
                size - (dot_r * 2) - pad,
                size - pad,
                size - pad,
            ]
            draw.ellipse(bbox, fill=dot_color, outline=(17, 19, 24, 255), width=max(1, int(size * 0.04)))
        return img

    return _draw_fallback_kick_icon(active=active, size=size)


def save_icon_ico(output_path: Path) -> None:
    """Save a multi-size Windows .ico file for PyInstaller, window, and taskbar."""
    img = create_depik_icon_image(active=True, size=256, show_status_dot=False)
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
        image = create_depik_icon_image(
            active=self._is_running(), size=64, show_status_dot=True
        )
        self._icon = pystray.Icon("DePik", image, "DePİk", menu)
        self._thread = threading.Thread(target=self._icon.run, daemon=True)
        self._thread.start()
        return True

    def update_state(self, active: bool) -> None:
        if self._icon is None:
            return
        try:
            self._icon.icon = create_depik_icon_image(
                active=active, size=64, show_status_dot=True
            )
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

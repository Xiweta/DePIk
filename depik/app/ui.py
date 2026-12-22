"""Polished dark-theme Turkish CustomTkinter desktop UI for DePik.

Layout:
- Centered DePik logo and title at the top.
- Three tabs: 'Kontrol' (large animated circular DePİkle/Durdur button),
  'Ayarlar' (fragmentation/DoH/port settings + connection test + save),
  and 'Günlükler' (filterable, copyable, color-coded in-memory logs).
"""

from __future__ import annotations

import queue
import tkinter as tk
from typing import Dict, List

import customtkinter as ctk  # type: ignore[import-not-found]

from engine.config import BypassMethod

from .controller import DePikController
from .settings import AppSettings
from .tray import TrayManager, create_depik_icon_image, get_resource_path


# Dark palette matching the bundled DePik logo
BG_MAIN = "#0F1217"
BG_CARD = "#171B23"
BG_CARD_ALT = "#1D222C"
BG_INPUT = "#0E1116"
BORDER_SUBTLE = "#28303E"
TEXT_PRIMARY = "#F3F4F6"
TEXT_SECONDARY = "#C9D1DC"
TEXT_MUTED = "#8B95A5"

ACCENT_BLUE = "#3B82F6"
ACCENT_BLUE_HOVER = "#2563EB"
ACCENT_GREEN = "#22C55E"
ACCENT_GREEN_DIM = "#163826"
ACCENT_GREEN_TAIL = "#15803D"
ACCENT_RED = "#EF4444"
ACCENT_RED_DIM = "#3A1C20"
ACCENT_RED_TAIL = "#B91C1C"
ACCENT_ORANGE = "#F97316"
ACCENT_ORANGE_DIM = "#3B2414"
ACCENT_ORANGE_TAIL = "#C2410C"
ACCENT_AMBER = "#F59E0B"

METHOD_LABEL_TO_VALUE: Dict[str, str] = {
    "İkisi birden": BypassMethod.BOTH.value,
    "TCP parçalama": BypassMethod.TCP.value,
    "TLS kayıt": BypassMethod.TLS.value,
}
METHOD_VALUE_TO_LABEL: Dict[str, str] = {
    v: k for k, v in METHOD_LABEL_TO_VALUE.items()
}

DOH_PRESETS = [
    "https://cloudflare-dns.com/dns-query",
    "https://dns.quad9.net/dns-query",
    "https://dns.google/dns-query",
]

MAX_UI_LOG_LINES = 500


class CircularPowerButton(tk.Canvas):
    """Large circular action button with a smooth rotating status light ring."""

    def __init__(
        self,
        parent,
        command,
        size: int = 236,
        bg: str = BG_CARD,
    ) -> None:
        super().__init__(
            parent,
            width=size,
            height=size,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._size = size
        self._command = command
        self._state = "stopped"  # stopped | starting | running | stopping | error
        self._angle = 90.0
        self._hovered = False
        self._pressed = False
        self._enabled = True

        cx = size / 2.0
        cy = size / 2.0
        outer_pad = 14
        inner_pad = 34

        self._ring_bbox = (outer_pad, outer_pad, size - outer_pad, size - outer_pad)
        self._disc_bbox = (inner_pad, inner_pad, size - inner_pad, size - inner_pad)

        # Static track behind the rotating light
        self._track = self.create_oval(
            *self._ring_bbox,
            outline=ACCENT_RED_DIM,
            width=6,
        )
        # Trailing soft arc
        self._arc_tail = self.create_arc(
            *self._ring_bbox,
            start=self._angle,
            extent=95,
            style="arc",
            outline=ACCENT_RED_TAIL,
            width=6,
        )
        # Bright leading arc
        self._arc_head = self.create_arc(
            *self._ring_bbox,
            start=self._angle,
            extent=38,
            style="arc",
            outline=ACCENT_RED,
            width=6,
        )
        # Center circular button disc
        self._disc = self.create_oval(
            *self._disc_bbox,
            fill="#1D2330",
            outline="#2E3748",
            width=2,
        )
        # Subtle inner ring inside the disc
        self._inner_ring = self.create_oval(
            inner_pad + 10,
            inner_pad + 10,
            size - inner_pad - 10,
            size - inner_pad - 10,
            outline="#272F3F",
            width=1,
        )
        self._label = self.create_text(
            cx,
            cy,
            text="DePİkle",
            fill=TEXT_PRIMARY,
            font=("Segoe UI", 21, "bold"),
        )

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

        self._apply_palette()
        self._animate()

    def set_state(self, state: str) -> None:
        self._state = state
        self._enabled = state not in ("starting", "stopping")
        self.configure(cursor="hand2" if self._enabled else "wait")
        self._apply_palette()

    def _get_palette(self) -> tuple[str, str, str, str, str]:
        if self._state == "running":
            return (
                ACCENT_GREEN_DIM,
                ACCENT_GREEN_TAIL,
                ACCENT_GREEN,
                "Durdur",
                "#182621" if not self._hovered else "#1E312A",
            )
        if self._state == "error":
            return (
                ACCENT_ORANGE_DIM,
                ACCENT_ORANGE_TAIL,
                ACCENT_ORANGE,
                "DePİkle",
                "#281E18" if not self._hovered else "#33261E",
            )
        if self._state == "starting":
            return (
                ACCENT_ORANGE_DIM,
                ACCENT_ORANGE_TAIL,
                ACCENT_AMBER,
                "Başlatılıyor…",
                "#22201B",
            )
        if self._state == "stopping":
            return (
                ACCENT_ORANGE_DIM,
                ACCENT_ORANGE_TAIL,
                ACCENT_AMBER,
                "Durduruluyor…",
                "#22201B",
            )
        return (
            ACCENT_RED_DIM,
            ACCENT_RED_TAIL,
            ACCENT_RED,
            "DePİkle",
            "#241A20" if not self._hovered else "#2E2027",
        )

    def _apply_palette(self) -> None:
        dim, tail, head, text, disc_fill = self._get_palette()
        if self._pressed and self._enabled:
            disc_fill = "#141820"
        self.itemconfigure(self._track, outline=dim)
        self.itemconfigure(self._arc_tail, outline=tail)
        self.itemconfigure(self._arc_head, outline=head)
        self.itemconfigure(self._disc, fill=disc_fill, outline=head if self._hovered else "#2E3748")
        self.itemconfigure(
            self._label,
            text=text,
            font=("Segoe UI", 16 if len(text) > 8 else 21, "bold"),
            fill=TEXT_PRIMARY if self._enabled else TEXT_SECONDARY,
        )

    def _animate(self) -> None:
        if self._state in ("starting", "stopping"):
            step = -7.5
        elif self._state == "running":
            step = -3.8
        elif self._state == "error":
            step = -2.2
        else:
            step = -1.8

        self._angle = (self._angle + step) % 360.0
        self.itemconfigure(self._arc_tail, start=self._angle)
        self.itemconfigure(self._arc_head, start=(self._angle + 57.0) % 360.0)
        self.after(30, self._animate)

    def _on_enter(self, _event) -> None:
        self._hovered = True
        self._apply_palette()

    def _on_leave(self, _event) -> None:
        self._hovered = False
        self._pressed = False
        self._apply_palette()

    def _on_press(self, _event) -> None:
        if not self._enabled:
            return
        self._pressed = True
        self._apply_palette()

    def _on_release(self, event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._apply_palette()
        if was_pressed and self._enabled:
            cx = self._size / 2.0
            cy = self._size / 2.0
            r = (self._disc_bbox[2] - self._disc_bbox[0]) / 2.0
            if (event.x - cx) ** 2 + (event.y - cy) ** 2 <= (r + 12) ** 2:
                self._command()


class DePikApp(ctk.CTk):
    """Compact dark-theme window for the DePik desktop app."""

    def __init__(self, controller: DePikController) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.controller = controller
        self.title("DePİk")
        self.geometry("460x620")
        self.minsize(440, 590)
        self.configure(fg_color=BG_MAIN)
        self.protocol("WM_DELETE_WINDOW", self._on_close_request)

        self._logo_ctk = None
        self._window_icon_photo = None
        self._log_entries: List[str] = []

        self._apply_window_icon()

        self._tray = TrayManager(
            on_show=lambda: self.after(0, self._restore_from_tray),
            on_toggle=lambda: self.after(0, self.controller.toggle),
            on_exit=lambda: self.after(0, self._quit_completely),
            is_running=lambda: self.controller.is_running,
        )
        self._tray_active = self._tray.start()

        self._build_ui()
        self._load_settings_into_ui(self.controller.settings)

        self.controller.add_status_listener(
            lambda st: self.after(0, lambda: self._apply_status_ui(st))
        )
        self.controller.recover_on_startup()
        self._apply_status_ui(self.controller.status)
        self.after(100, self._drain_log_queue)

    def _apply_window_icon(self) -> None:
        """Apply DePik's custom logo to the window title bar, taskbar, and header."""
        try:
            ico_path = get_resource_path("assets/depik.ico")
            if ico_path.exists():
                self.iconbitmap(default=str(ico_path))
        except Exception:  # noqa: BLE001
            pass

        try:
            from PIL import ImageTk  # type: ignore[import-not-found]

            pil_icon = create_depik_icon_image(
                active=False, size=64, show_status_dot=False
            )
            self._window_icon_photo = ImageTk.PhotoImage(pil_icon)
            self.wm_iconphoto(True, self._window_icon_photo)
        except Exception:  # noqa: BLE001
            pass

        try:
            pil_header = create_depik_icon_image(
                active=False, size=112, show_status_dot=False
            )
            self._logo_ctk = ctk.CTkImage(
                light_image=pil_header, dark_image=pil_header, size=(56, 56)
            )
        except Exception:  # noqa: BLE001
            self._logo_ctk = None

    def _build_ui(self) -> None:
        root = ctk.CTkFrame(self, fg_color="transparent")
        root.pack(fill="both", expand=True, padx=16, pady=14)

        # Centered top logo and title (no subtitle, no status badge)
        header = ctk.CTkFrame(root, fg_color="transparent")
        header.pack(fill="x", pady=(2, 10))

        if self._logo_ctk is not None:
            logo_lbl = ctk.CTkLabel(header, text="", image=self._logo_ctk)
            logo_lbl.pack(anchor="center", pady=(0, 4))

        ctk.CTkLabel(
            header,
            text="DePİk",
            font=ctk.CTkFont(family="Segoe UI", size=24, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="center")

        # Three tabs: Kontrol, Ayarlar, Günlükler
        self.tabs = ctk.CTkTabview(
            root,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=14,
            segmented_button_fg_color=BG_INPUT,
            segmented_button_selected_color=ACCENT_BLUE,
            segmented_button_selected_hover_color=ACCENT_BLUE_HOVER,
            segmented_button_unselected_color=BG_INPUT,
            segmented_button_unselected_hover_color=BG_CARD_ALT,
            text_color=TEXT_PRIMARY,
        )
        self.tabs.pack(fill="both", expand=True)

        self.tab_control = self.tabs.add("Kontrol")
        self.tab_settings = self.tabs.add("Ayarlar")
        self.tab_logs = self.tabs.add("Günlükler")

        self._build_control_tab(self.tab_control)
        self._build_settings_tab(self.tab_settings)
        self._build_logs_tab(self.tab_logs)

    def _build_control_tab(self, parent) -> None:
        container = ctk.CTkFrame(parent, fg_color="transparent")
        container.pack(fill="both", expand=True)

        center = ctk.CTkFrame(container, fg_color="transparent")
        center.place(relx=0.5, rely=0.47, anchor="center")

        self.power_btn = CircularPowerButton(
            center,
            command=self._on_main_button,
            size=244,
            bg=BG_CARD,
        )
        self.power_btn.pack()

        # Shown only when an error occurs
        self.error_notice_btn = ctk.CTkButton(
            center,
            text="",
            fg_color="transparent",
            hover_color=BG_CARD_ALT,
            text_color=ACCENT_ORANGE,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            height=28,
            corner_radius=8,
            command=lambda: self.tabs.set("Günlükler"),
        )
        self.error_notice_btn.pack(pady=(14, 0))
        self.error_notice_btn.pack_forget()

    def _build_settings_tab(self, parent) -> None:
        container = ctk.CTkFrame(parent, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=10, pady=8)

        settings_box = ctk.CTkFrame(
            container,
            fg_color=BG_INPUT,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        settings_box.pack(fill="x", pady=(0, 10))

        inner = ctk.CTkFrame(settings_box, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(
            inner,
            text="Parçalama Yöntemi",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT_SECONDARY,
        ).pack(anchor="w", pady=(0, 6))

        self.method_segment = ctk.CTkSegmentedButton(
            inner,
            values=list(METHOD_LABEL_TO_VALUE.keys()),
            selected_color=ACCENT_BLUE,
            selected_hover_color=ACCENT_BLUE_HOVER,
            fg_color=BG_CARD,
            unselected_color=BG_CARD,
            font=ctk.CTkFont(family="Segoe UI", size=12),
        )
        self.method_segment.pack(fill="x", pady=(0, 12))

        # Port row
        port_row = ctk.CTkFrame(inner, fg_color="transparent")
        port_row.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            port_row,
            text="Yerel Proxy Portu (127.0.0.1)",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self.port_entry = ctk.CTkEntry(
            port_row,
            width=88,
            justify="center",
            fg_color=BG_CARD,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.port_entry.pack(side="right")

        # DoH row
        ctk.CTkLabel(
            inner,
            text="DoH Adresi (HTTPS)",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="w", pady=(0, 4))

        self.doh_combo = ctk.CTkComboBox(
            inner,
            values=DOH_PRESETS,
            fg_color=BG_CARD,
            border_color=BORDER_SUBTLE,
            button_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Consolas", size=11),
        )
        self.doh_combo.pack(fill="x", pady=(0, 12))

        # Chunk size slider
        chunk_head = ctk.CTkFrame(inner, fg_color="transparent")
        chunk_head.pack(fill="x")
        ctk.CTkLabel(
            chunk_head,
            text="Parça boyutu",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")
        self.chunk_val_lbl = ctk.CTkLabel(
            chunk_head,
            text="16 B",
            font=ctk.CTkFont(family="Consolas", size=12),
            text_color=TEXT_SECONDARY,
        )
        self.chunk_val_lbl.pack(side="right")

        self.chunk_slider = ctk.CTkSlider(
            inner,
            from_=1,
            to=256,
            number_of_steps=255,
            button_color=ACCENT_BLUE,
            progress_color=ACCENT_BLUE,
            command=lambda v: self.chunk_val_lbl.configure(text=f"{int(round(v))} B"),
        )
        self.chunk_slider.pack(fill="x", pady=(2, 10))

        # Delay slider
        delay_head = ctk.CTkFrame(inner, fg_color="transparent")
        delay_head.pack(fill="x")
        ctk.CTkLabel(
            delay_head,
            text="Parçalar arası gecikme",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")
        self.delay_val_lbl = ctk.CTkLabel(
            delay_head,
            text="15 ms",
            font=ctk.CTkFont(family="Consolas", size=12),
            text_color=TEXT_SECONDARY,
        )
        self.delay_val_lbl.pack(side="right")

        self.delay_slider = ctk.CTkSlider(
            inner,
            from_=0,
            to=200,
            number_of_steps=200,
            button_color=ACCENT_BLUE,
            progress_color=ACCENT_BLUE,
            command=lambda v: self.delay_val_lbl.configure(text=f"{int(round(v))} ms"),
        )
        self.delay_slider.pack(fill="x", pady=(2, 12))

        # Switches
        self.http_host_switch = ctk.CTkSwitch(
            inner,
            text="Düz HTTP Host başlığını böl",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
            progress_color=ACCENT_BLUE,
        )
        self.http_host_switch.pack(anchor="w", pady=(0, 8))

        self.tray_switch = ctk.CTkSwitch(
            inner,
            text="Kapatırken sistem tepsisine küçült",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
            progress_color=ACCENT_BLUE,
        )
        self.tray_switch.pack(anchor="w")

        # Action buttons kept in Settings tab
        actions = ctk.CTkFrame(container, fg_color="transparent")
        actions.pack(fill="x", pady=(0, 6))

        self.test_btn = ctk.CTkButton(
            actions,
            text="Bağlantıyı test et",
            height=38,
            corner_radius=10,
            fg_color=BG_CARD_ALT,
            hover_color="#262D3A",
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._on_test_connection,
        )
        self.test_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.save_btn = ctk.CTkButton(
            actions,
            text="Ayarları kaydet",
            height=38,
            corner_radius=10,
            fg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._on_save_settings,
        )
        self.save_btn.pack(side="right", fill="x", expand=True, padx=(6, 0))

        self.settings_feedback = ctk.CTkLabel(
            container,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_MUTED,
            wraplength=390,
            justify="center",
        )
        self.settings_feedback.pack(fill="x", pady=(2, 0))

    def _build_logs_tab(self, parent) -> None:
        container = ctk.CTkFrame(parent, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=10, pady=8)

        toolbar = ctk.CTkFrame(container, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 8))

        self.log_filter = ctk.CTkSegmentedButton(
            toolbar,
            values=["Tümü", "Uyarı/Hata", "Bilgi"],
            selected_color=ACCENT_BLUE,
            selected_hover_color=ACCENT_BLUE_HOVER,
            fg_color=BG_INPUT,
            unselected_color=BG_INPUT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=lambda _v: self._render_filtered_logs(),
        )
        self.log_filter.set("Tümü")
        self.log_filter.pack(side="left")

        btn_group = ctk.CTkFrame(toolbar, fg_color="transparent")
        btn_group.pack(side="right")

        self.copy_log_btn = ctk.CTkButton(
            btn_group,
            text="Kopyala",
            width=66,
            height=28,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color="#262D3A",
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._copy_logs,
        )
        self.copy_log_btn.pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_group,
            text="Temizle",
            width=66,
            height=28,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color="#262D3A",
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._clear_logs,
        ).pack(side="left")

        log_frame = ctk.CTkFrame(
            container,
            fg_color=BG_INPUT,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        log_frame.pack(fill="both", expand=True)

        self.log_box = ctk.CTkTextbox(
            log_frame,
            fg_color="transparent",
            text_color=TEXT_PRIMARY,
            border_width=0,
            font=ctk.CTkFont(family="Consolas", size=11),
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True, padx=8, pady=8)
        self.log_box._textbox.tag_config("INFO", foreground=TEXT_SECONDARY)
        self.log_box._textbox.tag_config("WARN", foreground=ACCENT_AMBER)
        self.log_box._textbox.tag_config("ERROR", foreground=ACCENT_RED)
        self.log_box.configure(state="disabled")

        meta_bar = ctk.CTkFrame(container, fg_color="transparent")
        meta_bar.pack(fill="x", pady=(6, 0))

        self.log_count_label = ctk.CTkLabel(
            meta_bar,
            text="0 satır • Yalnızca bellekte tutulur",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=TEXT_MUTED,
        )
        self.log_count_label.pack(side="left")

    def _show_error_notice(self, show: bool) -> None:
        if show:
            self.error_notice_btn.configure(text="Günlükleri kontrol edebilirsiniz")
            if not self.error_notice_btn.winfo_ismapped():
                self.error_notice_btn.pack(pady=(14, 0))
        else:
            self.error_notice_btn.pack_forget()

    def _set_settings_feedback(self, text: str, color: str) -> None:
        self.settings_feedback.configure(text=text, text_color=color)

    def _load_settings_into_ui(self, s: AppSettings) -> None:
        label = METHOD_VALUE_TO_LABEL.get(s.method, "İkisi birden")
        self.method_segment.set(label)
        self.port_entry.delete(0, "end")
        self.port_entry.insert(0, str(s.port))
        self.doh_combo.set(s.doh_url)
        self.chunk_slider.set(s.chunk_size)
        self.chunk_val_lbl.configure(text=f"{s.chunk_size} B")
        self.delay_slider.set(min(200, s.chunk_delay_ms))
        self.delay_val_lbl.configure(text=f"{s.chunk_delay_ms} ms")
        if s.split_http_host:
            self.http_host_switch.select()
        else:
            self.http_host_switch.deselect()
        if s.minimize_to_tray:
            self.tray_switch.select()
        else:
            self.tray_switch.deselect()

    def _collect_settings_from_ui(self) -> AppSettings:
        port_raw = self.port_entry.get().strip()
        if not port_raw.isdigit():
            raise ValueError("Port sayısal olmalıdır (ör. 8080).")
        label = self.method_segment.get()
        method_value = METHOD_LABEL_TO_VALUE.get(label, BypassMethod.BOTH.value)
        return AppSettings(
            host="127.0.0.1",
            port=int(port_raw),
            method=method_value,
            doh_url=self.doh_combo.get().strip(),
            chunk_size=int(round(self.chunk_slider.get())),
            chunk_delay_ms=int(round(self.delay_slider.get())),
            split_http_host=bool(self.http_host_switch.get()),
            minimize_to_tray=bool(self.tray_switch.get()),
            test_url=self.controller.settings.test_url,
        )

    def _on_save_settings(self) -> bool:
        try:
            new_settings = self._collect_settings_from_ui()
            self.controller.save_settings(new_settings)
            self._set_settings_feedback("Ayarlar kaydedildi.", ACCENT_GREEN)
            return True
        except ValueError as exc:
            self.controller.emit_log("ERROR", str(exc))
            self._set_settings_feedback(str(exc), ACCENT_RED)
            self.power_btn.set_state("error")
            self._show_error_notice(True)
            return False

    def _on_main_button(self) -> None:
        if self.controller.is_running:
            self.controller.stop()
            return
        if not self._on_save_settings():
            return
        self.controller.start()

    def _on_test_connection(self) -> None:
        self.test_btn.configure(state="disabled", text="Test ediliyor…")
        self._set_settings_feedback(
            "Bağlantı proxy üzerinden test ediliyor…", TEXT_MUTED
        )

        def done(result) -> None:
            def apply() -> None:
                self.test_btn.configure(state="normal", text="Bağlantıyı test et")
                color = ACCENT_GREEN if result.success else ACCENT_RED
                self._set_settings_feedback(result.message, color)
                if not result.success:
                    self._show_error_notice(True)

            self.after(0, apply)

        self.controller.test_connection(done)

    def _apply_status_ui(self, status: str) -> None:
        self.power_btn.set_state(status)
        if status == "running":
            self._show_error_notice(False)
            self._tray.update_state(active=True)
        elif status == "starting":
            self._show_error_notice(False)
        elif status == "error":
            self._show_error_notice(True)
            self._tray.update_state(active=False)
        elif status == "stopped":
            self._show_error_notice(False)
            self._tray.update_state(active=False)

    def _detect_level(self, line: str) -> str:
        if "[ERROR]" in line:
            return "ERROR"
        if "[WARN]" in line:
            return "WARN"
        return "INFO"

    def _matches_filter(self, line: str) -> bool:
        mode = self.log_filter.get()
        if mode == "Uyarı/Hata":
            return "[WARN]" in line or "[ERROR]" in line
        if mode == "Bilgi":
            return "[INFO]" in line
        return True

    def _render_filtered_logs(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        shown = 0
        for line in self._log_entries:
            if not self._matches_filter(line):
                continue
            tag = self._detect_level(line)
            self.log_box._textbox.insert("end", line + "\n", tag)
            shown += 1
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        self.log_count_label.configure(
            text=f"{shown}/{len(self._log_entries)} satır • Yalnızca bellekte tutulur"
        )

    def _drain_log_queue(self) -> None:
        new_lines: List[str] = []
        while True:
            try:
                new_lines.append(self.controller.log_queue.get_nowait())
            except queue.Empty:
                break

        if new_lines:
            self._log_entries.extend(new_lines)
            if len(self._log_entries) > MAX_UI_LOG_LINES:
                self._log_entries = self._log_entries[-MAX_UI_LOG_LINES:]

            has_error = any("[ERROR]" in line for line in new_lines)
            if has_error:
                self.power_btn.set_state("error")
                self._show_error_notice(True)

            self._render_filtered_logs()

        self.after(100, self._drain_log_queue)

    def _copy_logs(self) -> None:
        content = "\n".join(
            line for line in self._log_entries if self._matches_filter(line)
        )
        if not content:
            return
        self.clipboard_clear()
        self.clipboard_append(content)
        self.copy_log_btn.configure(text="Kopyalandı")
        self.after(1400, lambda: self.copy_log_btn.configure(text="Kopyala"))

    def _clear_logs(self) -> None:
        self._log_entries.clear()
        self._render_filtered_logs()

    def _on_close_request(self) -> None:
        if self._tray_active and bool(self.tray_switch.get()):
            self.withdraw()
            return
        self._quit_completely()

    def _restore_from_tray(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def _quit_completely(self) -> None:
        self.controller.shutdown_sync()
        self._tray.stop()
        self.destroy()

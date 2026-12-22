"""Dark-theme Turkish CustomTkinter desktop interface for DePik."""

from __future__ import annotations

import queue
from typing import Dict

import customtkinter as ctk  # type: ignore[import-not-found]

from engine.config import BypassMethod

from .controller import DePikController
from .settings import AppSettings
from .tray import TrayManager


# Dark control-panel palette
BG_MAIN = "#111318"
BG_CARD = "#1A1E26"
BG_INPUT = "#12161D"
BORDER_SUBTLE = "#2A303C"
TEXT_PRIMARY = "#F3F4F6"
TEXT_MUTED = "#9CA3AF"
ACCENT_BLUE = "#3B82F6"
ACCENT_BLUE_HOVER = "#2563EB"
ACCENT_GREEN = "#22C55E"
ACCENT_RED = "#EF4444"
ACCENT_RED_HOVER = "#DC2626"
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


class DePikApp(ctk.CTk):
    """Single compact dark-theme window for the DePik desktop app."""

    def __init__(self, controller: DePikController) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.controller = controller
        self.title("DePİk")
        self.geometry("460x680")
        self.minsize(440, 650)
        self.configure(fg_color=BG_MAIN)
        self.protocol("WM_DELETE_WINDOW", self._on_close_request)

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

    def _build_ui(self) -> None:
        root = ctk.CTkFrame(self, fg_color="transparent")
        root.pack(fill="both", expand=True, padx=18, pady=16)

        # Header
        header = ctk.CTkFrame(root, fg_color="transparent")
        header.pack(fill="x", pady=(0, 12))

        title_lbl = ctk.CTkLabel(
            header,
            text="DePİk",
            font=ctk.CTkFont(family="Segoe UI", size=28, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        title_lbl.pack(side="left")

        status_box = ctk.CTkFrame(
            header,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        status_box.pack(side="right", pady=4)

        self.status_dot = ctk.CTkLabel(
            status_box,
            text="●",
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.status_dot.pack(side="left", padx=(10, 4), pady=4)

        self.status_label = ctk.CTkLabel(
            status_box,
            text="Durduruldu",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.status_label.pack(side="left", padx=(0, 10), pady=4)

        # Main action button
        self.main_btn = ctk.CTkButton(
            root,
            text="DePİkle",
            height=54,
            corner_radius=12,
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            fg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            command=self._on_main_button,
        )
        self.main_btn.pack(fill="x", pady=(0, 14))

        # Settings card
        card = ctk.CTkFrame(
            root,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        card.pack(fill="x", pady=(0, 12))

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(
            inner,
            text="Parçalama Yöntemi",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT_MUTED,
        ).pack(anchor="w", pady=(0, 6))

        self.method_segment = ctk.CTkSegmentedButton(
            inner,
            values=list(METHOD_LABEL_TO_VALUE.keys()),
            selected_color=ACCENT_BLUE,
            selected_hover_color=ACCENT_BLUE_HOVER,
            fg_color=BG_INPUT,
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
            width=92,
            justify="center",
            fg_color=BG_INPUT,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.port_entry.pack(side="right")

        # DoH URL row
        ctk.CTkLabel(
            inner,
            text="DoH Adresi (HTTPS)",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="w", pady=(0, 4))

        self.doh_combo = ctk.CTkComboBox(
            inner,
            values=DOH_PRESETS,
            fg_color=BG_INPUT,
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
            text_color=TEXT_MUTED,
        )
        self.chunk_val_lbl.pack(side="right")

        self.chunk_slider = ctk.CTkSlider(
            inner,
            from_=1,
            to=256,
            number_of_steps=255,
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
            text_color=TEXT_MUTED,
        )
        self.delay_val_lbl.pack(side="right")

        self.delay_slider = ctk.CTkSlider(
            inner,
            from_=0,
            to=200,
            number_of_steps=200,
            command=lambda v: self.delay_val_lbl.configure(text=f"{int(round(v))} ms"),
        )
        self.delay_slider.pack(fill="x", pady=(2, 10))

        # Switches
        self.http_host_switch = ctk.CTkSwitch(
            inner,
            text="Düz HTTP Host başlığını böl",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
        )
        self.http_host_switch.pack(anchor="w", pady=(2, 6))

        self.tray_switch = ctk.CTkSwitch(
            inner,
            text="Kapatırken sistem tepsisine küçült",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_PRIMARY,
        )
        self.tray_switch.pack(anchor="w", pady=(0, 2))

        # Action row
        actions = ctk.CTkFrame(root, fg_color="transparent")
        actions.pack(fill="x", pady=(0, 10))

        self.test_btn = ctk.CTkButton(
            actions,
            text="Bağlantıyı test et",
            height=36,
            fg_color=BG_CARD,
            hover_color="#252B36",
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._on_test_connection,
        )
        self.test_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.save_btn = ctk.CTkButton(
            actions,
            text="Ayarları kaydet",
            height=36,
            fg_color=BG_CARD,
            hover_color="#252B36",
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._on_save_settings,
        )
        self.save_btn.pack(side="right", fill="x", expand=True, padx=(6, 0))

        # In-memory log box
        log_card = ctk.CTkFrame(
            root,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        log_card.pack(fill="both", expand=True)

        log_header = ctk.CTkFrame(log_card, fg_color="transparent")
        log_header.pack(fill="x", padx=12, pady=(8, 4))

        ctk.CTkLabel(
            log_header,
            text="Günlük (yalnızca bellekte)",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=TEXT_MUTED,
        ).pack(side="left")

        ctk.CTkButton(
            log_header,
            text="Temizle",
            width=64,
            height=22,
            fg_color="transparent",
            hover_color="#252B36",
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._clear_logs,
        ).pack(side="right")

        self.log_box = ctk.CTkTextbox(
            log_card,
            fg_color=BG_INPUT,
            text_color=TEXT_PRIMARY,
            border_width=0,
            font=ctk.CTkFont(family="Consolas", size=11),
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.log_box.configure(state="disabled")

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
            return True
        except ValueError as exc:
            self.controller.emit_log("ERROR", str(exc))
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

        def done(_result) -> None:
            self.after(
                0,
                lambda: self.test_btn.configure(
                    state="normal", text="Bağlantıyı test et"
                ),
            )

        self.controller.test_connection(done)

    def _apply_status_ui(self, status: str) -> None:
        if status == "running":
            self.status_dot.configure(text_color=ACCENT_GREEN)
            self.status_label.configure(text="Çalışıyor")
            self.main_btn.configure(
                text="Durdur",
                fg_color=ACCENT_RED,
                hover_color=ACCENT_RED_HOVER,
                state="normal",
            )
            self._tray.update_state(active=True)
        elif status == "starting":
            self.status_dot.configure(text_color=ACCENT_AMBER)
            self.status_label.configure(text="Başlatılıyor…")
            self.main_btn.configure(text="Başlatılıyor…", state="disabled")
        elif status == "stopping":
            self.status_dot.configure(text_color=ACCENT_AMBER)
            self.status_label.configure(text="Durduruluyor…")
            self.main_btn.configure(text="Durduruluyor…", state="disabled")
        elif status == "error":
            self.status_dot.configure(text_color=ACCENT_RED)
            self.status_label.configure(text="Hata")
            self.main_btn.configure(
                text="DePİkle",
                fg_color=ACCENT_BLUE,
                hover_color=ACCENT_BLUE_HOVER,
                state="normal",
            )
            self._tray.update_state(active=False)
        else:
            self.status_dot.configure(text_color=TEXT_MUTED)
            self.status_label.configure(text="Durduruldu")
            self.main_btn.configure(
                text="DePİkle",
                fg_color=ACCENT_BLUE,
                hover_color=ACCENT_BLUE_HOVER,
                state="normal",
            )
            self._tray.update_state(active=False)

    def _drain_log_queue(self) -> None:
        lines = []
        while True:
            try:
                lines.append(self.controller.log_queue.get_nowait())
            except queue.Empty:
                break
        if lines:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", "\n".join(lines) + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.after(100, self._drain_log_queue)

    def _clear_logs(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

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

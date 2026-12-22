"""DePik Windows Kurulum Sihirbazi.

Ana dizinde calistirildiginda arka planda depik/build_exe.bat betigini
calistirir, adimlari standart bir Windows kurulum ekrani gibi gosterir ve
DePik.exe dosyasini ana dizinde kullanima hazir hale getirir.
"""

from __future__ import annotations

import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import List, Optional, Tuple


ROOT_DIR = Path(__file__).resolve().parent
BUILD_BAT = ROOT_DIR / "depik" / "build_exe.bat"
TARGET_EXE = ROOT_DIR / "DePik.exe"
ICON_PATH = ROOT_DIR / "depik" / "assets" / "depik.ico"

STAGE_TITLES: List[Tuple[str, str]] = [
    ("venv", "Çalışma ortamı hazırlanıyor"),
    ("deps", "Gerekli paketler yükleniyor"),
    ("tests", "Uygulama testleri doğrulanıyor"),
    ("icon", "Uygulama logosu hazırlanıyor"),
    ("build", "DePik.exe oluşturuluyor"),
]

MARKER_RE = re.compile(r"^\[([0-4]|TAMAM)(?:/4)?\]\s*(.*)$")


def parse_build_stage(line: str) -> Optional[Tuple[int, str]]:
    """Map build_exe.bat stage marker lines to (stage_index, short_label)."""
    clean = line.strip()
    match = MARKER_RE.match(clean)
    if not match:
        return None
    token, message = match.group(1), match.group(2)
    if token == "TAMAM":
        return len(STAGE_TITLES), "Kurulum tamamlandı — DePik.exe hazır."
    idx = int(token)
    if 0 <= idx < len(STAGE_TITLES):
        return idx, STAGE_TITLES[idx][1]
    return None


def summarize_output_line(line: str) -> Optional[str]:
    """Keep short readable status lines for the optional detail view."""
    text = line.strip()
    if not text:
        return None
    if len(text) > 110:
        return text[:107] + "..."
    return text


def create_desktop_shortcut(exe_path: Path) -> bool:
    """Create a Windows Desktop shortcut pointing to DePik.exe."""
    if sys.platform != "win32" or not exe_path.exists():
        return False
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$desktop = [Environment]::GetFolderPath('Desktop'); "
        "$sc = $ws.CreateShortcut((Join-Path $desktop 'DePik.lnk')); "
        f"$sc.TargetPath = '{str(exe_path).replace(chr(39), chr(39)*2)}'; "
        f"$sc.WorkingDirectory = '{str(exe_path.parent).replace(chr(39), chr(39)*2)}'; "
        "$sc.Description = 'DePik'; "
        "$sc.Save()"
    )
    try:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            timeout=10,
            creationflags=creation_flags,
        )
        return res.returncode == 0
    except Exception:  # noqa: BLE001
        return False


class DePikSetupWizard(tk.Tk):
    """Standard Windows-style setup wizard for building and launching DePik.exe."""

    def __init__(self) -> None:
        super().__init__()
        self.title("DePİk Kurulum Sihirbazı")
        self.geometry("540x430")
        self.resizable(False, False)
        self.configure(bg="#F3F4F6")
        self._center_window(540, 430)

        if ICON_PATH.exists():
            try:
                self.iconbitmap(default=str(ICON_PATH))
            except Exception:  # noqa: BLE001
                pass

        self._events: "queue.Queue[Tuple[str, object]]" = queue.Queue()
        self._process: Optional[subprocess.Popen[str]] = None
        self._running = False
        self._finished = False
        self._cancelled = False
        self._details_visible = False
        self._shortcut_var = tk.BooleanVar(value=True)
        self._stage_labels: List[tk.Label] = []

        self._configure_styles()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_events)

    def _center_window(self, width: int, height: int) -> None:
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista" if sys.platform == "win32" else "clam")
        except Exception:  # noqa: BLE001
            pass
        style.configure(
            "Setup.Horizontal.TProgressbar",
            troughcolor="#E5E7EB",
            background="#2563EB",
            thickness=14,
        )

    def _build_ui(self) -> None:
        # Top white banner (standard Windows installer header)
        header = tk.Frame(self, bg="#FFFFFF", height=74)
        header.pack(fill="x")
        header.pack_propagate(False)

        tk.Label(
            header,
            text="DePİk Kurulum Sihirbazı",
            bg="#FFFFFF",
            fg="#111827",
            font=("Segoe UI", 15, "bold"),
            anchor="w",
        ).pack(fill="x", padx=22, pady=(14, 2))

        tk.Label(
            header,
            text="Gerekli bileşenler hazırlanır ve DePik.exe ana dizinde oluşturulur.",
            bg="#FFFFFF",
            fg="#4B5563",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", padx=22)

        tk.Frame(self, bg="#D1D5DB", height=1).pack(fill="x")

        # Main content body
        body = tk.Frame(self, bg="#F3F4F6")
        body.pack(fill="both", expand=True, padx=22, pady=14)

        self.status_label = tk.Label(
            body,
            text="Başlamak için 'Kurulumu Başlat' butonuna tıklayın.",
            bg="#F3F4F6",
            fg="#1F2937",
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        )
        self.status_label.pack(fill="x", pady=(0, 8))

        self.progress = ttk.Progressbar(
            body,
            style="Setup.Horizontal.TProgressbar",
            mode="determinate",
            maximum=len(STAGE_TITLES),
            value=0,
        )
        self.progress.pack(fill="x", pady=(0, 12))

        # Step checklist box
        steps_frame = tk.Frame(
            body,
            bg="#FFFFFF",
            highlightbackground="#D1D5DB",
            highlightthickness=1,
        )
        steps_frame.pack(fill="x", pady=(0, 10))

        for title_key, label_text in STAGE_TITLES:
            _ = title_key
            lbl = tk.Label(
                steps_frame,
                text=f"○  {label_text}",
                bg="#FFFFFF",
                fg="#6B7280",
                font=("Segoe UI", 9),
                anchor="w",
            )
            lbl.pack(fill="x", padx=12, pady=4)
            self._stage_labels.append(lbl)

        options_row = tk.Frame(body, bg="#F3F4F6")
        options_row.pack(fill="x", pady=(0, 6))

        self.shortcut_cb = tk.Checkbutton(
            options_row,
            text="Masaüstüne DePİk kısayolu oluştur",
            variable=self._shortcut_var,
            bg="#F3F4F6",
            fg="#374151",
            activebackground="#F3F4F6",
            font=("Segoe UI", 9),
        )
        self.shortcut_cb.pack(side="left")

        self.details_btn = tk.Button(
            options_row,
            text="Detayları göster",
            relief="flat",
            bg="#F3F4F6",
            fg="#2563EB",
            activebackground="#F3F4F6",
            cursor="hand2",
            font=("Segoe UI", 9, "underline"),
            command=self._toggle_details,
        )
        self.details_btn.pack(side="right")

        # Collapsible concise CMD output box
        self.detail_frame = tk.Frame(body, bg="#111827")
        self.detail_text = tk.Text(
            self.detail_frame,
            height=5,
            bg="#111827",
            fg="#E5E7EB",
            font=("Consolas", 8),
            relief="flat",
            state="disabled",
            wrap="word",
        )
        self.detail_text.pack(fill="both", expand=True, padx=6, pady=6)

        # Bottom footer bar (standard Windows installer buttons)
        tk.Frame(self, bg="#D1D5DB", height=1).pack(fill="x", side="bottom")
        footer = tk.Frame(self, bg="#E5E7EB", height=54)
        footer.pack(fill="x", side="bottom")
        footer.pack_propagate(False)

        self.cancel_btn = tk.Button(
            footer,
            text="Kapat",
            width=12,
            font=("Segoe UI", 9),
            bg="#FFFFFF",
            fg="#111827",
            relief="groove",
            command=self._on_cancel_or_close,
        )
        self.cancel_btn.pack(side="right", padx=(6, 18), pady=12)

        self.primary_btn = tk.Button(
            footer,
            text="Kurulumu Başlat",
            width=16,
            font=("Segoe UI", 9, "bold"),
            bg="#2563EB",
            fg="#FFFFFF",
            activebackground="#1D4ED8",
            activeforeground="#FFFFFF",
            relief="flat",
            command=self._on_primary_click,
        )
        self.primary_btn.pack(side="right", padx=6, pady=12)

    def _toggle_details(self) -> None:
        if self._details_visible:
            self.detail_frame.pack_forget()
            self.geometry("540x430")
            self.details_btn.configure(text="Detayları göster")
            self._details_visible = False
        else:
            self.geometry("540x525")
            self.detail_frame.pack(fill="both", expand=True)
            self.details_btn.configure(text="Detayları gizle")
            self._details_visible = True

    def _append_detail(self, line: str) -> None:
        short = summarize_output_line(line)
        if not short:
            return
        self.detail_text.configure(state="normal")
        self.detail_text.insert("end", short + "\n")
        self.detail_text.see("end")
        self.detail_text.configure(state="disabled")

    def _update_stage_visuals(self, active_idx: int) -> None:
        for i, lbl in enumerate(self._stage_labels):
            title = STAGE_TITLES[i][1]
            if i < active_idx:
                lbl.configure(text=f"✓  {title}", fg="#15803D", font=("Segoe UI", 9))
            elif i == active_idx:
                lbl.configure(text=f"●  {title}...", fg="#1D4ED8", font=("Segoe UI", 9, "bold"))
            else:
                lbl.configure(text=f"○  {title}", fg="#6B7280", font=("Segoe UI", 9))
        self.progress.configure(value=min(active_idx, len(STAGE_TITLES)))

    def _on_primary_click(self) -> None:
        if self._finished:
            self._launch_depik()
            return
        if self._running:
            return
        self._start_build()

    def _start_build(self) -> None:
        if sys.platform != "win32":
            messagebox.showinfo(
                "Bilgi",
                "Bu kurulum sihirbazı Windows üzerinde çalıştırılmalıdır.",
            )
            return

        if not BUILD_BAT.exists():
            messagebox.showerror(
                "Eksik Dosya",
                f"Derleme betiği bulunamadı:\n{BUILD_BAT}",
            )
            return

        self._running = True
        self._finished = False
        self._cancelled = False
        self.primary_btn.configure(state="disabled", text="Kuruluyor...")
        self.cancel_btn.configure(text="İptal")
        self.shortcut_cb.configure(state="disabled")
        self._update_stage_visuals(0)
        self.status_label.configure(text="Kurulum başlatılıyor...")

        threading.Thread(target=self._run_build_worker, daemon=True).start()

    def _run_build_worker(self) -> None:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                ["cmd.exe", "/c", str(BUILD_BAT), "--no-pause"],
                cwd=str(BUILD_BAT.parent),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
            )
            self._process = proc
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                self._events.put(("line", raw_line))
                stage = parse_build_stage(raw_line)
                if stage is not None:
                    self._events.put(("stage", stage))
            rc = proc.wait()
            self._events.put(("done", rc))
        except Exception as exc:  # noqa: BLE001
            self._events.put(("error", str(exc)))
        finally:
            self._process = None

    def _poll_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break

            if kind == "line":
                self._append_detail(str(payload))
            elif kind == "stage":
                idx, label = payload  # type: ignore[misc]
                self._update_stage_visuals(int(idx))
                self.status_label.configure(text=str(label))
            elif kind == "done":
                self._handle_finish(int(payload))  # type: ignore[arg-type]
            elif kind == "error":
                self._handle_error(str(payload))

        self.after(100, self._poll_events)

    def _handle_finish(self, return_code: int) -> None:
        self._running = False
        self.shortcut_cb.configure(state="normal")

        if self._cancelled:
            self.status_label.configure(text="Kurulum iptal edildi.")
            self.primary_btn.configure(state="normal", text="Kurulumu Başlat")
            self.cancel_btn.configure(text="Kapat")
            return

        if return_code == 0 and TARGET_EXE.exists():
            self._finished = True
            self._update_stage_visuals(len(STAGE_TITLES))
            self.status_label.configure(text="Kurulum tamamlandı. DePik.exe kullanıma hazır.")
            if self._shortcut_var.get():
                create_desktop_shortcut(TARGET_EXE)
            self.primary_btn.configure(
                state="normal",
                text="DePİk'i Başlat",
                bg="#16A34A",
                activebackground="#15803D",
            )
            self.cancel_btn.configure(text="Bitir")
            return

        self._handle_error(f"Kurulum tamamlanamadı (kod: {return_code}).")

    def _handle_error(self, message: str) -> None:
        self._running = False
        self.shortcut_cb.configure(state="normal")
        self.status_label.configure(text=message)
        self.primary_btn.configure(state="normal", text="Tekrar Dene")
        self.cancel_btn.configure(text="Kapat")
        if not self._details_visible:
            self._toggle_details()

    def _launch_depik(self) -> None:
        if not TARGET_EXE.exists():
            messagebox.showerror("Hata", "DePik.exe bulunamadı.")
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(TARGET_EXE))  # type: ignore[attr-defined]
            else:
                subprocess.Popen([str(TARGET_EXE)], cwd=str(ROOT_DIR))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Hata", f"DePik.exe başlatılamadı:\n{exc}")
            return
        self.destroy()

    def _on_cancel_or_close(self) -> None:
        if self._running and self._process is not None:
            if not messagebox.askyesno(
                "Kurulumu İptal Et",
                "Kurulum devam ediyor. İptal etmek istediğinize emin misiniz?",
            ):
                return
            self._cancelled = True
            try:
                self._process.terminate()
            except Exception:  # noqa: BLE001
                pass
            return
        self.destroy()

    def _on_close(self) -> None:
        self._on_cancel_or_close()


def main() -> None:
    app = DePikSetupWizard()
    app.mainloop()


if __name__ == "__main__":
    main()

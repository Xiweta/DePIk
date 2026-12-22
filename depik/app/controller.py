"""Headless controller coordinating UI, asyncio proxy engine, and Windows proxy."""

from __future__ import annotations

import asyncio
import atexit
from datetime import datetime
import queue
import threading
from typing import Callable, Optional

from engine.config import BypassMethod
from engine.proxy import DePikProxyServer

from .connection_test import ConnectionTestResult, test_proxy_connection
from .settings import AppSettings, SettingsStore
from .windows_proxy import WindowsProxyManager


StatusListener = Callable[[str], None]


class DePikController:
    """Thread-safe controller managing the proxy engine lifecycle."""

    def __init__(
        self,
        settings_store: Optional[SettingsStore] = None,
        proxy_manager: Optional[WindowsProxyManager] = None,
    ) -> None:
        self.settings_store = settings_store or SettingsStore()
        self.proxy_manager = proxy_manager or WindowsProxyManager()
        self.settings: AppSettings = self.settings_store.load()
        self.log_queue: "queue.Queue[str]" = queue.Queue(maxsize=500)

        self._status = "stopped"
        self._status_lock = threading.Lock()
        self._status_listeners: list[StatusListener] = []

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._server: Optional[DePikProxyServer] = None

        atexit.register(self._atexit_cleanup)

    @property
    def status(self) -> str:
        with self._status_lock:
            return self._status

    @property
    def is_running(self) -> bool:
        return self.status == "running"

    def add_status_listener(self, listener: StatusListener) -> None:
        self._status_listeners.append(listener)

    def _set_status(self, new_status: str) -> None:
        with self._status_lock:
            self._status = new_status
        for listener in list(self._status_listeners):
            try:
                listener(new_status)
            except Exception:  # noqa: BLE001
                pass

    def emit_log(self, level: str, message: str) -> None:
        """Push a timestamped log line into the in-memory UI queue only."""
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] [{level}] {message}"
        try:
            self.log_queue.put_nowait(line)
        except queue.Full:
            try:
                self.log_queue.get_nowait()
                self.log_queue.put_nowait(line)
            except queue.Empty:
                pass

    def recover_on_startup(self) -> None:
        """Check for crash-recovery backup and restore system proxy if needed."""
        recovered, message = self.proxy_manager.recover_if_needed()
        if message:
            level = "WARN" if recovered else "INFO"
            self.emit_log(level, message)

    def save_settings(self, new_settings: AppSettings) -> None:
        """Validate and persist settings, updating live engine options if running."""
        new_settings.to_engine_config()
        self.settings_store.save(new_settings)
        old = self.settings
        self.settings = new_settings

        if self._server is not None and self._loop is not None and self.is_running:
            self._loop.call_soon_threadsafe(
                self._server.update_runtime_settings,
                BypassMethod.from_value(new_settings.method),
                int(new_settings.chunk_size),
                int(new_settings.chunk_delay_ms),
                bool(new_settings.split_http_host),
            )
            if old.port != new_settings.port or old.doh_url != new_settings.doh_url:
                self.emit_log(
                    "INFO",
                    "Port veya DoH değişikliği için motoru durdurup yeniden başlatın.",
                )
            else:
                self.emit_log("INFO", "Ayarlar kaydedildi ve yeni bağlantılara uygulandı.")
        else:
            self.emit_log("INFO", "Ayarlar kaydedildi.")

    def start(self, on_done: Optional[Callable[[bool, str], None]] = None) -> None:
        """Start the asyncio engine thread and apply Windows system proxy."""
        if self.status in ("running", "starting", "stopping"):
            return

        try:
            engine_cfg = self.settings.to_engine_config()
        except ValueError as exc:
            self._set_status("error")
            self.emit_log("ERROR", str(exc))
            if on_done:
                on_done(False, str(exc))
            return

        self._set_status("starting")
        self.emit_log("INFO", "DePİk motoru başlatılıyor...")

        def worker() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            server = DePikProxyServer(engine_cfg, log_callback=self.emit_log)
            self._loop = loop
            self._server = server

            try:
                loop.run_until_complete(server.start())
            except OSError as exc:
                msg = f"Port {engine_cfg.port} açılamadı: {exc}"
                self.emit_log("ERROR", msg)
                self._set_status("error")
                loop.close()
                self._loop = None
                self._server = None
                if on_done:
                    on_done(False, msg)
                return
            except Exception as exc:  # noqa: BLE001
                msg = f"Motor başlatılamadı: {exc}"
                self.emit_log("ERROR", msg)
                self._set_status("error")
                loop.close()
                self._loop = None
                self._server = None
                if on_done:
                    on_done(False, msg)
                return

            applied, proxy_msg = self.proxy_manager.enable_proxy(
                engine_cfg.host, server.bound_port
            )
            self.emit_log("INFO" if applied else "WARN", proxy_msg)
            self._set_status("running")
            if on_done:
                on_done(True, "Çalışıyor")

            try:
                loop.run_forever()
            finally:
                try:
                    loop.run_until_complete(server.stop())
                except Exception:  # noqa: BLE001
                    pass
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
                loop.close()
                self._loop = None
                self._server = None

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()

    def stop(self, on_done: Optional[Callable[[], None]] = None) -> None:
        """Stop the asyncio proxy engine and restore the previous Windows proxy."""
        if self.status in ("stopped", "stopping"):
            if on_done:
                on_done()
            return

        self._set_status("stopping")
        self.emit_log("INFO", "DePİk motoru durduruluyor...")

        def stopper() -> None:
            loop = self._loop
            thread = self._thread
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(loop.stop)
            if thread is not None and thread.is_alive():
                thread.join(timeout=4.0)

            restored, msg = self.proxy_manager.restore_proxy()
            if restored or self.proxy_manager.is_supported:
                self.emit_log("INFO", msg)

            self._set_status("stopped")
            if on_done:
                on_done()

        threading.Thread(target=stopper, daemon=True).start()

    def toggle(self) -> None:
        if self.is_running:
            self.stop()
        elif self.status in ("stopped", "error"):
            self.start()

    def test_connection(
        self,
        callback: Callable[[ConnectionTestResult], None],
    ) -> None:
        """Run a connectivity test strictly through the local proxy on a worker thread."""
        host = self.settings.host
        port = int(self.settings.port)
        url = self.settings.test_url

        def runner() -> None:
            self.emit_log("INFO", f"Bağlantı testi proxy ({host}:{port}) üzerinden yapılıyor...")
            result = test_proxy_connection(host, port, url)
            self.emit_log("INFO" if result.success else "WARN", result.message)
            callback(result)

        threading.Thread(target=runner, daemon=True).start()

    def shutdown_sync(self) -> None:
        """Blocking shutdown used when exiting cleanly from window or system tray."""
        loop = self._loop
        thread = self._thread
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive():
            thread.join(timeout=4.0)
        if self.proxy_manager.is_applied:
            self.proxy_manager.restore_proxy()
        self._set_status("stopped")

    def _atexit_cleanup(self) -> None:
        if self.proxy_manager.is_applied:
            try:
                self.proxy_manager.restore_proxy()
            except Exception:  # noqa: BLE001
                pass

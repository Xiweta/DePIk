"""Unit tests for DePik settings, crash-safe Windows proxy recovery, and proxy test."""

from __future__ import annotations

import asyncio
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from typing import Any, Dict, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.connection_test import test_proxy_connection  # noqa: E402
from app.settings import AppSettings, ProxyBackupStore, SettingsStore  # noqa: E402
from app.windows_proxy import WindowsProxyManager  # noqa: E402
from engine.config import BypassMethod, EngineConfig  # noqa: E402
from engine.proxy import DePikProxyServer  # noqa: E402


class FakeRegistryBackend:
    """In-memory mock of HKCU Internet Settings for cross-platform tests."""

    def __init__(self, initial: Dict[str, Any] | None = None) -> None:
        self.values: Dict[str, Any] = dict(initial or {})
        self.notify_count = 0

    def read_value(self, name: str) -> Tuple[bool, Any]:
        if name in self.values:
            return True, self.values[name]
        return False, None

    def write_dword(self, name: str, value: int) -> None:
        self.values[name] = int(value)

    def write_string(self, name: str, value: str) -> None:
        self.values[name] = str(value)

    def delete_value(self, name: str) -> None:
        self.values.pop(name, None)

    def notify_system(self) -> None:
        self.notify_count += 1


class TestSettingsAndBackup(unittest.TestCase):
    def test_settings_roundtrip_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(Path(tmp) / "settings.json")
            original = AppSettings(
                port=9090,
                method=BypassMethod.TLS.value,
                doh_url="https://dns.quad9.net/dns-query",
                chunk_size=24,
                chunk_delay_ms=10,
                split_http_host=False,
                minimize_to_tray=True,
            )
            store.save(original)
            loaded = store.load()
            self.assertEqual(loaded.to_dict(), original.to_dict())

    def test_corrupt_settings_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text("{bozuk json", encoding="utf-8")
            loaded = SettingsStore(path).load()
            self.assertEqual(loaded.port, 8080)
            self.assertEqual(loaded.method, BypassMethod.BOTH.value)

    def test_windows_proxy_enable_and_restore_preserves_original_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backup = ProxyBackupStore(Path(tmp) / "proxy_backup.json")
            registry = FakeRegistryBackend(
                {
                    "ProxyEnable": 0,
                    "ProxyServer": "old-proxy:3128",
                    "AutoConfigURL": "http://corp.local/proxy.pac",
                }
            )
            manager = WindowsProxyManager(backup_store=backup, backend=registry)

            ok, _msg = manager.enable_proxy("127.0.0.1", 8080)
            self.assertTrue(ok)
            self.assertEqual(registry.values["ProxyEnable"], 1)
            self.assertEqual(registry.values["ProxyServer"], "127.0.0.1:8080")
            self.assertNotIn("AutoConfigURL", registry.values)
            self.assertTrue(backup.path.exists())

            ok2, _msg2 = manager.restore_proxy()
            self.assertTrue(ok2)
            self.assertEqual(registry.values["ProxyEnable"], 0)
            self.assertEqual(registry.values["ProxyServer"], "old-proxy:3128")
            self.assertEqual(
                registry.values["AutoConfigURL"], "http://corp.local/proxy.pac"
            )
            self.assertNotIn("ProxyOverride", registry.values)
            self.assertFalse(backup.path.exists())

    def test_crash_recovery_restores_proxy_on_next_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backup_path = Path(tmp) / "proxy_backup.json"
            registry = FakeRegistryBackend({"ProxyEnable": 0})

            # Session 1 enables proxy and simulates crash (no restore called).
            session1 = WindowsProxyManager(
                backup_store=ProxyBackupStore(backup_path),
                backend=registry,
            )
            session1.enable_proxy("127.0.0.1", 8080)
            self.assertEqual(registry.values["ProxyEnable"], 1)

            # Session 2 starts after crash and recovers automatically.
            session2 = WindowsProxyManager(
                backup_store=ProxyBackupStore(backup_path),
                backend=registry,
            )
            recovered, msg = session2.recover_if_needed()
            self.assertTrue(recovered)
            self.assertTrue(len(msg) > 0)
            self.assertEqual(registry.values["ProxyEnable"], 0)
            self.assertNotIn("ProxyServer", registry.values)
            self.assertFalse(backup_path.exists())

    def test_bundled_logo_asset_exists(self) -> None:
        from app.tray import get_logo_path

        logo_path = get_logo_path()
        self.assertIsNotNone(logo_path)
        assert logo_path is not None
        self.assertTrue(logo_path.exists())


class TestConnectionTestUtility(unittest.TestCase):
    def test_connection_test_reports_closed_proxy(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            unused_port = s.getsockname()[1]

        res = test_proxy_connection(
            "127.0.0.1", unused_port, "https://example.com/", timeout=1.0
        )
        self.assertFalse(res.success)

    def test_connection_test_routes_http_through_local_proxy(self) -> None:
        loop = asyncio.new_event_loop()
        ready = threading.Event()
        stop_event = threading.Event()
        ports: Dict[str, int] = {}

        def run_servers() -> None:
            asyncio.set_event_loop(loop)

            async def origin_handler(reader, writer) -> None:
                while b"\r\n\r\n" not in await reader.read(4096):
                    break
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"
                )
                await writer.drain()
                writer.close()
                await writer.wait_closed()

            async def runner() -> None:
                origin = await asyncio.start_server(origin_handler, "127.0.0.1", 0)
                origin_port = origin.sockets[0].getsockname()[1]
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(("127.0.0.1", 0))
                    proxy_port = s.getsockname()[1]
                proxy = DePikProxyServer(
                    EngineConfig(host="127.0.0.1", port=proxy_port, chunk_delay_ms=0)
                )
                await proxy.start()
                ports["origin"] = origin_port
                ports["proxy"] = proxy_port
                ready.set()
                while not stop_event.is_set():
                    await asyncio.sleep(0.05)
                await proxy.stop()
                origin.close()
                await origin.wait_closed()

            loop.run_until_complete(runner())
            loop.close()

        thread = threading.Thread(target=run_servers, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(timeout=3.0))

        try:
            res = test_proxy_connection(
                "127.0.0.1",
                ports["proxy"],
                f"http://127.0.0.1:{ports['origin']}/trace",
                timeout=3.0,
            )
            self.assertTrue(res.success, res.message)
            self.assertEqual(res.status_code, 200)
        finally:
            stop_event.set()
            thread.join(timeout=3.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

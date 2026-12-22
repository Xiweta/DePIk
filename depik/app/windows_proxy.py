"""Crash-safe Windows system proxy manager using winreg and WinINet API.

Saves previous HKCU Internet Settings values atomically *before* modifying
them. If DePik exits abnormally (crash, kill, power loss), calling
`recover_if_needed()` on the next launch restores the previous settings.
"""

from __future__ import annotations

import sys
from typing import Any, Optional, Protocol, Tuple

from .settings import ProxyBackupState, ProxyBackupStore


INTERNET_SETTINGS_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
)
INTERNET_OPTION_REFRESH = 37
INTERNET_OPTION_SETTINGS_CHANGED = 39
PROXY_OVERRIDE_LOCAL = "localhost;127.*;<local>"


class RegistryBackend(Protocol):
    """Abstract interface over Windows Registry operations for easy testing."""

    def read_value(self, name: str) -> Tuple[bool, Any]:
        """Return (exists, value) for a value under Internet Settings."""

    def write_dword(self, name: str, value: int) -> None:
        """Write a REG_DWORD value."""

    def write_string(self, name: str, value: str) -> None:
        """Write a REG_SZ value."""

    def delete_value(self, name: str) -> None:
        """Delete a value if it exists."""

    def notify_system(self) -> None:
        """Broadcast proxy settings change to WinINet/browsers."""


class WinRegBackend:
    """Real Windows registry backend using winreg and ctypes."""

    def read_value(self, name: str) -> Tuple[bool, Any]:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_KEY, 0, winreg.KEY_READ
        ) as key:
            try:
                value, _reg_type = winreg.QueryValueEx(key, name)
                return True, value
            except FileNotFoundError:
                return False, None

    def write_dword(self, name: str, value: int) -> None:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(value))

    def write_string(self, name: str, value: str) -> None:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))

    def delete_value(self, name: str) -> None:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass

    def notify_system(self) -> None:
        import ctypes

        wininet = ctypes.windll.wininet  # type: ignore[attr-defined]
        wininet.InternetSetOptionW(0, INTERNET_OPTION_SETTINGS_CHANGED, 0, 0)
        wininet.InternetSetOptionW(0, INTERNET_OPTION_REFRESH, 0, 0)


class WindowsProxyManager:
    """Manages enabling, restoring, and crash-recovering Windows proxy settings."""

    def __init__(
        self,
        backup_store: Optional[ProxyBackupStore] = None,
        backend: Optional[RegistryBackend] = None,
    ) -> None:
        self.backup_store = backup_store or ProxyBackupStore()
        self._backend: Optional[RegistryBackend] = backend
        if self._backend is None and sys.platform == "win32":
            self._backend = WinRegBackend()
        self._applied = False

    @property
    def is_supported(self) -> bool:
        return self._backend is not None

    @property
    def is_applied(self) -> bool:
        return self._applied

    def _snapshot_current(self) -> ProxyBackupState:
        assert self._backend is not None
        en_exists, en_val = self._backend.read_value("ProxyEnable")
        srv_exists, srv_val = self._backend.read_value("ProxyServer")
        ovr_exists, ovr_val = self._backend.read_value("ProxyOverride")
        pac_exists, pac_val = self._backend.read_value("AutoConfigURL")
        return ProxyBackupState(
            active=True,
            proxy_enable=int(en_val) if en_exists and en_val is not None else None,
            proxy_enable_exists=en_exists,
            proxy_server=str(srv_val) if srv_exists and srv_val is not None else None,
            proxy_server_exists=srv_exists,
            proxy_override=str(ovr_val) if ovr_exists and ovr_val is not None else None,
            proxy_override_exists=ovr_exists,
            auto_config_url=str(pac_val) if pac_exists and pac_val is not None else None,
            auto_config_url_exists=pac_exists,
        )

    def _apply_snapshot(self, state: ProxyBackupState) -> None:
        assert self._backend is not None
        if state.proxy_enable_exists and state.proxy_enable is not None:
            self._backend.write_dword("ProxyEnable", int(state.proxy_enable))
        else:
            self._backend.delete_value("ProxyEnable")

        if state.proxy_server_exists and state.proxy_server is not None:
            self._backend.write_string("ProxyServer", state.proxy_server)
        else:
            self._backend.delete_value("ProxyServer")

        if state.proxy_override_exists and state.proxy_override is not None:
            self._backend.write_string("ProxyOverride", state.proxy_override)
        else:
            self._backend.delete_value("ProxyOverride")

        if state.auto_config_url_exists and state.auto_config_url is not None:
            self._backend.write_string("AutoConfigURL", state.auto_config_url)
        else:
            self._backend.delete_value("AutoConfigURL")

        self._backend.notify_system()

    def recover_if_needed(self) -> Tuple[bool, str]:
        """Restore previous proxy settings if a previous session crashed."""
        backup = self.backup_store.load()
        if backup is None or not backup.active:
            return False, ""

        if self._backend is None:
            return False, "Sistem proxy kurtarma yedeği bulundu (Windows disi ortam)."

        self._apply_snapshot(backup)
        self.backup_store.clear()
        self._applied = False
        return (
            True,
            "Önceki oturum düzgün kapanmamış; eski sistem proxy ayarı geri yüklendi.",
        )

    def enable_proxy(self, host: str, port: int) -> Tuple[bool, str]:
        """Back up current settings and point Windows system proxy to host:port."""
        if self._backend is None:
            return (
                False,
                "Sistem proxy ayarı yalnızca Windows üzerinde değiştirilir.",
            )

        existing = self.backup_store.load()
        if existing is None or not existing.active:
            snapshot = self._snapshot_current()
            self.backup_store.save(snapshot)

        proxy_addr = f"{host}:{port}"
        self._backend.write_dword("ProxyEnable", 1)
        self._backend.write_string("ProxyServer", proxy_addr)
        self._backend.write_string("ProxyOverride", PROXY_OVERRIDE_LOCAL)
        self._backend.delete_value("AutoConfigURL")
        self._backend.notify_system()
        self._applied = True
        return True, f"Windows sistem proxy'si {proxy_addr} olarak ayarlandı."

    def restore_proxy(self) -> Tuple[bool, str]:
        """Restore the backed-up Windows system proxy settings."""
        if self._backend is None:
            self._applied = False
            return False, "Windows dışı ortam: sistem proxy değişikliği yapılmadı."

        backup = self.backup_store.load()
        if backup is None or not backup.active:
            self._applied = False
            return False, "Geri yüklenecek aktif proxy yedeği bulunamadı."

        self._apply_snapshot(backup)
        self.backup_store.clear()
        self._applied = False
        return True, "Önceki Windows sistem proxy ayarı geri yüklendi."

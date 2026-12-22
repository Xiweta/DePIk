"""JSON settings and crash-safe proxy backup persistence for DePik.

Privacy note:
- Only user configuration and temporary Windows proxy backup values are saved.
- Visited domains, DNS queries, and log lines are never written to disk.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Dict, Optional

from engine.config import (
    BypassMethod,
    DEFAULT_CHUNK_DELAY_MS,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_DOH_URL,
    DEFAULT_HOST,
    DEFAULT_PORT,
    EngineConfig,
)


DEFAULT_TEST_URL = "https://www.cloudflare.com/cdn-cgi/trace"


def get_config_dir() -> Path:
    """Return per-user configuration directory without requiring admin rights."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "DePik"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "depik"
    return Path.home() / ".config" / "depik"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    """Atomically write JSON so a sudden crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.stem + "_", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


@dataclass
class AppSettings:
    """User-configurable settings stored in settings.json."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    method: str = BypassMethod.BOTH.value
    doh_url: str = DEFAULT_DOH_URL
    chunk_size: int = DEFAULT_CHUNK_SIZE
    chunk_delay_ms: int = DEFAULT_CHUNK_DELAY_MS
    split_http_host: bool = True
    minimize_to_tray: bool = True
    test_url: str = DEFAULT_TEST_URL

    def to_engine_config(self) -> EngineConfig:
        cfg = EngineConfig(
            host=self.host,
            port=int(self.port),
            method=BypassMethod.from_value(self.method),
            doh_url=self.doh_url.strip(),
            chunk_size=int(self.chunk_size),
            chunk_delay_ms=int(self.chunk_delay_ms),
            split_http_host=bool(self.split_http_host),
        )
        cfg.validate()
        return cfg

    def to_dict(self) -> Dict[str, Any]:
        return {
            "host": self.host,
            "port": int(self.port),
            "method": self.method,
            "doh_url": self.doh_url.strip(),
            "chunk_size": int(self.chunk_size),
            "chunk_delay_ms": int(self.chunk_delay_ms),
            "split_http_host": bool(self.split_http_host),
            "minimize_to_tray": bool(self.minimize_to_tray),
            "test_url": self.test_url.strip() or DEFAULT_TEST_URL,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AppSettings":
        candidate = cls(
            host=str(data.get("host", DEFAULT_HOST)),
            port=int(data.get("port", DEFAULT_PORT)),
            method=str(data.get("method", BypassMethod.BOTH.value)),
            doh_url=str(data.get("doh_url", DEFAULT_DOH_URL)),
            chunk_size=int(data.get("chunk_size", DEFAULT_CHUNK_SIZE)),
            chunk_delay_ms=int(data.get("chunk_delay_ms", DEFAULT_CHUNK_DELAY_MS)),
            split_http_host=bool(data.get("split_http_host", True)),
            minimize_to_tray=bool(data.get("minimize_to_tray", True)),
            test_url=str(data.get("test_url", DEFAULT_TEST_URL)),
        )
        # Validate engine fields strictly.
        candidate.to_engine_config()
        return candidate


class SettingsStore:
    """Loads and saves AppSettings to a JSON file."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or (get_config_dir() / "settings.json")

    def load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return AppSettings.from_dict(raw)
        except Exception:  # noqa: BLE001
            pass
        return AppSettings()

    def save(self, settings: AppSettings) -> None:
        settings.to_engine_config()
        _atomic_write_json(self.path, settings.to_dict())


@dataclass
class ProxyBackupState:
    """Snapshot of the previous Windows system proxy settings."""

    active: bool = False
    proxy_enable: Optional[int] = None
    proxy_enable_exists: bool = False
    proxy_server: Optional[str] = None
    proxy_server_exists: bool = False
    proxy_override: Optional[str] = None
    proxy_override_exists: bool = False
    auto_config_url: Optional[str] = None
    auto_config_url_exists: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "proxy_enable": self.proxy_enable,
            "proxy_enable_exists": self.proxy_enable_exists,
            "proxy_server": self.proxy_server,
            "proxy_server_exists": self.proxy_server_exists,
            "proxy_override": self.proxy_override,
            "proxy_override_exists": self.proxy_override_exists,
            "auto_config_url": self.auto_config_url,
            "auto_config_url_exists": self.auto_config_url_exists,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProxyBackupState":
        return cls(
            active=bool(data.get("active", False)),
            proxy_enable=data.get("proxy_enable"),
            proxy_enable_exists=bool(data.get("proxy_enable_exists", False)),
            proxy_server=data.get("proxy_server"),
            proxy_server_exists=bool(data.get("proxy_server_exists", False)),
            proxy_override=data.get("proxy_override"),
            proxy_override_exists=bool(data.get("proxy_override_exists", False)),
            auto_config_url=data.get("auto_config_url"),
            auto_config_url_exists=bool(data.get("auto_config_url_exists", False)),
        )


class ProxyBackupStore:
    """Persists the crash-recovery backup state atomically to proxy_backup.json."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or (get_config_dir() / "proxy_backup.json")

    def load(self) -> Optional[ProxyBackupState]:
        if not self.path.exists():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return ProxyBackupState.from_dict(raw)
        except Exception:  # noqa: BLE001
            pass
        return None

    def save(self, state: ProxyBackupState) -> None:
        _atomic_write_json(self.path, state.to_dict())

    def clear(self) -> None:
        try:
            if self.path.exists():
                self.path.unlink()
        except OSError:
            pass

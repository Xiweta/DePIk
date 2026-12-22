"""Configuration model and validation for the DePik DPI bypass engine."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
DEFAULT_DOH_URL = "https://cloudflare-dns.com/dns-query"
DEFAULT_CHUNK_SIZE = 16
DEFAULT_CHUNK_DELAY_MS = 15


class BypassMethod(str, Enum):
    """Supported DPI evasion fragmentation modes."""

    TCP = "tcp"
    TLS = "tls"
    BOTH = "both"

    @classmethod
    def from_value(cls, value: str) -> "BypassMethod":
        normalized = (value or "").strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        raise ValueError(
            f"Gecersiz yontem: {value!r}. Beklenen: tcp, tls veya both."
        )


@dataclass
class EngineConfig:
    """Runtime settings for the local proxy engine."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    method: BypassMethod = BypassMethod.BOTH
    doh_url: str = DEFAULT_DOH_URL
    chunk_size: int = DEFAULT_CHUNK_SIZE
    chunk_delay_ms: int = DEFAULT_CHUNK_DELAY_MS
    split_http_host: bool = True
    connect_timeout: float = 10.0
    doh_timeout: float = 6.0

    def validate(self) -> None:
        """Validate all engine settings and raise ValueError on invalid input."""
        if not self.host or not isinstance(self.host, str):
            raise ValueError("Dinleme adresi bos olamaz.")
        if not isinstance(self.port, int) or not (1 <= self.port <= 65535):
            raise ValueError("Port 1 ile 65535 arasinda olmalidir.")
        if not isinstance(self.method, BypassMethod):
            self.method = BypassMethod.from_value(str(self.method))
        parsed = urlparse((self.doh_url or "").strip())
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("DoH adresi gecerli bir https:// URL'si olmalidir.")
        if not isinstance(self.chunk_size, int) or not (1 <= self.chunk_size <= 256):
            raise ValueError("Parca boyutu 1 ile 256 bayt arasinda olmalidir.")
        if not isinstance(self.chunk_delay_ms, int) or not (
            0 <= self.chunk_delay_ms <= 500
        ):
            raise ValueError("Parcalar arasi gecikme 0 ile 500 ms arasinda olmalidir.")
        if self.connect_timeout <= 0:
            raise ValueError("Baglanti zaman asimi sifirdan buyuk olmalidir.")
        if self.doh_timeout <= 0:
            raise ValueError("DoH zaman asimi sifirdan buyuk olmalidir.")

    def to_dict(self) -> dict:
        """Serialize engine settings to a JSON-friendly dictionary."""
        return {
            "host": self.host,
            "port": self.port,
            "method": self.method.value,
            "doh_url": self.doh_url,
            "chunk_size": self.chunk_size,
            "chunk_delay_ms": self.chunk_delay_ms,
            "split_http_host": self.split_http_host,
        }

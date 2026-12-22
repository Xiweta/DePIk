"""Connection test that strictly routes traffic through the local DePik proxy."""

from __future__ import annotations

from dataclasses import dataclass
import socket
import ssl
import time
from urllib.parse import urlparse


@dataclass(frozen=True)
class ConnectionTestResult:
    """Outcome of testing connectivity through the local proxy."""

    success: bool
    message: str
    status_code: int | None = None
    elapsed_ms: int | None = None


def test_proxy_connection(
    proxy_host: str,
    proxy_port: int,
    test_url: str,
    timeout: float = 8.0,
) -> ConnectionTestResult:
    """Perform an HTTP/HTTPS GET strictly through proxy_host:proxy_port."""
    parsed = urlparse(test_url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ConnectionTestResult(
            success=False,
            message="Geçersiz test adresi.",
        )

    target_host = parsed.hostname
    target_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    started = time.perf_counter()
    raw_sock: socket.socket | None = None
    wrapped_sock: ssl.SSLSocket | socket.socket | None = None

    try:
        raw_sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
        raw_sock.settimeout(timeout)

        if parsed.scheme == "https":
            connect_req = (
                f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
                f"Host: {target_host}:{target_port}\r\n"
                "Proxy-Connection: keep-alive\r\n\r\n"
            ).encode("ascii")
            raw_sock.sendall(connect_req)

            header_buf = bytearray()
            while b"\r\n\r\n" not in header_buf and len(header_buf) < 8192:
                chunk = raw_sock.recv(1024)
                if not chunk:
                    break
                header_buf.extend(chunk)

            first_line = header_buf.split(b"\r\n", 1)[0].decode(
                "latin-1", errors="replace"
            )
            if " 200" not in first_line:
                detail = ""
                sep = header_buf.find(b"\r\n\r\n")
                if sep != -1:
                    detail = header_buf[sep + 4 :].decode("utf-8", errors="replace").strip()
                suffix = f" ({detail})" if detail else ""
                return ConnectionTestResult(
                    success=False,
                    message=f"Proxy tüneli kurulamadı: {first_line or 'yanıt yok'}{suffix}",
                )

            from engine.doh import create_verified_ssl_context

            ctx = create_verified_ssl_context()
            wrapped_sock = ctx.wrap_socket(raw_sock, server_hostname=target_host)
            wrapped_sock.settimeout(timeout)
            req_target = path
        else:
            wrapped_sock = raw_sock
            req_target = test_url

        http_req = (
            f"GET {req_target} HTTP/1.1\r\n"
            f"Host: {target_host}\r\n"
            "User-Agent: DePik-ConnectionTest/1.0\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        wrapped_sock.sendall(http_req)

        resp_buf = bytearray()
        while b"\r\n" not in resp_buf and len(resp_buf) < 4096:
            chunk = wrapped_sock.recv(1024)
            if not chunk:
                break
            resp_buf.extend(chunk)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        status_line = resp_buf.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        parts = status_line.split(" ", 2)
        if len(parts) < 2 or not parts[1].isdigit():
            return ConnectionTestResult(
                success=False,
                message=f"Beklenmeyen yanıt: {status_line or 'boş yanıt'}",
                elapsed_ms=elapsed_ms,
            )

        status_code = int(parts[1])
        ok = 200 <= status_code < 400
        if ok:
            return ConnectionTestResult(
                success=True,
                message=f"Bağlantı başarılı (HTTP {status_code}, {elapsed_ms} ms).",
                status_code=status_code,
                elapsed_ms=elapsed_ms,
            )
        return ConnectionTestResult(
            success=False,
            message=f"Sunucu HTTP {status_code} döndürdü ({elapsed_ms} ms).",
            status_code=status_code,
            elapsed_ms=elapsed_ms,
        )
    except ConnectionRefusedError:
        return ConnectionTestResult(
            success=False,
            message="Yerel proxy çalışmıyor. Önce 'DePİkle' butonuna basın.",
        )
    except socket.timeout:
        return ConnectionTestResult(
            success=False,
            message="Bağlantı testi zaman aşımına uğradı.",
        )
    except ssl.SSLError as exc:
        return ConnectionTestResult(
            success=False,
            message=f"TLS el sıkışma hatası: {exc}",
        )
    except OSError as exc:
        return ConnectionTestResult(
            success=False,
            message=f"Ağ hatası: {exc}",
        )
    finally:
        for sock in (wrapped_sock, raw_sock):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

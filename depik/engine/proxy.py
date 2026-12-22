"""Asyncio local HTTP/HTTPS proxy server with DePik DPI bypass engine.

Design guarantees:
- Runs strictly on localhost (127.0.0.1 by default).
- Supports HTTPS CONNECT tunnels (fragmenting TLS ClientHello SNI).
- Supports plain HTTP requests (optionally splitting the Host header).
- Resolves domain names via DNS over HTTPS without circular proxy loops.
- Never decrypts TLS traffic, never installs certificates, and never writes
  visited domains or request logs to disk.
"""

from __future__ import annotations

import asyncio
import socket
from typing import Callable, List, Optional, Set, Tuple
from urllib.parse import urlparse

from .config import EngineConfig
from .doh import DoHError, DoHResolver, is_ip_literal
from .tls_fragment import (
    expected_tls_record_total_length,
    fragment_http_request,
    fragment_tls_client_hello,
    is_http_request,
    is_tls_client_hello_header,
)


LogCallback = Callable[[str, str], None]

BUFFER_SIZE = 65536
CLIENT_HELLO_READ_TIMEOUT = 1.5
CLIENT_HELLO_EXTRA_WAIT = 0.08
HEADER_READ_LIMIT = 65536


def _set_tcp_nodelay(writer: asyncio.StreamWriter) -> None:
    """Disable Nagle's algorithm so small fragmented packets leave immediately."""
    sock = writer.get_extra_info("socket")
    if sock is None:
        return
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass


def parse_connect_target(target: str) -> Tuple[str, int]:
    """Parse host:port or [ipv6]:port target from an HTTP CONNECT line."""
    raw = target.strip()
    if raw.startswith("["):
        end_bracket = raw.find("]")
        if end_bracket == -1:
            raise ValueError("Gecersiz IPv6 hedefi.")
        host = raw[1:end_bracket]
        rest = raw[end_bracket + 1 :]
        if rest.startswith(":"):
            port = int(rest[1:])
        else:
            port = 443
    elif ":" in raw:
        host, port_str = raw.rsplit(":", 1)
        port = int(port_str)
    else:
        host = raw
        port = 443

    if not host or not (1 <= port <= 65535):
        raise ValueError("Gecersiz CONNECT hedef adresi veya portu.")
    return host, port


def rewrite_http_proxy_request(raw_request: bytes) -> Tuple[str, int, bytes]:
    """Extract target (host, port) and normalize an HTTP proxy request to origin form.

    Strips hop-by-hop Proxy-* headers before forwarding to the origin server.
    """
    header_end = raw_request.find(b"\r\n\r\n")
    if header_end == -1:
        raise ValueError("Eksik HTTP basligi.")

    head_bytes = raw_request[:header_end]
    body_bytes = raw_request[header_end + 4 :]
    lines = head_bytes.split(b"\r\n")
    if not lines:
        raise ValueError("Bos HTTP istegi.")

    req_parts = lines[0].decode("latin-1").split(" ", 2)
    if len(req_parts) != 3:
        raise ValueError("Gecersiz HTTP istek satiri.")
    method, target, version = req_parts

    host: Optional[str] = None
    port: Optional[int] = None
    origin_target = target

    if target.lower().startswith("http://"):
        parsed = urlparse(target)
        host = parsed.hostname
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        origin_target = path

    filtered_headers: List[bytes] = []
    for line in lines[1:]:
        if b":" not in line:
            filtered_headers.append(line)
            continue
        name, value = line.split(b":", 1)
        name_lower = name.strip().lower()
        if name_lower in (b"proxy-connection", b"proxy-authorization"):
            continue
        if name_lower == b"host" and host is None:
            host_val = value.strip().decode("latin-1")
            if host_val.startswith("["):
                end_b = host_val.find("]")
                if end_b != -1:
                    host = host_val[1:end_b]
                    rest = host_val[end_b + 1 :]
                    port = int(rest[1:]) if rest.startswith(":") else 80
            elif ":" in host_val:
                host, port_str = host_val.rsplit(":", 1)
                port = int(port_str)
            else:
                host = host_val
                port = 80
        filtered_headers.append(line)

    if not host:
        raise ValueError("HTTP isteginde hedef sunucu bulunamadi.")
    if port is None:
        port = 80

    new_first_line = f"{method} {origin_target} {version}".encode("latin-1")
    rebuilt = (
        b"\r\n".join([new_first_line] + filtered_headers) + b"\r\n\r\n" + body_bytes
    )
    return host, port, rebuilt


class DePikProxyServer:
    """Local asyncio HTTP/HTTPS proxy server using custom DPI fragmentation."""

    def __init__(
        self,
        config: EngineConfig,
        log_callback: Optional[LogCallback] = None,
        resolver: Optional[DoHResolver] = None,
    ) -> None:
        config.validate()
        self.config = config
        self._log_callback = log_callback
        self._resolver = resolver or DoHResolver(
            doh_url=config.doh_url,
            timeout=config.doh_timeout,
            log_callback=log_callback,
        )
        self._server: Optional[asyncio.AbstractServer] = None
        self._tasks: Set[asyncio.Task[None]] = set()
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def bound_port(self) -> int:
        """Return actual bound TCP port (useful when port=0 in tests)."""
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.config.port

    def update_runtime_settings(
        self,
        method=None,
        chunk_size: Optional[int] = None,
        chunk_delay_ms: Optional[int] = None,
        split_http_host: Optional[bool] = None,
    ) -> None:
        """Apply fragmentation tweaks live to new connections without restart."""
        if method is not None:
            self.config.method = method
        if chunk_size is not None:
            self.config.chunk_size = chunk_size
        if chunk_delay_ms is not None:
            self.config.chunk_delay_ms = chunk_delay_ms
        if split_http_host is not None:
            self.config.split_http_host = split_http_host
        self.config.validate()

    def _log(self, level: str, message: str) -> None:
        if self._log_callback is not None:
            self._log_callback(level, message)

    async def start(self) -> None:
        """Bind the local TCP listener and begin accepting proxy connections."""
        if self._running:
            return
        self.config.validate()
        self._server = await asyncio.start_server(
            self._handle_client_wrapper,
            host=self.config.host,
            port=self.config.port,
            reuse_address=True,
        )
        self._running = True
        self._log(
            "INFO",
            f"Proxy motoru baslatildi: {self.config.host}:{self.bound_port} "
            f"(yontem: {self.config.method.value}, parca: {self.config.chunk_size} B, "
            f"gecikme: {self.config.chunk_delay_ms} ms)",
        )

    async def stop(self) -> None:
        """Stop listening and cleanly close all active tunnel tasks."""
        if not self._running and self._server is None:
            return
        self._running = False

        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:  # noqa: BLE001
                pass
            self._server = None

        if self._tasks:
            tasks = list(self._tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._tasks.clear()

        self._resolver.clear_cache()
        self._log("INFO", "Proxy motoru durduruldu.")

    def _handle_client_wrapper(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send_fragmented(
        self,
        writer: asyncio.StreamWriter,
        chunks: List[bytes],
    ) -> None:
        delay_sec = max(0, self.config.chunk_delay_ms) / 1000.0
        for idx, chunk in enumerate(chunks):
            if not chunk:
                continue
            writer.write(chunk)
            await writer.drain()
            if delay_sec > 0 and idx < len(chunks) - 1:
                await asyncio.sleep(delay_sec)

    def _is_self_target(self, host: str, port: int) -> bool:
        """Prevent infinite recursion if a client tries to proxy to DePik itself."""
        cleaned = host.strip("[]").lower()
        return port == self.bound_port and cleaned in (
            "127.0.0.1",
            "localhost",
            "::1",
            self.config.host.lower(),
        )

    async def _connect_upstream(
        self,
        host: str,
        port: int,
    ) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if is_ip_literal(host):
            candidates = [host.strip("[]")]
        else:
            candidates = await self._resolver.resolve(host)

        if not candidates:
            raise DoHError("Hedef IP adresi bulunamadi.")

        per_ip_timeout = max(2.0, min(self.config.connect_timeout, 5.0))
        last_error: Optional[Exception] = None
        for ip in candidates[:4]:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(ip, port),
                    timeout=per_ip_timeout,
                )
                _set_tcp_nodelay(writer)
                return reader, writer
            except Exception as exc:  # noqa: BLE001
                last_error = exc

        raise ConnectionError(f"Hedef sunucuya baglanilamadi: {last_error}")

    async def _pipe(
        self,
        src: asyncio.StreamReader,
        dst: asyncio.StreamWriter,
    ) -> None:
        try:
            while True:
                data = await src.read(BUFFER_SIZE)
                if not data:
                    break
                dst.write(data)
                await dst.drain()
        except (ConnectionError, asyncio.CancelledError, OSError):
            pass
        finally:
            try:
                if not dst.is_closing():
                    dst.close()
            except OSError:
                pass

    async def _read_initial_tls_packet(
        self,
        client_reader: asyncio.StreamReader,
    ) -> bytes:
        """Read the first packet on a CONNECT tunnel, completing a ClientHello if split."""
        try:
            data = await asyncio.wait_for(
                client_reader.read(BUFFER_SIZE),
                timeout=CLIENT_HELLO_READ_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return b""
        if not data:
            return b""

        if is_tls_client_hello_header(data):
            expected_len = expected_tls_record_total_length(data)
            if expected_len is not None:
                while len(data) < expected_len:
                    try:
                        more = await asyncio.wait_for(
                            client_reader.read(BUFFER_SIZE),
                            timeout=CLIENT_HELLO_EXTRA_WAIT,
                        )
                    except asyncio.TimeoutError:
                        break
                    if not more:
                        break
                    data += more
        return data

    async def _send_http_error(
        self,
        writer: asyncio.StreamWriter,
        code: int,
        reason: str,
        detail: str = "",
    ) -> None:
        body = (detail or f"{code} {reason}").encode("utf-8", errors="replace")
        response = (
            f"HTTP/1.1 {code} {reason}\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            "Connection: close\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        ).encode("ascii") + body
        try:
            writer.write(response)
            await writer.drain()
        except (ConnectionError, OSError):
            pass

    async def _handle_connect(
        self,
        target: str,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        try:
            host, port = parse_connect_target(target)
        except ValueError:
            await self._send_http_error(client_writer, 400, "Bad Request")
            return

        if self._is_self_target(host, port):
            await self._send_http_error(
                client_writer,
                403,
                "Forbidden",
                "DePik kendi proxy portuna yonlendirilemez.",
            )
            return

        upstream_writer: Optional[asyncio.StreamWriter] = None
        try:
            upstream_reader, upstream_writer = await self._connect_upstream(host, port)
        except DoHError as exc:
            msg = f"DNS/DoH cozumleme hatasi: {exc}"
            self._log("WARN", msg)
            await self._send_http_error(client_writer, 502, "Bad Gateway", msg)
            return
        except (ConnectionError, OSError, asyncio.TimeoutError) as exc:
            msg = f"Hedef sunucuya baglanilamadi: {exc}"
            self._log("WARN", msg)
            await self._send_http_error(client_writer, 502, "Bad Gateway", msg)
            return

        try:
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()

            first_packet = await self._read_initial_tls_packet(client_reader)
            if not first_packet:
                return

            if is_tls_client_hello_header(first_packet):
                chunks = fragment_tls_client_hello(
                    first_packet,
                    method=self.config.method,
                    chunk_size=self.config.chunk_size,
                )
                await self._send_fragmented(upstream_writer, chunks)
            elif self.config.split_http_host and is_http_request(first_packet):
                chunks = fragment_http_request(
                    first_packet,
                    chunk_size=self.config.chunk_size,
                    split_host=True,
                )
                await self._send_fragmented(upstream_writer, chunks)
            else:
                upstream_writer.write(first_packet)
                await upstream_writer.drain()

            await asyncio.gather(
                self._pipe(client_reader, upstream_writer),
                self._pipe(upstream_reader, client_writer),
                return_exceptions=True,
            )
        except (ConnectionError, OSError, asyncio.CancelledError):
            pass
        finally:
            if upstream_writer is not None:
                upstream_writer.close()
                try:
                    await upstream_writer.wait_closed()
                except Exception:  # noqa: BLE001
                    pass

    async def _handle_plain_http(
        self,
        raw_head: bytes,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        try:
            host, port, rebuilt_request = rewrite_http_proxy_request(raw_head)
        except ValueError:
            await self._send_http_error(client_writer, 400, "Bad Request")
            return

        if self._is_self_target(host, port):
            await self._send_http_error(
                client_writer,
                403,
                "Forbidden",
                "DePik kendi proxy portuna yonlendirilemez.",
            )
            return

        upstream_writer: Optional[asyncio.StreamWriter] = None
        try:
            upstream_reader, upstream_writer = await self._connect_upstream(host, port)
        except (DoHError, ConnectionError, OSError, asyncio.TimeoutError) as exc:
            msg = f"HTTP yonlendirme hatasi: {exc}"
            self._log("WARN", msg)
            await self._send_http_error(client_writer, 502, "Bad Gateway", msg)
            return

        try:
            if self.config.split_http_host:
                chunks = fragment_http_request(
                    rebuilt_request,
                    chunk_size=self.config.chunk_size,
                    split_host=True,
                )
                await self._send_fragmented(upstream_writer, chunks)
            else:
                upstream_writer.write(rebuilt_request)
                await upstream_writer.drain()

            await asyncio.gather(
                self._pipe(client_reader, upstream_writer),
                self._pipe(upstream_reader, client_writer),
                return_exceptions=True,
            )
        except (ConnectionError, OSError, asyncio.CancelledError):
            pass
        finally:
            if upstream_writer is not None:
                upstream_writer.close()
                try:
                    await upstream_writer.wait_closed()
                except Exception:  # noqa: BLE001
                    pass

    async def _read_http_headers(
        self,
        reader: asyncio.StreamReader,
    ) -> bytes:
        buf = bytearray()
        while b"\r\n\r\n" not in buf and len(buf) < HEADER_READ_LIMIT:
            try:
                chunk = await asyncio.wait_for(reader.read(4096), timeout=10.0)
            except asyncio.TimeoutError:
                break
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    async def _handle_client(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        _set_tcp_nodelay(client_writer)
        try:
            raw = await self._read_http_headers(client_reader)
            if not raw:
                return

            first_line_end = raw.find(b"\r\n")
            if first_line_end == -1:
                await self._send_http_error(client_writer, 400, "Bad Request")
                return

            first_line = raw[:first_line_end].decode("latin-1", errors="replace")
            parts = first_line.split(" ", 2)
            if len(parts) < 2:
                await self._send_http_error(client_writer, 400, "Bad Request")
                return

            method = parts[0].upper()
            target = parts[1]

            if method == "CONNECT":
                await self._handle_connect(target, client_reader, client_writer)
            elif is_http_request(raw):
                await self._handle_plain_http(raw, client_reader, client_writer)
            else:
                await self._send_http_error(client_writer, 405, "Method Not Allowed")
        except (ConnectionError, OSError, asyncio.CancelledError):
            pass
        finally:
            try:
                if not client_writer.is_closing():
                    client_writer.close()
                await client_writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

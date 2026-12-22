"""RFC 8484 DNS over HTTPS (DoH) resolver with fallback, circuit breaker, and TTL cache.

Connects directly to DoH servers using TLS over asyncio (ignoring environment
proxy variables) so there is never a circular loop through the local proxy.

Resilience on restricted Windows networks:
- Reads HTTP/1.1 responses using Content-Length / chunked framing instead of
  waiting for TCP/TLS EOF (prevents hangs/timeouts on DoH servers).
- Automatically tries fallback DoH providers if the primary DoH fails.
- Falls back to system DNS (getaddrinfo) if all DoH endpoints are unreachable,
  using a short cooldown so web pages do not stall with 502 Bad Gateway.
- Never writes DNS queries or resolved domains to disk.
"""

from __future__ import annotations

import asyncio
import ipaddress
import random
import socket
import ssl
import struct
import time
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse


DNS_TYPE_A = 1
DNS_TYPE_AAAA = 28
DNS_CLASS_IN = 1

DEFAULT_BOOTSTRAP_IPS: Dict[str, List[str]] = {
    "cloudflare-dns.com": ["1.1.1.1", "1.0.0.1"],
    "one.one.one.one": ["1.1.1.1", "1.0.0.1"],
    "dns.google": ["8.8.8.8", "8.8.4.4"],
    "dns.quad9.net": ["9.9.9.9", "149.112.112.112"],
    "dns.adguard-dns.com": ["94.140.14.14", "94.140.15.15"],
    "doh.opendns.com": ["208.67.222.222", "208.67.220.220"],
}

FALLBACK_DOH_URLS: List[str] = [
    "https://cloudflare-dns.com/dns-query",
    "https://dns.google/dns-query",
    "https://dns.quad9.net/dns-query",
]

MIN_CACHE_TTL = 30
MAX_CACHE_TTL = 3600
ENDPOINT_COOLDOWN_SEC = 30.0
MAX_DOH_HEADERS = 32768


class DoHError(RuntimeError):
    """Raised when a domain name cannot be resolved via DoH or fallback DNS."""


def is_ip_literal(host: str) -> bool:
    """Return True if host is already an IPv4 or IPv6 address literal."""
    cleaned = host.strip("[]")
    try:
        ipaddress.ip_address(cleaned)
        return True
    except ValueError:
        return False


def order_ipv4_first(addresses: List[str]) -> List[str]:
    """Return unique IP addresses with IPv4 entries ordered before IPv6."""
    ipv4: List[str] = []
    ipv6: List[str] = []
    seen = set()
    for addr in addresses:
        cleaned = addr.strip("[]")
        if cleaned in seen:
            continue
        seen.add(cleaned)
        try:
            ip_obj = ipaddress.ip_address(cleaned)
            if ip_obj.version == 4:
                ipv4.append(cleaned)
            else:
                ipv6.append(cleaned)
        except ValueError:
            continue
    return ipv4 + ipv6


def build_dns_query(
    hostname: str,
    qtype: int = DNS_TYPE_A,
    tx_id: Optional[int] = None,
) -> bytes:
    """Encode a minimal RFC 1035 DNS query message in wire format."""
    if tx_id is None:
        tx_id = random.randint(0, 0xFFFF)

    header = struct.pack("!HHHHHH", tx_id, 0x0100, 1, 0, 0, 0)

    labels = hostname.strip(".").encode("idna").split(b".")
    if not labels or any(len(lbl) == 0 or len(lbl) > 63 for lbl in labels):
        raise ValueError(f"Gecersiz alan adi: {hostname!r}")

    qname = b"".join(bytes([len(lbl)]) + lbl for lbl in labels) + b"\x00"
    question = qname + struct.pack("!HH", qtype, DNS_CLASS_IN)
    return header + question


def _skip_dns_name(packet: bytes, offset: int) -> int:
    """Advance past a DNS name (supporting compression pointers) safely."""
    length = len(packet)
    pos = offset
    jumps = 0
    while pos < length:
        label_len = packet[pos]
        if label_len == 0:
            return pos + 1
        if (label_len & 0xC0) == 0xC0:
            if pos + 2 > length:
                raise DoHError("Bozuk DNS isim isaretcisi.")
            jumps += 1
            if jumps > 16:
                raise DoHError("DNS isim isaretcisinde dongu algilandi.")
            return pos + 2
        pos += 1 + label_len
        if pos > length:
            raise DoHError("Kesilmis DNS isim etiketi.")
    raise DoHError("Sonlanmamis DNS ismi.")


def parse_dns_response(packet: bytes) -> Tuple[List[str], int]:
    """Parse A and AAAA answer records and minimum TTL from a DNS wire response."""
    if len(packet) < 12:
        raise DoHError("DNS yaniti cok kisa.")

    _tx_id, flags, qdcount, ancount, _nscount, _arcount = struct.unpack(
        "!HHHHHH", packet[:12]
    )
    rcode = flags & 0x0F
    if rcode != 0:
        raise DoHError(f"DNS hata kodu: {rcode}")

    offset = 12
    for _ in range(qdcount):
        offset = _skip_dns_name(packet, offset)
        if offset + 4 > len(packet):
            raise DoHError("Kesilmis DNS soru bolumu.")
        offset += 4

    addresses: List[str] = []
    min_ttl: Optional[int] = None

    for _ in range(ancount):
        offset = _skip_dns_name(packet, offset)
        if offset + 10 > len(packet):
            raise DoHError("Kesilmis DNS yanit kaydi.")
        rtype, rclass, ttl, rdlength = struct.unpack(
            "!HHIH", packet[offset : offset + 10]
        )
        offset += 10
        if offset + rdlength > len(packet):
            raise DoHError("Kesilmis DNS kayit verisi.")
        rdata = packet[offset : offset + rdlength]
        offset += rdlength

        if rclass != DNS_CLASS_IN:
            continue
        if rtype == DNS_TYPE_A and rdlength == 4:
            addresses.append(str(ipaddress.IPv4Address(rdata)))
            min_ttl = ttl if min_ttl is None else min(min_ttl, ttl)
        elif rtype == DNS_TYPE_AAAA and rdlength == 16:
            addresses.append(str(ipaddress.IPv6Address(rdata)))
            min_ttl = ttl if min_ttl is None else min(min_ttl, ttl)

    effective_ttl = (
        MAX_CACHE_TTL
        if min_ttl is None
        else max(MIN_CACHE_TTL, min(MAX_CACHE_TTL, min_ttl))
    )
    return order_ipv4_first(addresses), effective_ttl


def _decode_chunked_body(raw_body: bytes) -> bytes:
    """Decode an HTTP/1.1 chunked transfer-encoded response body."""
    pos = 0
    out = bytearray()
    total = len(raw_body)
    while pos < total:
        line_end = raw_body.find(b"\r\n", pos)
        if line_end == -1:
            break
        size_token = raw_body[pos:line_end].split(b";", 1)[0].strip()
        try:
            chunk_len = int(size_token, 16)
        except ValueError as exc:
            raise DoHError("Gecersiz HTTP chunk boyutu.") from exc
        pos = line_end + 2
        if chunk_len == 0:
            break
        if pos + chunk_len > total:
            raise DoHError("Kesilmis HTTP chunk verisi.")
        out.extend(raw_body[pos : pos + chunk_len])
        pos += chunk_len + 2
    return bytes(out)


def _parse_http_head(head_bytes: bytes) -> Tuple[int, bool, Optional[int]]:
    head = head_bytes.decode("latin-1", errors="replace")
    lines = head.split("\r\n")
    if not lines:
        raise DoHError("Bos DoH HTTP durum satiri.")
    status_parts = lines[0].split(" ", 2)
    if len(status_parts) < 2 or not status_parts[1].isdigit():
        raise DoHError("Okunamayan DoH HTTP durum satiri.")
    status_code = int(status_parts[1])

    is_chunked = False
    content_length: Optional[int] = None
    for line in lines[1:]:
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = k.strip().lower()
        val = v.strip().lower()
        if key == "transfer-encoding" and "chunked" in val:
            is_chunked = True
        elif key == "content-length":
            try:
                content_length = int(val)
            except ValueError:
                pass
    return status_code, is_chunked, content_length


def parse_http_response(raw_response: bytes) -> Tuple[int, bytes]:
    """Extract status code and decoded body from a raw HTTP/1.1 response."""
    sep = raw_response.find(b"\r\n\r\n")
    if sep == -1:
        raise DoHError("Gecersiz DoH HTTP yaniti.")
    status_code, is_chunked, content_length = _parse_http_head(raw_response[:sep])
    body = raw_response[sep + 4 :]

    if is_chunked:
        body = _decode_chunked_body(body)
    elif content_length is not None:
        body = body[:content_length]

    return status_code, body


async def read_http_response_stream(
    reader: asyncio.StreamReader,
    timeout: float,
) -> Tuple[int, bytes]:
    """Read a complete HTTP/1.1 response without waiting unnecessarily for EOF."""
    buf = bytearray()
    while b"\r\n\r\n" not in buf and len(buf) < MAX_DOH_HEADERS:
        chunk = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        if not chunk:
            break
        buf.extend(chunk)

    sep = buf.find(b"\r\n\r\n")
    if sep == -1:
        raise DoHError("Gecersiz veya bos DoH HTTP yaniti.")

    status_code, is_chunked, content_length = _parse_http_head(bytes(buf[:sep]))
    body = bytearray(buf[sep + 4 :])

    if content_length is not None:
        remaining = content_length - len(body)
        while remaining > 0:
            chunk = await asyncio.wait_for(
                reader.read(min(65536, remaining)), timeout=timeout
            )
            if not chunk:
                break
            body.extend(chunk)
            remaining -= len(chunk)
        return status_code, bytes(body[:content_length])

    if is_chunked:
        while b"\r\n0\r\n\r\n" not in body and not body.startswith(b"0\r\n\r\n"):
            chunk = await asyncio.wait_for(reader.read(4096), timeout=timeout)
            if not chunk:
                break
            body.extend(chunk)
        return status_code, _decode_chunked_body(bytes(body))

    while True:
        chunk = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        if not chunk:
            break
        body.extend(chunk)
    return status_code, bytes(body)


def _parse_doh_endpoint(doh_url: str) -> Tuple[str, int, str]:
    parsed = urlparse(doh_url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("DoH adresi gecerli bir https:// URL'si olmalidir.")
    path = parsed.path or "/dns-query"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return parsed.hostname, parsed.port or 443, path


def create_verified_ssl_context() -> ssl.SSLContext:
    """Create a verified TLS context using OS certs plus certifi if available."""
    ctx = ssl.create_default_context()
    try:
        import certifi  # type: ignore[import-not-found]

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        pass
    return ctx


class DoHResolver:
    """Async RFC 8484 DoH resolver with fallback DoH, system DNS fallback, and TTL cache."""

    def __init__(
        self,
        doh_url: str,
        timeout: float = 4.0,
        log_callback: Optional[Callable[[str, str], None]] = None,
        allow_system_fallback: bool = True,
        enable_fallback_providers: bool = True,
    ) -> None:
        self.doh_url = doh_url.strip()
        self.doh_host, self.doh_port, self.doh_path = _parse_doh_endpoint(self.doh_url)
        self.timeout = timeout
        self._log_callback = log_callback
        self._allow_system_fallback = allow_system_fallback
        self._enable_fallback_providers = enable_fallback_providers
        self._ssl_context = create_verified_ssl_context()
        # In-memory only cache: hostname -> (expires_monotonic, [ips])
        self._cache: Dict[str, Tuple[float, List[str]]] = {}
        # Circuit breaker: endpoint_url -> retry_after_monotonic
        self._cooldowns: Dict[str, float] = {}
        self._last_fallback_log: float = 0.0

        self._endpoints: List[Tuple[str, str, int, str]] = [
            (self.doh_url, self.doh_host, self.doh_port, self.doh_path)
        ]
        if enable_fallback_providers:
            for alt_url in FALLBACK_DOH_URLS:
                if alt_url.rstrip("/") == self.doh_url.rstrip("/"):
                    continue
                alt_host, alt_port, alt_path = _parse_doh_endpoint(alt_url)
                self._endpoints.append((alt_url, alt_host, alt_port, alt_path))

    def clear_cache(self) -> None:
        """Clear the in-memory DNS cache and endpoint cooldowns."""
        self._cache.clear()
        self._cooldowns.clear()

    def _emit_log(self, level: str, message: str) -> None:
        if self._log_callback is not None:
            self._log_callback(level, message)

    def _emit_fallback_notice(self, message: str) -> None:
        now = time.monotonic()
        if now - self._last_fallback_log >= 15.0:
            self._last_fallback_log = now
            self._emit_log("WARN", message)

    async def _get_bootstrap_ips(self, host: str, port: int) -> List[str]:
        if is_ip_literal(host):
            return [host.strip("[]")]
        if host in DEFAULT_BOOTSTRAP_IPS:
            return list(DEFAULT_BOOTSTRAP_IPS[host])

        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return order_ipv4_first([info[4][0] for info in infos])

    async def _query_endpoint(
        self,
        endpoint: Tuple[str, str, int, str],
        hostname: str,
        qtype: int,
    ) -> Tuple[List[str], int]:
        _url, doh_host, doh_port, doh_path = endpoint
        wire_query = build_dns_query(hostname, qtype=qtype)
        host_header = doh_host if doh_port == 443 else f"{doh_host}:{doh_port}"
        request = (
            f"POST {doh_path} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            "Content-Type: application/dns-message\r\n"
            "Accept: application/dns-message\r\n"
            f"Content-Length: {len(wire_query)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii") + wire_query

        bootstrap_ips = await self._get_bootstrap_ips(doh_host, doh_port)
        if not bootstrap_ips:
            raise DoHError("DoH sunucusu icin IP bulunamadi.")

        per_attempt_timeout = max(1.5, min(self.timeout, 3.5))
        last_err: Optional[Exception] = None
        for ip in bootstrap_ips:
            writer: Optional[asyncio.StreamWriter] = None
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(
                        ip,
                        doh_port,
                        ssl=self._ssl_context,
                        server_hostname=doh_host,
                    ),
                    timeout=per_attempt_timeout,
                )
                writer.write(request)
                await asyncio.wait_for(writer.drain(), timeout=per_attempt_timeout)
                status_code, body = await read_http_response_stream(
                    reader, timeout=per_attempt_timeout
                )
                if status_code != 200:
                    raise DoHError(f"DoH sunucusu HTTP {status_code} dondurdu.")
                return parse_dns_response(body)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            finally:
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:  # noqa: BLE001
                        pass

        raise DoHError(f"{doh_host} ulasilamadi: {last_err}")

    async def _query_over_https(self, hostname: str, qtype: int) -> Tuple[List[str], int]:
        now = time.monotonic()
        last_err: Optional[Exception] = None

        for idx, endpoint in enumerate(self._endpoints):
            url = endpoint[0]
            if self._cooldowns.get(url, 0.0) > now:
                continue
            try:
                result = await self._query_endpoint(endpoint, hostname, qtype)
                self._cooldowns.pop(url, None)
                if idx > 0:
                    self._emit_fallback_notice(
                        f"Birincil DoH yanit vermedi; yedek DoH kullaniliyor ({endpoint[1]})."
                    )
                return result
            except DoHError as exc:
                # An actual DNS response like NXDOMAIN (rcode != 0) means the DoH server
                # itself is healthy; do not put the endpoint into cooldown or blame DoH.
                if "DNS hata kodu:" in str(exc):
                    raise
                last_err = exc
                self._cooldowns[url] = time.monotonic() + ENDPOINT_COOLDOWN_SEC

        if last_err is None:
            raise DoHError("Tum DoH sunuculari gecici bekleme suresinde.")
        raise last_err

    async def _resolve_via_system_dns(self, hostname: str) -> List[str]:
        loop = asyncio.get_running_loop()
        infos = await asyncio.wait_for(
            loop.getaddrinfo(hostname, None, type=socket.SOCK_STREAM),
            timeout=self.timeout,
        )
        return order_ipv4_first([info[4][0] for info in infos])

    async def resolve(self, hostname: str) -> List[str]:
        """Resolve hostname to IP addresses via DoH with resilient fallbacks."""
        clean_host = hostname.strip().strip("[]").lower()
        if is_ip_literal(clean_host):
            return [clean_host]

        now = time.monotonic()
        cached = self._cache.get(clean_host)
        if cached is not None and cached[0] > now:
            return list(cached[1])

        doh_error: Optional[Exception] = None
        try:
            addresses, ttl = await self._query_over_https(clean_host, DNS_TYPE_A)
            if not addresses:
                addresses, ttl = await self._query_over_https(clean_host, DNS_TYPE_AAAA)
            if addresses:
                self._cache[clean_host] = (now + ttl, list(addresses))
                return addresses
        except Exception as exc:  # noqa: BLE001
            doh_error = exc
            # Do not retry system DNS on explicit NXDOMAIN from a healthy DoH server.
            if "DNS hata kodu:" in str(exc) and not self._allow_system_fallback:
                raise DoHError(str(exc)) from exc

        if self._allow_system_fallback:
            try:
                sys_ips = await self._resolve_via_system_dns(clean_host)
                if sys_ips:
                    if doh_error is not None:
                        self._emit_fallback_notice(
                            f"DoH ulasilamadi ({doh_error}); sistem DNS yedegi kullaniliyor."
                        )
                    self._cache[clean_host] = (now + MIN_CACHE_TTL, list(sys_ips))
                    return sys_ips
            except Exception as sys_exc:  # noqa: BLE001
                raise DoHError(
                    f"DNS cozumleme basarisiz (DoH: {doh_error}, Sistem DNS: {sys_exc})"
                ) from sys_exc

        if doh_error is not None:
            raise DoHError(str(doh_error)) from doh_error
        raise DoHError("Alan adi icin IP kaydi bulunamadi.")

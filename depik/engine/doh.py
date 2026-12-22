"""RFC 8484 DNS over HTTPS (DoH) resolver with bootstrap IPs and TTL caching.

Connects directly to DoH servers using TLS over asyncio (ignoring environment
proxy variables) so there is never a circular loop through the local proxy.
"""

from __future__ import annotations

import asyncio
import ipaddress
import random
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

MIN_CACHE_TTL = 30
MAX_CACHE_TTL = 3600


class DoHError(RuntimeError):
    """Raised when a domain name cannot be resolved via DoH."""


def is_ip_literal(host: str) -> bool:
    """Return True if host is already an IPv4 or IPv6 address literal."""
    cleaned = host.strip("[]")
    try:
        ipaddress.ip_address(cleaned)
        return True
    except ValueError:
        return False


def build_dns_query(
    hostname: str,
    qtype: int = DNS_TYPE_A,
    tx_id: Optional[int] = None,
) -> bytes:
    """Encode a minimal RFC 1035 DNS query message in wire format."""
    if tx_id is None:
        tx_id = random.randint(0, 0xFFFF)

    # Header: ID, Flags (RD=1 -> 0x0100), QDCOUNT=1, ANCOUNT=0, NSCOUNT=0, ARCOUNT=0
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
    return addresses, effective_ttl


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
        pos += chunk_len + 2  # Skip trailing CRLF
    return bytes(out)


def parse_http_response(raw_response: bytes) -> Tuple[int, bytes]:
    """Extract status code and decoded body from a raw HTTP/1.1 response."""
    sep = raw_response.find(b"\r\n\r\n")
    if sep == -1:
        raise DoHError("Gecersiz DoH HTTP yaniti.")
    head = raw_response[:sep].decode("latin-1", errors="replace")
    body = raw_response[sep + 4 :]

    lines = head.split("\r\n")
    if not lines:
        raise DoHError("Bos DoH HTTP durum satiri.")
    status_parts = lines[0].split(" ", 2)
    if len(status_parts) < 2:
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

    if is_chunked:
        body = _decode_chunked_body(body)
    elif content_length is not None:
        body = body[:content_length]

    return status_code, body


class DoHResolver:
    """Async RFC 8484 DNS-over-HTTPS resolver with in-memory TTL cache."""

    def __init__(
        self,
        doh_url: str,
        timeout: float = 6.0,
        log_callback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.doh_url = doh_url.strip()
        parsed = urlparse(self.doh_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("DoH adresi gecerli bir https:// URL'si olmalidir.")
        self.doh_host = parsed.hostname
        self.doh_port = parsed.port or 443
        self.doh_path = parsed.path or "/dns-query"
        if parsed.query:
            self.doh_path = f"{self.doh_path}?{parsed.query}"
        self.timeout = timeout
        self._log_callback = log_callback
        self._ssl_context = ssl.create_default_context()
        # In-memory only cache: hostname -> (expires_monotonic, [ips])
        self._cache: Dict[str, Tuple[float, List[str]]] = {}

    def clear_cache(self) -> None:
        """Clear the in-memory DNS cache."""
        self._cache.clear()

    def _emit_log(self, level: str, message: str) -> None:
        if self._log_callback is not None:
            self._log_callback(level, message)

    async def _get_bootstrap_ips(self) -> List[str]:
        if is_ip_literal(self.doh_host):
            return [self.doh_host.strip("[]")]
        if self.doh_host in DEFAULT_BOOTSTRAP_IPS:
            return list(DEFAULT_BOOTSTRAP_IPS[self.doh_host])

        # For custom DoH domains not in the bootstrap list, resolve only that host once.
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(
            self.doh_host, self.doh_port, type=asyncio.socket.SOCK_STREAM
        )
        seen: List[str] = []
        for info in infos:
            ip = info[4][0]
            if ip not in seen:
                seen.append(ip)
        return seen

    async def _query_over_https(self, hostname: str, qtype: int) -> Tuple[List[str], int]:
        wire_query = build_dns_query(hostname, qtype=qtype)
        host_header = (
            self.doh_host
            if self.doh_port == 443
            else f"{self.doh_host}:{self.doh_port}"
        )
        request = (
            f"POST {self.doh_path} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            "Content-Type: application/dns-message\r\n"
            "Accept: application/dns-message\r\n"
            f"Content-Length: {len(wire_query)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii") + wire_query

        bootstrap_ips = await self._get_bootstrap_ips()
        if not bootstrap_ips:
            raise DoHError("DoH sunucusu icin IP bulunamadi.")

        last_err: Optional[Exception] = None
        for ip in bootstrap_ips:
            writer: Optional[asyncio.StreamWriter] = None
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(
                        ip,
                        self.doh_port,
                        ssl=self._ssl_context,
                        server_hostname=self.doh_host,
                    ),
                    timeout=self.timeout,
                )
                writer.write(request)
                await asyncio.wait_for(writer.drain(), timeout=self.timeout)
                raw = await asyncio.wait_for(reader.read(), timeout=self.timeout)
                status_code, body = parse_http_response(raw)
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

        raise DoHError(f"DoH sorgusu basarisiz: {last_err}")

    async def resolve(self, hostname: str) -> List[str]:
        """Resolve hostname to IP addresses via DoH (returns IP literals unchanged)."""
        clean_host = hostname.strip().strip("[]").lower()
        if is_ip_literal(clean_host):
            return [clean_host]

        now = time.monotonic()
        cached = self._cache.get(clean_host)
        if cached is not None and cached[0] > now:
            return list(cached[1])

        addresses, ttl = await self._query_over_https(clean_host, DNS_TYPE_A)
        if not addresses:
            addresses, ttl = await self._query_over_https(clean_host, DNS_TYPE_AAAA)
        if not addresses:
            raise DoHError("Alan adi icin IP kaydi bulunamadi.")

        self._cache[clean_host] = (now + ttl, list(addresses))
        return addresses

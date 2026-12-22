"""Verification test suite for the DePik DPI bypass engine.

Covers:
1. TLS ClientHello parsing and exact SNI byte-offset extraction.
2. TLS record splitting inside the SNI field with exact byte reassembly.
3. TCP fragmentation guaranteeing chunk size cap and SNI split.
4. Combined (TLS record + TCP) fragmentation mode.
5. Plain HTTP Host header splitting (with and without port).
6. RFC 8484 DoH DNS wire-format encoding, compression parsing, and cache.
7. EngineConfig validation.
8. End-to-end asyncio loopback proxy tests (HTTPS CONNECT + plain HTTP).
"""

from __future__ import annotations

import asyncio
import socket
import struct
import sys
import unittest
from pathlib import Path
from typing import List

# Allow running directly from depik/ or repo root.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import BypassMethod, EngineConfig  # noqa: E402
from engine.doh import (  # noqa: E402
    DNS_TYPE_A,
    DNS_TYPE_AAAA,
    DoHError,
    DoHResolver,
    build_dns_query,
    is_ip_literal,
    order_ipv4_first,
    parse_dns_response,
    parse_http_response,
    read_http_response_stream,
)
from engine.proxy import (  # noqa: E402
    DePikProxyServer,
    parse_connect_target,
    rewrite_http_proxy_request,
)
from engine.tls_fragment import (  # noqa: E402
    TLS_CONTENT_TYPE_HANDSHAKE,
    extract_http_host_span,
    find_sni_info,
    fragment_http_request,
    fragment_tls_client_hello,
    split_bytes_into_chunks,
    split_tls_record,
)


def build_synthetic_client_hello(
    hostname: str | None = "example.com",
    record_version: bytes = b"\x03\x01",
    include_extra_extensions: bool = True,
) -> bytes:
    """Build a spec-compliant synthetic TLS ClientHello record for testing."""
    client_version = b"\x03\x03"
    random_bytes = bytes(range(32))
    session_id = b"\xaa\xbb\xcc\xdd"
    cipher_suites = b"\x13\x01\x13\x02\xc0\x2f\xc0\x30"
    compression = b"\x00"

    extensions = bytearray()
    if include_extra_extensions:
        # supported_versions dummy extension (0x002b)
        sv_payload = b"\x04\x03\x04\x03\x03"
        extensions += struct.pack("!HH", 0x002B, len(sv_payload)) + sv_payload

    if hostname is not None:
        host_bytes = hostname.encode("ascii")
        sni_entry = b"\x00" + struct.pack("!H", len(host_bytes)) + host_bytes
        sni_payload = struct.pack("!H", len(sni_entry)) + sni_entry
        extensions += struct.pack("!HH", 0x0000, len(sni_payload)) + sni_payload

    if include_extra_extensions:
        # ec_point_formats dummy extension (0x000b)
        epf_payload = b"\x01\x00"
        extensions += struct.pack("!HH", 0x000B, len(epf_payload)) + epf_payload

    body = (
        client_version
        + random_bytes
        + bytes([len(session_id)])
        + session_id
        + struct.pack("!H", len(cipher_suites))
        + cipher_suites
        + bytes([len(compression)])
        + compression
        + struct.pack("!H", len(extensions))
        + bytes(extensions)
    )

    handshake = b"\x01" + len(body).to_bytes(3, "big") + body
    record = (
        bytes([TLS_CONTENT_TYPE_HANDSHAKE])
        + record_version
        + struct.pack("!H", len(handshake))
        + handshake
    )
    return record


def parse_tls_records(stream: bytes) -> List[tuple[int, bytes, bytes]]:
    """Parse sequential TLS records from a reassembled byte stream."""
    records = []
    pos = 0
    while pos < len(stream):
        if pos + 5 > len(stream):
            raise AssertionError("Truncated TLS record header")
        ctype = stream[pos]
        ver = stream[pos + 1 : pos + 3]
        length = struct.unpack("!H", stream[pos + 3 : pos + 5])[0]
        end = pos + 5 + length
        if end > len(stream):
            raise AssertionError("Truncated TLS record payload")
        records.append((ctype, ver, stream[pos + 5 : end]))
        pos = end
    return records


def build_mock_dns_response(
    tx_id: int,
    qname_labels: List[bytes],
    ipv4: str = "93.184.216.34",
    ttl: int = 120,
    rcode: int = 0,
) -> bytes:
    """Build a valid DNS A response using a compression pointer (0xC00C)."""
    flags = 0x8180 | (rcode & 0x0F)
    header = struct.pack("!HHHHHH", tx_id, flags, 1, 1 if rcode == 0 else 0, 0, 0)
    qname = b"".join(bytes([len(lbl)]) + lbl for lbl in qname_labels) + b"\x00"
    question = qname + struct.pack("!HH", DNS_TYPE_A, 1)
    if rcode != 0:
        return header + question
    ip_bytes = bytes(int(p) for p in ipv4.split("."))
    answer = b"\xc0\x0c" + struct.pack("!HHIH", DNS_TYPE_A, 1, ttl, 4) + ip_bytes
    return header + question + answer


class TestConfigValidation(unittest.TestCase):
    def test_default_config_is_valid(self) -> None:
        cfg = EngineConfig()
        cfg.validate()
        self.assertEqual(cfg.host, "127.0.0.1")
        self.assertEqual(cfg.method, BypassMethod.BOTH)
        self.assertEqual(cfg.doh_url, "https://cloudflare-dns.com/dns-query")
        self.assertTrue(cfg.split_http_host)

    def test_invalid_port_rejected(self) -> None:
        with self.assertRaises(ValueError):
            EngineConfig(port=70000).validate()

    def test_non_https_doh_rejected(self) -> None:
        with self.assertRaises(ValueError):
            EngineConfig(doh_url="http://cloudflare-dns.com/dns-query").validate()

    def test_invalid_chunk_size_rejected(self) -> None:
        with self.assertRaises(ValueError):
            EngineConfig(chunk_size=0).validate()

    def test_invalid_delay_rejected(self) -> None:
        with self.assertRaises(ValueError):
            EngineConfig(chunk_delay_ms=1000).validate()


class TestClientHelloFragmentation(unittest.TestCase):
    def test_find_sni_info_accurate_offsets(self) -> None:
        host = "test.ornek-alan.com"
        hello = build_synthetic_client_hello(host)
        info = find_sni_info(hello)
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.hostname, host)
        self.assertEqual(hello[info.name_start : info.name_end], host.encode("ascii"))
        self.assertEqual(info.record_version, b"\x03\x01")

    def test_find_sni_info_without_sni_returns_none(self) -> None:
        hello = build_synthetic_client_hello(hostname=None)
        self.assertIsNone(find_sni_info(hello))

    def test_find_sni_info_truncated_or_non_tls(self) -> None:
        hello = build_synthetic_client_hello("example.com")
        self.assertIsNone(find_sni_info(hello[:20]))
        self.assertIsNone(find_sni_info(b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n"))

    def test_tls_record_split_splits_sni_and_reassembles_exactly(self) -> None:
        host = "subdomain.example.org"
        hello = build_synthetic_client_hello(host)
        records_raw = split_tls_record(hello)

        self.assertEqual(len(records_raw), 2)
        for raw_rec in records_raw:
            self.assertNotIn(host.encode("ascii"), raw_rec)

        parsed = parse_tls_records(b"".join(records_raw))
        self.assertEqual(len(parsed), 2)
        for ctype, ver, _payload in parsed:
            self.assertEqual(ctype, TLS_CONTENT_TYPE_HANDSHAKE)
            self.assertEqual(ver, b"\x03\x01")

        reassembled_handshake = b"".join(p for _, _, p in parsed)
        self.assertEqual(reassembled_handshake, hello[5:])

    def test_tls_record_split_preserves_trailing_bytes(self) -> None:
        hello = build_synthetic_client_hello("example.com")
        trailing = b"\x14\x03\x03\x00\x01\x01"
        parts = split_tls_record(hello + trailing)
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[-1], trailing)

    def test_tcp_fragmentation_always_splits_sni_even_with_large_chunk_size(self) -> None:
        host = "blocked-domain.example"
        hello = build_synthetic_client_hello(host)
        chunks = fragment_tls_client_hello(hello, BypassMethod.TCP, chunk_size=200)

        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(b"".join(chunks), hello)
        for chunk in chunks:
            self.assertNotIn(host.encode("ascii"), chunk)

    def test_tcp_fragmentation_respects_small_chunk_size(self) -> None:
        host = "example.com"
        hello = build_synthetic_client_hello(host)
        chunks = fragment_tls_client_hello(hello, BypassMethod.TCP, chunk_size=12)

        self.assertEqual(b"".join(chunks), hello)
        self.assertTrue(all(len(c) <= 12 for c in chunks))
        self.assertTrue(all(host.encode("ascii") not in c for c in chunks))

    def test_both_method_splits_tls_records_and_tcp_chunks(self) -> None:
        host = "secure.sample-site.net"
        hello = build_synthetic_client_hello(host)
        chunks = fragment_tls_client_hello(hello, BypassMethod.BOTH, chunk_size=16)

        self.assertTrue(all(len(c) <= 16 for c in chunks))
        self.assertTrue(all(host.encode("ascii") not in c for c in chunks))

        raw_stream = b"".join(chunks)
        parsed = parse_tls_records(raw_stream)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(b"".join(p for _, _, p in parsed), hello[5:])

    def test_split_bytes_into_chunks_edge_cases(self) -> None:
        self.assertEqual(split_bytes_into_chunks(b"", 8), [])
        self.assertEqual(
            split_bytes_into_chunks(b"abcdefghij", 4, forced_split_at=3),
            [b"abc", b"defg", b"hij"],
        )


class TestHttpHostSplitting(unittest.TestCase):
    def test_extract_host_span_with_and_without_port(self) -> None:
        req1 = b"GET / HTTP/1.1\r\nHost: example.com\r\nConnection: close\r\n\r\n"
        s1, e1 = extract_http_host_span(req1)  # type: ignore[misc]
        self.assertEqual(req1[s1:e1], b"example.com")

        req2 = b"GET / HTTP/1.1\r\nhost: sub.example.com:8080\r\n\r\n"
        s2, e2 = extract_http_host_span(req2)  # type: ignore[misc]
        self.assertEqual(req2[s2:e2], b"sub.example.com")

    def test_fragment_http_request_splits_host_value(self) -> None:
        host = "plain-http-example.com"
        req = f"GET /index.html HTTP/1.1\r\nHost: {host}\r\nUser-Agent: Test\r\n\r\n".encode(
            "ascii"
        )
        chunks = fragment_http_request(req, chunk_size=128, split_host=True)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(b"".join(chunks), req)
        self.assertTrue(all(host.encode("ascii") not in c for c in chunks))

    def test_rewrite_http_proxy_request(self) -> None:
        raw = (
            b"GET http://example.com:8081/test?a=1 HTTP/1.1\r\n"
            b"Host: example.com:8081\r\n"
            b"Proxy-Connection: keep-alive\r\n"
            b"User-Agent: DePikTest\r\n\r\n"
        )
        host, port, rebuilt = rewrite_http_proxy_request(raw)
        self.assertEqual(host, "example.com")
        self.assertEqual(port, 8081)
        self.assertTrue(rebuilt.startswith(b"GET /test?a=1 HTTP/1.1\r\n"))
        self.assertNotIn(b"Proxy-Connection", rebuilt)
        self.assertIn(b"User-Agent: DePikTest", rebuilt)

    def test_parse_connect_target(self) -> None:
        self.assertEqual(parse_connect_target("example.com:443"), ("example.com", 443))
        self.assertEqual(parse_connect_target("[::1]:8443"), ("::1", 8443))
        self.assertEqual(parse_connect_target("example.com"), ("example.com", 443))


class TestDoHCodec(unittest.TestCase):
    def test_ip_literal_detection(self) -> None:
        self.assertTrue(is_ip_literal("127.0.0.1"))
        self.assertTrue(is_ip_literal("::1"))
        self.assertTrue(is_ip_literal("[::1]"))
        self.assertFalse(is_ip_literal("example.com"))

    def test_build_and_parse_dns_wire_messages(self) -> None:
        query = build_dns_query("example.com", qtype=DNS_TYPE_A, tx_id=0x1234)
        self.assertEqual(struct.unpack("!H", query[:2])[0], 0x1234)
        self.assertIn(b"\x07example\x03com\x00", query)

        response = build_mock_dns_response(
            0x1234, [b"example", b"com"], ipv4="93.184.216.34", ttl=180
        )
        ips, ttl = parse_dns_response(response)
        self.assertEqual(ips, ["93.184.216.34"])
        self.assertEqual(ttl, 180)

    def test_parse_dns_error_rcode(self) -> None:
        response = build_mock_dns_response(0x1234, [b"missing", b"invalid"], rcode=3)
        with self.assertRaises(DoHError):
            parse_dns_response(response)

    def test_parse_chunked_http_response(self) -> None:
        raw_http = (
            b"HTTP/1.1 200 OK\r\n"
            b"Transfer-Encoding: chunked\r\n"
            b"Content-Type: application/dns-message\r\n\r\n"
            b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n"
        )
        code, body = parse_http_response(raw_http)
        self.assertEqual(code, 200)
        self.assertEqual(body, b"hello world")

    def test_build_aaaa_query(self) -> None:
        query = build_dns_query("example.com", qtype=DNS_TYPE_AAAA, tx_id=0x0042)
        self.assertEqual(struct.unpack("!HH", query[-4:]), (DNS_TYPE_AAAA, 1))

    def test_resolver_skips_network_for_ip_literal(self) -> None:
        resolver = DoHResolver("https://cloudflare-dns.com/dns-query")
        ips = asyncio.run(resolver.resolve("127.0.0.1"))
        self.assertEqual(ips, ["127.0.0.1"])

    def test_order_ipv4_first_and_dedupe(self) -> None:
        ordered = order_ipv4_first(["2001:db8::1", "1.1.1.1", "1.1.1.1", "8.8.8.8"])
        self.assertEqual(ordered, ["1.1.1.1", "8.8.8.8", "2001:db8::1"])


class TestDoHResilienceAndLoopGuard(unittest.IsolatedAsyncioTestCase):
    async def test_read_http_response_stream_does_not_wait_for_eof(self) -> None:
        reader = asyncio.StreamReader()
        reader.feed_data(
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Length: 4\r\n"
            b"Content-Type: application/dns-message\r\n\r\n"
            b"ABCD"
        )
        # Deliberately do NOT call reader.feed_eof().
        status, body = await asyncio.wait_for(
            read_http_response_stream(reader, timeout=1.0),
            timeout=1.0,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"ABCD")

    async def test_doh_falls_back_to_system_dns_with_cooldown(self) -> None:
        logs: List[tuple[str, str]] = []
        resolver = DoHResolver(
            "https://cloudflare-dns.com/dns-query",
            log_callback=lambda lvl, msg: logs.append((lvl, msg)),
            allow_system_fallback=True,
            enable_fallback_providers=False,
        )
        calls = {"doh": 0, "sys": 0}

        async def failing_doh(_endpoint, _host, _qtype):
            calls["doh"] += 1
            raise DoHError("timeout")

        async def fake_sys_dns(_host):
            calls["sys"] += 1
            return ["93.184.216.34"]

        resolver._query_endpoint = failing_doh  # type: ignore[method-assign]
        resolver._resolve_via_system_dns = fake_sys_dns  # type: ignore[method-assign]

        ips1 = await resolver.resolve("first.example")
        ips2 = await resolver.resolve("second.example")
        self.assertEqual(ips1, ["93.184.216.34"])
        self.assertEqual(ips2, ["93.184.216.34"])
        # Cooldown prevents stalling on the broken DoH endpoint on the second query.
        self.assertEqual(calls["doh"], 1)
        self.assertEqual(calls["sys"], 2)
        self.assertTrue(any("sistem DNS" in msg for _, msg in logs))

    async def test_doh_strict_mode_raises_without_system_fallback(self) -> None:
        resolver = DoHResolver(
            "https://cloudflare-dns.com/dns-query",
            allow_system_fallback=False,
            enable_fallback_providers=False,
        )

        async def failing_doh(_endpoint, _host, _qtype):
            raise DoHError("blocked")

        resolver._query_endpoint = failing_doh  # type: ignore[method-assign]
        with self.assertRaises(DoHError):
            await resolver.resolve("blocked.example")

    async def test_proxy_rejects_self_loop_with_403(self) -> None:
        cfg = EngineConfig(host="127.0.0.1", port=_find_free_port(), chunk_delay_ms=0)
        proxy = DePikProxyServer(cfg)
        await proxy.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            writer.write(
                f"CONNECT 127.0.0.1:{proxy.bound_port} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{proxy.bound_port}\r\n\r\n".encode("ascii")
            )
            await writer.drain()
            resp = await asyncio.wait_for(reader.read(), timeout=2.0)
            self.assertIn(b"403 Forbidden", resp)
            writer.close()
            await writer.wait_closed()
        finally:
            await proxy.stop()

    async def test_proxy_502_includes_diagnostic_body(self) -> None:
        cfg = EngineConfig(
            host="127.0.0.1",
            port=_find_free_port(),
            connect_timeout=2.0,
            chunk_delay_ms=0,
        )
        resolver = DoHResolver(
            "https://cloudflare-dns.com/dns-query",
            allow_system_fallback=False,
            enable_fallback_providers=False,
        )

        async def failing_resolve(_host: str):
            raise DoHError("ornek DoH hatasi")

        resolver.resolve = failing_resolve  # type: ignore[method-assign]
        proxy = DePikProxyServer(cfg, resolver=resolver)
        await proxy.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            writer.write(
                b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n"
            )
            await writer.drain()
            resp = await asyncio.wait_for(reader.read(), timeout=2.0)
            self.assertIn(b"502 Bad Gateway", resp)
            self.assertIn(b"ornek DoH hatasi", resp)
            writer.close()
            await writer.wait_closed()
        finally:
            await proxy.stop()


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestProxyLoopbackEndToEnd(unittest.IsolatedAsyncioTestCase):
    async def test_connect_tunnel_fragments_client_hello_and_echoes(self) -> None:
        received_reads: List[bytes] = []
        server_done = asyncio.Event()
        host = "loopback-test.example.com"
        original_hello = build_synthetic_client_hello(host)

        async def mock_origin(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            total = 0
            target_len = len(original_hello) + 5  # 2 TLS records add +5 header bytes
            while total < target_len:
                chunk = await asyncio.wait_for(reader.read(4096), timeout=2.0)
                if not chunk:
                    break
                received_reads.append(chunk)
                total += len(chunk)
            writer.write(b"SERVER_OK")
            await writer.drain()
            writer.close()
            await writer.wait_closed()
            server_done.set()

        origin_server = await asyncio.start_server(mock_origin, "127.0.0.1", 0)
        origin_port = origin_server.sockets[0].getsockname()[1]

        logs: List[tuple[str, str]] = []
        cfg = EngineConfig(
            host="127.0.0.1",
            port=_find_free_port(),
            method=BypassMethod.BOTH,
            chunk_size=16,
            chunk_delay_ms=5,
        )
        proxy = DePikProxyServer(cfg, log_callback=lambda lvl, msg: logs.append((lvl, msg)))
        await proxy.start()

        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            connect_req = (
                f"CONNECT 127.0.0.1:{origin_port} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{origin_port}\r\n\r\n"
            ).encode("ascii")
            writer.write(connect_req)
            await writer.drain()

            status_resp = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=2.0)
            self.assertIn(b"200 Connection Established", status_resp)

            writer.write(original_hello)
            await writer.drain()

            reply = await asyncio.wait_for(reader.read(1024), timeout=2.0)
            self.assertEqual(reply, b"SERVER_OK")
            await asyncio.wait_for(server_done.wait(), timeout=2.0)

            writer.close()
            await writer.wait_closed()
        finally:
            await proxy.stop()
            origin_server.close()
            await origin_server.wait_closed()

        # Verify fragmentation actually happened on the wire.
        self.assertGreaterEqual(len(received_reads), 2)
        for chunk in received_reads:
            self.assertNotIn(host.encode("ascii"), chunk)

        reassembled = b"".join(received_reads)
        parsed_records = parse_tls_records(reassembled)
        self.assertEqual(len(parsed_records), 2)
        self.assertEqual(
            b"".join(payload for _, _, payload in parsed_records),
            original_hello[5:],
        )
        self.assertFalse(proxy.is_running)
        self.assertTrue(len(logs) >= 2)

    async def test_plain_http_proxy_splits_host_header(self) -> None:
        received_reads: List[bytes] = []

        async def mock_http_origin(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                chunk = await asyncio.wait_for(reader.read(4096), timeout=2.0)
                if not chunk:
                    break
                received_reads.append(chunk)
                buf.extend(chunk)
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"
            )
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        origin_server = await asyncio.start_server(mock_http_origin, "127.0.0.1", 0)
        origin_port = origin_server.sockets[0].getsockname()[1]

        cfg = EngineConfig(
            host="127.0.0.1",
            port=_find_free_port(),
            method=BypassMethod.BOTH,
            chunk_size=64,
            chunk_delay_ms=5,
            split_http_host=True,
        )
        proxy = DePikProxyServer(cfg)
        await proxy.start()

        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            raw_req = (
                f"GET http://127.0.0.1:{origin_port}/hello HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{origin_port}\r\n"
                "Proxy-Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(raw_req)
            await writer.drain()

            resp = await asyncio.wait_for(reader.read(), timeout=2.0)
            self.assertIn(b"200 OK", resp)
            self.assertTrue(resp.endswith(b"\r\n\r\nOK"))

            writer.close()
            await writer.wait_closed()
        finally:
            await proxy.stop()
            origin_server.close()
            await origin_server.wait_closed()

        combined = b"".join(received_reads)
        self.assertTrue(combined.startswith(b"GET /hello HTTP/1.1\r\n"))
        self.assertNotIn(b"Proxy-Connection", combined)
        self.assertGreaterEqual(len(received_reads), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

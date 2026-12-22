"""TLS ClientHello SNI parser, TLS record splitter, TCP chunker, and HTTP Host splitter.

All operations work purely on raw protocol framing without decrypting TLS
payloads, installing certificates, or persisting traffic data.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import List, Optional, Tuple

from .config import BypassMethod


TLS_CONTENT_TYPE_HANDSHAKE = 0x16
TLS_HANDSHAKE_CLIENT_HELLO = 0x01
TLS_EXT_SERVER_NAME = 0x0000
TLS_SNI_TYPE_HOST_NAME = 0x00
TLS_RECORD_HEADER_LEN = 5
TLS_MAX_RECORD_PAYLOAD = 16384

HTTP_METHODS = (
    b"GET ",
    b"POST ",
    b"HEAD ",
    b"PUT ",
    b"DELETE ",
    b"OPTIONS ",
    b"PATCH ",
)


@dataclass(frozen=True)
class SNIInfo:
    """Byte offsets of the SNI hostname inside a complete TLS record buffer."""

    hostname: str
    name_start: int  # Absolute index in record buffer where hostname bytes begin
    name_end: int  # Absolute exclusive index where hostname bytes end
    record_version: bytes  # 2-byte legacy TLS record version (e.g. b"\\x03\\x01")
    record_length: int  # Declared payload length in the outer TLS record header


def is_tls_client_hello_header(data: bytes) -> bool:
    """Return True if data starts with a TLS Handshake record header."""
    if len(data) < TLS_RECORD_HEADER_LEN:
        return False
    return (
        data[0] == TLS_CONTENT_TYPE_HANDSHAKE
        and data[1] == 0x03
        and data[2] in (0x00, 0x01, 0x02, 0x03, 0x04)
    )


def expected_tls_record_total_length(data: bytes) -> Optional[int]:
    """Return total byte length of the first TLS record if header is complete."""
    if not is_tls_client_hello_header(data):
        return None
    payload_len = struct.unpack("!H", data[3:5])[0]
    if payload_len == 0 or payload_len > TLS_MAX_RECORD_PAYLOAD + 2048:
        return None
    return TLS_RECORD_HEADER_LEN + payload_len


def find_sni_info(data: bytes) -> Optional[SNIInfo]:
    """Parse a TLS ClientHello record and locate the SNI hostname offsets.

    Returns None if data is not a complete, valid ClientHello record or does
    not contain a host_name SNI extension.
    """
    if not is_tls_client_hello_header(data):
        return None

    record_version = data[1:3]
    record_len = struct.unpack("!H", data[3:5])[0]
    record_end = TLS_RECORD_HEADER_LEN + record_len
    if record_len < 4 or len(data) < record_end:
        return None

    # Handshake header inside the TLS record payload.
    offset = TLS_RECORD_HEADER_LEN
    if data[offset] != TLS_HANDSHAKE_CLIENT_HELLO:
        return None
    hs_len = int.from_bytes(data[offset + 1 : offset + 4], "big")
    offset += 4
    hs_end = offset + hs_len
    if hs_end > record_end:
        return None

    # ClientHello fixed fields: legacy_version (2) + random (32).
    if offset + 34 > hs_end:
        return None
    offset += 34

    # legacy_session_id: 1-byte length + bytes.
    if offset + 1 > hs_end:
        return None
    session_id_len = data[offset]
    offset += 1 + session_id_len
    if offset > hs_end:
        return None

    # cipher_suites: 2-byte length + bytes.
    if offset + 2 > hs_end:
        return None
    cipher_suites_len = struct.unpack("!H", data[offset : offset + 2])[0]
    offset += 2 + cipher_suites_len
    if offset > hs_end:
        return None

    # legacy_compression_methods: 1-byte length + bytes.
    if offset + 1 > hs_end:
        return None
    compression_len = data[offset]
    offset += 1 + compression_len
    if offset > hs_end:
        return None

    # Extensions block (optional in older TLS, standard in TLS 1.2/1.3).
    if offset == hs_end:
        return None
    if offset + 2 > hs_end:
        return None
    extensions_len = struct.unpack("!H", data[offset : offset + 2])[0]
    offset += 2
    ext_block_end = min(offset + extensions_len, hs_end)

    while offset + 4 <= ext_block_end:
        ext_type, ext_len = struct.unpack("!HH", data[offset : offset + 4])
        offset += 4
        ext_end = offset + ext_len
        if ext_end > ext_block_end:
            return None

        if ext_type == TLS_EXT_SERVER_NAME:
            if ext_len < 2:
                return None
            sni_list_len = struct.unpack("!H", data[offset : offset + 2])[0]
            sni_pos = offset + 2
            sni_end = min(sni_pos + sni_list_len, ext_end)

            while sni_pos + 3 <= sni_end:
                name_type = data[sni_pos]
                name_len = struct.unpack("!H", data[sni_pos + 1 : sni_pos + 3])[0]
                name_start = sni_pos + 3
                name_end = name_start + name_len
                if name_end > sni_end:
                    return None
                if name_type == TLS_SNI_TYPE_HOST_NAME and name_len > 0:
                    try:
                        hostname = data[name_start:name_end].decode("ascii")
                    except UnicodeDecodeError:
                        return None
                    return SNIInfo(
                        hostname=hostname,
                        name_start=name_start,
                        name_end=name_end,
                        record_version=record_version,
                        record_length=record_len,
                    )
                sni_pos = name_end
            return None

        offset = ext_end

    return None


def _build_tls_record(version: bytes, payload: bytes) -> bytes:
    """Wrap a handshake payload fragment in a valid TLS record header."""
    return (
        bytes([TLS_CONTENT_TYPE_HANDSHAKE])
        + version
        + struct.pack("!H", len(payload))
        + payload
    )


def split_tls_record(data: bytes, sni_info: Optional[SNIInfo] = None) -> List[bytes]:
    """Split a single TLS ClientHello record into two valid TLS records.

    When SNI info is available, the split point lands right in the middle of
    the SNI hostname so neither TLS record carries the complete domain string.
    Any trailing bytes after the first record are preserved as the final item.
    """
    if sni_info is None:
        sni_info = find_sni_info(data)
    if sni_info is None:
        return [data]

    record_end = TLS_RECORD_HEADER_LEN + sni_info.record_length
    payload = data[TLS_RECORD_HEADER_LEN:record_end]
    trailing = data[record_end:]

    # Choose split point inside the SNI hostname (relative to payload start).
    rel_start = sni_info.name_start - TLS_RECORD_HEADER_LEN
    rel_end = sni_info.name_end - TLS_RECORD_HEADER_LEN
    rel_len = rel_end - rel_start

    if rel_len >= 2:
        split_at = rel_start + (rel_len // 2)
    else:
        split_at = rel_start

    # Ensure both resulting TLS records are non-empty.
    if split_at <= 0 or split_at >= len(payload):
        split_at = max(1, len(payload) // 2)

    part1 = payload[:split_at]
    part2 = payload[split_at:]

    records = [
        _build_tls_record(sni_info.record_version, part1),
        _build_tls_record(sni_info.record_version, part2),
    ]
    if trailing:
        records.append(trailing)
    return records


def split_bytes_into_chunks(
    data: bytes,
    chunk_size: int,
    forced_split_at: Optional[int] = None,
) -> List[bytes]:
    """Split raw bytes into slices of at most chunk_size.

    If forced_split_at is provided (0 < forced_split_at < len(data)), the
    returned chunks are guaranteed to have a boundary exactly at that offset.
    """
    if not data:
        return []
    size = max(1, int(chunk_size))

    if forced_split_at is not None and 0 < forced_split_at < len(data):
        left = split_bytes_into_chunks(data[:forced_split_at], size)
        right = split_bytes_into_chunks(data[forced_split_at:], size)
        return left + right

    return [data[i : i + size] for i in range(0, len(data), size)]


def fragment_tls_client_hello(
    data: bytes,
    method: BypassMethod,
    chunk_size: int,
) -> List[bytes]:
    """Produce the ordered list of byte writes for the first TLS packet.

    - BypassMethod.TLS: Valid TLS record split inside SNI only.
    - BypassMethod.TCP: Raw TCP chunks with a guaranteed boundary inside SNI.
    - BypassMethod.BOTH: First TLS record split inside SNI, then each record
      is further fragmented into TCP chunks of chunk_size.
    """
    if not data:
        return []

    sni_info = find_sni_info(data)

    if method == BypassMethod.TLS:
        return split_tls_record(data, sni_info)

    forced_split: Optional[int] = None
    if sni_info is not None:
        name_len = sni_info.name_end - sni_info.name_start
        forced_split = sni_info.name_start + (name_len // 2 if name_len >= 2 else 0)

    if method == BypassMethod.TCP:
        return split_bytes_into_chunks(data, chunk_size, forced_split_at=forced_split)

    # BypassMethod.BOTH: TLS record split first, then TCP chunk each record.
    tls_records = split_tls_record(data, sni_info)
    chunks: List[bytes] = []
    for record in tls_records:
        chunks.extend(split_bytes_into_chunks(record, chunk_size))
    return chunks


def is_http_request(data: bytes) -> bool:
    """Return True if data appears to start with a plain HTTP request line."""
    return any(data.startswith(prefix) for prefix in HTTP_METHODS)


def extract_http_host_span(data: bytes) -> Optional[Tuple[int, int]]:
    """Return (start, end) byte offsets of the Host header hostname value."""
    header_end = data.find(b"\r\n\r\n")
    search_limit = header_end if header_end != -1 else len(data)
    head = data[:search_limit]
    head_lower = head.lower()

    line_idx = head_lower.find(b"\r\nhost:")
    if line_idx == -1:
        return None

    value_start = line_idx + len(b"\r\nhost:")
    while value_start < search_limit and data[value_start : value_start + 1] in (
        b" ",
        b"\t",
    ):
        value_start += 1

    line_end = head.find(b"\r\n", value_start)
    if line_end == -1:
        line_end = search_limit

    value_end = line_end
    while value_end > value_start and data[value_end - 1 : value_end] in (b" ", b"\t"):
        value_end -= 1

    # Exclude optional :port suffix (skip IPv6 bracketed literals).
    raw_value = data[value_start:value_end]
    if not raw_value.startswith(b"[") and b":" in raw_value:
        value_end = value_start + raw_value.rfind(b":")

    if value_end <= value_start:
        return None
    return (value_start, value_end)


def fragment_http_request(
    data: bytes,
    chunk_size: int,
    split_host: bool = True,
) -> List[bytes]:
    """Fragment a plain HTTP request so the Host header value is split across writes."""
    if not data:
        return []
    if not split_host:
        return [data]

    span = extract_http_host_span(data)
    if span is None:
        return split_bytes_into_chunks(data, chunk_size)

    start, end = span
    length = end - start
    split_at = start + (length // 2 if length >= 2 else 1)
    # Split cleanly into two parts around the Host value, and keep header/body
    # splitting light so HTTP servers receive a fast, fully compliant request.
    return split_bytes_into_chunks(data[:split_at], chunk_size) + split_bytes_into_chunks(
        data[split_at:], chunk_size
    )

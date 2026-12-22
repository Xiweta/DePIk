"""DePik DPI bypass proxy engine package."""

from .config import BypassMethod, EngineConfig, DEFAULT_DOH_URL
from .doh import DoHResolver, DoHError, build_dns_query, parse_dns_response
from .proxy import DePikProxyServer
from .tls_fragment import (
    SNIInfo,
    extract_http_host_span,
    find_sni_info,
    fragment_http_request,
    fragment_tls_client_hello,
    split_bytes_into_chunks,
    split_tls_record,
)

__all__ = [
    "BypassMethod",
    "DEFAULT_DOH_URL",
    "DePikProxyServer",
    "DoHError",
    "DoHResolver",
    "EngineConfig",
    "SNIInfo",
    "build_dns_query",
    "extract_http_host_span",
    "find_sni_info",
    "fragment_http_request",
    "fragment_tls_client_hello",
    "parse_dns_response",
    "split_bytes_into_chunks",
    "split_tls_record",
]

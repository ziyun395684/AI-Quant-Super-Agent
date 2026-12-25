"""Single pinned connection for the host's pre-authorized A02 Flash exchange.

No credentials, request body, DNS lookup, automatic reconnect or proxy handling.
The host repeats its authorization check on this live channel before sending.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import ssl
import time
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit

from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASES, FLASH_BASIS, FLASH_ENDPOINT, FLASH_MODELS
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_protocol import VERIFICATION_TOKENS


def _require(ok: bool) -> None:
    if not ok:
        raise CallRejected("unapproved A02 channel")


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("A02 connection deadline reached")
    return remaining


def _dial(
    peer: str, port: int, deadline: float, context: ssl.SSLContext | None, host: str
) -> socket.socket:
    """Use only one numeric address and one deadline for TCP and the TLS handshake."""
    address = ipaddress.ip_address(peer)
    _require(str(address) == peer)
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(_remaining(deadline))
        sock.connect((peer, port))
        _require(sock.getpeername()[:2] == (peer, port))
        if context is not None:
            _require(context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname)
            sock.settimeout(_remaining(deadline))
            sock = context.wrap_socket(sock, server_hostname=host)
            _require(sock.selected_alpn_protocol() in (None, "http/1.1"))
        sock.settimeout(_remaining(deadline))
        return sock
    except BaseException:
        sock.close()
        raise


def _tls_context() -> ssl.SSLContext:
    _require(
        not any(name in os.environ for name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE"))
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.hostname_checks_common_name = False
    context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    context.set_alpn_protocols(["http/1.1"])
    return context


def _public(peer: str) -> bool:
    address = ipaddress.ip_address(peer)
    if not address.is_global or address.is_multicast or address.is_reserved:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        # Restrict to unscoped global unicast; exclude mapped and tunnel addresses.
        return (
            address in ipaddress.IPv6Network("2000::/3")
            and address.scope_id is None
            and address.sixtofour is None
            and address.teredo is None
        )
    return True


def open_channel(target: ProbeTarget, timeout: float) -> HTTPConnection:
    """Connect to exactly the registered peer. The caller owns the returned connection."""
    channel = None
    try:
        _require(
            type(target) is ProbeTarget
            and type(target.timeout) in (float, int)
            and type(timeout) in (float, int)
            and 0 < timeout <= target.timeout <= 300
            and type(target.base_url) is str
            and type(target.peer) is str
            and type(target.revision) is int
            and target.revision > 0
            and type(target.output_limit) is int
            and type(target.functional) is bool
            and (
                not target.functional
                or (target.source == "CONTROLLED_HOST" and target.basis == USAGE_BASIS)
            )
            and 1 <= target.output_limit <= (VERIFICATION_TOKENS if target.functional else 256)
            and type(target.key_generation) is str
            and re.fullmatch("[0-9a-f]{64}", target.key_generation) is not None
            and target.provider == "deepseek"
            and target.model in FLASH_MODELS
            and target.endpoint == FLASH_ENDPOINT
            and target.basis in (FLASH_BASIS, USAGE_BASIS)
            and type(target.flash_rates) is FlashRates
            and target.quote == target.flash_rates.quote()
        )
        deadline = time.monotonic() + timeout
        url = urlsplit(target.base_url)
        relay = os.getenv("AQS_T12_RELAY")
        if relay is not None:
            from poc.model_gateway.x02_relay import MODE, PinnedTLS

            _require(
                relay == MODE
                and target.source == "CONTROLLED_HOST"
                and target.basis == USAGE_BASIS
                and target.timeout <= 30
            )
        if target.source == "TEST_TRANSPORT":
            port = url.port
            _require(
                offline()
                and target.peer == "127.0.0.1"
                and port is not None
                and port > 0
                and target.base_url in (f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/v1")
            )
            context = None
            channel = HTTPConnection(target.peer, port, timeout=timeout)
        else:
            _require(
                target.source == "CONTROLLED_HOST"
                and os.getenv("AQS_PROFILE") == "CONTROLLED_HOST"
                and "LAB_OFFLINE" not in os.environ
                and "AQS_V33_LAB_HOST" not in os.environ
                and target.base_url in FLASH_BASES
                and _public(target.peer)
            )
            context = _tls_context()
            channel = HTTPSConnection(url.hostname, 443, timeout=timeout, context=context)
        channel.auto_open = False
        if relay is not None:
            channel.sock = PinnedTLS(context, target.peer, deadline)
        else:
            channel.sock = _dial(target.peer, channel.port, deadline, context, channel.host)
        target.verify_channel(channel)
        return channel
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError):
        if channel is not None:
            channel.close()
        raise CallRejected("A02 channel unavailable or not permitted") from None

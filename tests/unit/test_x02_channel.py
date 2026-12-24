"""X-02: all sockets belong to local fixtures. No external DNS or provider calls."""

import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from poc.model_gateway import x02_channel
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASIS, FLASH_ENDPOINT
from poc.model_gateway.x02_host import ProbeTarget
from poc.model_gateway.x02_protocol import build_request
from poc.model_gateway.x02_provider import send_once

LOOP = "127.0.0.1"
NAME = "synthetic.invalid"
RATES = FlashRates("synthetic", 1, 2, 4)
TEMPLATE = ProbeTarget(
    "deepseek",
    "https://api.deepseek.com/v1",
    "deepseek-flash",
    1,
    "0" * 64,
    2.0,
    256,
    "8.8.8.8",
    FLASH_ENDPOINT,
    FLASH_BASIS,
    RATES.quote(),
    "CONTROLLED_HOST",
    RATES,
)


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.setenv("LAB_OFFLINE", "1")
    for name in ("AQS_V33_LAB_HOST", "SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE"):
        monkeypatch.delenv(name, raising=False)
    original = socket.socket.connect
    allowed = []

    def connect(sock, address):
        assert allowed and address == allowed.pop(), "no connection allowed"
        return original(sock, address)

    def denied(*args, **kwargs):
        pytest.fail("no resolution, proxy or automatic connection allowed")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    return allowed


@pytest.fixture
def listener(guard):
    with socket.socket() as server:
        server.bind((LOOP, 0))
        server.listen(1)
        server.settimeout(3)
        guard.append(server.getsockname())
        yield server


def local(port):
    return replace(
        TEMPLATE, base_url=f"http://{LOOP}:{port}/v1", source="TEST_TRANSPORT", peer=LOOP
    )


def test_local_pinned_exclusive(listener, guard, monkeypatch):
    target = local(listener.getsockname()[1])
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid")
    with closing(x02_channel.open_channel(target, 2)) as channel, listener.accept()[0] as remote:
        assert not guard and type(channel) is HTTPConnection and not channel.auto_open
        assert target.verify_channel(channel) == "/v1/chat/completions"
        assert channel.sock.getsockname() == remote.getpeername()
        assert 0 < channel.sock.gettimeout() <= 2
        assert not channel._tunnel_host
    assert channel.sock is None


@pytest.mark.parametrize("redirect", [True, False])
def test_preconnected_single_exchange(listener, redirect):
    target = local(listener.getsockname()[1])
    payload = build_request(target.model, target.output_limit)

    def receive():
        with listener.accept()[0] as sock, sock.makefile("rb") as incoming:
            sock.settimeout(2)
            header = b""
            while not header.endswith(b"\r\n\r\n"):
                line = incoming.readline(1024)
                assert line and len(header) < 4096
                header += line
            body = incoming.read(len(payload))
            status = (
                b"307 Temporary Redirect\r\nLocation: http://other.invalid/"
                if redirect
                else b"200 OK"
            )
            sock.sendall(
                b"HTTP/1.1 "
                + status
                + b"\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}"
            )
            return header, body

    with closing(x02_channel.open_channel(target, 2)) as conn, ThreadPoolExecutor(1) as pool:
        response = pool.submit(receive)
        path = target.verify_channel(conn)
        if redirect:
            with pytest.raises(CallRejected):
                send_once(conn, path, payload, None, 2)
        else:
            assert send_once(conn, path, payload, None, 2) == b"{}"
        assert conn.sock is None
        with pytest.raises(CallRejected):
            send_once(conn, path, payload, None, 2)
        header, body = response.result(timeout=3)
        assert header.startswith(b"POST /v1/chat/completions HTTP/1.1\r\n")
        assert body == payload and b"Authorization" not in header


@pytest.mark.parametrize("limit", [0, -1, True, 2.1, float("inf"), float("nan"), "1"])
def test_timeout_rejected_before_connect(limit):
    with pytest.raises(CallRejected):
        x02_channel.open_channel(local(5000), limit)


@pytest.mark.parametrize(
    "change",
    [
        {"source": "CONTROLLED_HOST"},
        {"source": "other"},
        {"peer": "127.0.0.2"},
        {"base_url": "http://localhost:5000/v1"},
        {"base_url": "http://127.0.0.1/v1"},
        {"base_url": "http://127.0.0.1:0/v1"},
        {"base_url": "http://127.0.0.1:65536/v1"},
        {"base_url": "https://127.0.0.1:5000/v1"},
        {"base_url": "http://user@127.0.0.1:5000/v1"},
        {"base_url": "http://127.0.0.1:5000/v1?x"},
        {"base_url": "http://127.0.0.1:5000/v2"},
    ],
)
def test_local_only_explicit_approved_address(change):
    with pytest.raises(CallRejected):
        x02_channel.open_channel(replace(local(5000), **change), 1)


@pytest.mark.parametrize(
    "name,value",
    [("AQS_PROFILE", "CONTROLLED_HOST"), ("LAB_OFFLINE", "0"), ("AQS_V33_LAB_HOST", "set")],
)
def test_lab_only(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(CallRejected):
        x02_channel.open_channel(local(5000), 1)


@pytest.mark.parametrize(
    "change",
    [
        {"base_url": "https://example.invalid/v1"},
        {"base_url": "https://api.deepseek.com:444/v1"},
        {"base_url": "http://api.deepseek.com/v1"},
        {"provider": "custom"},
        {"model": "other"},
        {"endpoint": "unregistered"},
        {"basis": "other"},
        {"flash_rates": None},
        {"quote": FlashRates("other", 1, 2, 4).quote()},
        *(
            {"peer": peer}
            for peer in [
                "localhost",
                LOOP,
                "169.254.0.2",
                "10.1.2.3",
                "0.0.0.0",
                "224.1.1.1",
                "::1",
                "::ffff:8.8.8.8",
                "64:ff9b::ffff:7f00:1",
                "2606:4700:4700::1111%2",
            ]
        ),
    ],
)
def test_controlled_requires_registered_public_destination(monkeypatch, change):
    monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    monkeypatch.delenv("LAB_OFFLINE")
    with pytest.raises(CallRejected):
        x02_channel.open_channel(replace(TEMPLATE, **change), 1)


@pytest.mark.parametrize(
    "name",
    [
        "AQS_PROFILE",
        "LAB_OFFLINE",
        "AQS_V33_LAB_HOST",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "SSLKEYLOGFILE",
    ],
)
def test_conflicting_environment_refused(monkeypatch, name):
    monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    monkeypatch.delenv("LAB_OFFLINE")
    monkeypatch.setenv(name, "conflict")
    with pytest.raises(CallRejected):
        x02_channel.open_channel(TEMPLATE, 1)


def test_postconnect_failure_closes(listener, monkeypatch):
    def reject(*args):
        raise OSError("internal detail")

    monkeypatch.setattr(ProbeTarget, "verify_channel", reject)
    with pytest.raises(CallRejected) as exc:
        x02_channel.open_channel(local(listener.getsockname()[1]), 1)
    assert "internal detail" not in str(exc.value)
    with listener.accept()[0] as peer:
        peer.settimeout(1)
        assert peer.recv(1) == b""


@pytest.mark.parametrize(
    "change",
    [
        {"base_url": 1},
        {"key_generation": None},
        {"revision": 0},
        {"output_limit": 257},
    ],
)
def test_invalid_snapshot_refused_before_dial(monkeypatch, change):
    attempts = []

    def deny(*args):
        attempts.append(True)
        raise OSError

    monkeypatch.setattr(x02_channel, "_dial", deny)
    with pytest.raises(CallRejected):
        x02_channel.open_channel(replace(local(5000), **change), 1)
    assert not attempts


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700:4700::1111"])
def test_controlled_wiring_without_dialing(monkeypatch, address):
    """Check composition at the TCP boundary without connecting to the registered IP."""
    requests = []
    roots = []

    def reject(peer, port, deadline, context, host):
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
        assert not context.hostname_checks_common_name and not context.keylog_filename
        assert 0 < deadline - time.monotonic() <= 2
        requests.append((peer, port, host))
        raise OSError("synthetic failure")

    monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    monkeypatch.setenv("HTTPS_PROXY", "https://proxy.invalid")
    monkeypatch.delenv("LAB_OFFLINE")
    monkeypatch.setattr(x02_channel, "_dial", reject)
    monkeypatch.setattr(
        ssl.SSLContext, "load_default_certs", lambda _, purpose: roots.append(purpose)
    )
    with pytest.raises(CallRejected):
        x02_channel.open_channel(replace(TEMPLATE, peer=address), 2)
    assert requests == [(address, 443, "api.deepseek.com")]
    assert roots == [ssl.Purpose.SERVER_AUTH]


def fixture_cert(tmp_path):
    """Temporary self-signed identity used only by this listener."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, NAME)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=10))
        .serial_number(x509.random_serial_number())
        .public_key(key.public_key())
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(NAME)]), critical=False)
        .sign(key, hashes.SHA256())
    ).public_bytes(serialization.Encoding.PEM)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with TemporaryDirectory(dir=tmp_path) as root:
        pem = Path(root) / "fixture.pem"
        pem.write_bytes(
            cert
            + key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        server.load_cert_chain(pem)
    return server, cert.decode("ascii")


@pytest.mark.parametrize("scenario", ["valid", "wrong_name", "untrusted"])
def test_tls_private_listener_only(listener, tmp_path, scenario):
    server, pem = fixture_cert(tmp_path)
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if scenario != "untrusted":
        client.load_verify_locations(cadata=pem)
    expected = NAME if scenario != "wrong_name" else "other.invalid"
    names = []
    server.sni_callback = lambda _, name, _ctx: names.append(name)

    def accept():
        with listener.accept()[0] as sock:
            sock.settimeout(3)
            try:
                with server.wrap_socket(sock, server_side=True) as stream:
                    return stream.recv(1)
            # Windows can report a reset instead of the TLS alert after the
            # client rejects the certificate. The client must still prove why.
            except (ssl.SSLError, ConnectionResetError):
                return None

    def dial():
        return x02_channel._dial(
            LOOP, listener.getsockname()[1], time.monotonic() + 2, client, expected
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(accept)
        if scenario == "valid":
            with dial() as stream:
                assert isinstance(stream, ssl.SSLSocket)
                assert (
                    stream.server_hostname == NAME
                    and stream.getpeername() == listener.getsockname()
                )
                stream.sendall(b"x")
                # Keep the client open until the peer has read the TLS record.
                assert response.result(timeout=4) == b"x"
        else:
            with pytest.raises(ssl.SSLCertVerificationError):
                dial()
            assert response.result() is None
        assert names == [expected]


def test_tls_handshake_deadline(listener):
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        x02_channel._dial(LOOP, listener.getsockname()[1], started + 0.15, client, NAME)
    assert time.monotonic() - started < 2

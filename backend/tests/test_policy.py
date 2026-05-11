import ssl
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address, ip_network
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pydantic import ValidationError

from opsdesk import outbound
from opsdesk.schemas import CommandInput
from opsdesk.ssh import parse_metrics

LINUX_OUTPUT = """cpu 100 20 30 400 10 0 0 0 0 0
cpu 125 20 35 465 15 0 0 0 0 0
100000
40000
23%
0.44 0.32 0.21 1/150 3000
9123.88 13322.64
"""


def test_linux_metrics() -> None:
    result = parse_metrics(LINUX_OUTPUT)
    assert result.ok
    assert (result.cpu, result.ram, result.disk, result.load, result.uptime) == (
        30.0,
        60.0,
        23.0,
        0.44,
        9123,
    )


@pytest.mark.parametrize(
    "value",
    [
        "file:///etc/passwd",
        "http://user:pass@example.org",
        "https://example.org/#fragment",
        "http://example.org/a b",
        "http://example.org:0",
        "http://[fe80::1%eth0]",
    ],
)
def test_rejects_unsupported_destinations(value: str) -> None:
    with pytest.raises(outbound.OutboundError):
        outbound.parse_url(value)


@pytest.mark.parametrize(
    "address",
    [
        "127.1.2.3",
        "10.0.0.1",
        "169.254.169.254",
        "224.0.0.1",
        "100.64.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "ff02::1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],
)
def test_default_denies_non_public_addresses(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    monkeypatch.setattr(outbound, "config", lambda: SimpleNamespace(http_allowed_networks=[]))
    assert not outbound.address_allowed(address)
    assert outbound.address_allowed("1.1.1.1")


def test_command_requires_one_printable_line() -> None:
    with pytest.raises(ValidationError):
        CommandInput(name="Interrupted", text="uptime\nwhoami")


async def test_outbound_does_not_follow_redirects_or_resend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0
    monkeypatch.setattr(
        outbound,
        "address_allowed",
        lambda address: ip_network("127.0.0.1/32").overlaps(ip_network(address)),
    )

    async def redirect(_: web.Request) -> web.Response:
        return web.Response(status=302, headers={"Location": "/close"})

    async def close(request: web.Request) -> web.Response:
        nonlocal attempts
        attempts += 1
        assert request.transport
        request.transport.abort()
        return web.Response()

    fixture = web.Application()
    fixture.router.add_get("/redirect", redirect)
    fixture.router.add_put("/close", close)
    runner = web.AppRunner(fixture)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        assert (await outbound.request(url + "/redirect", "GET"))[0] == 302
        assert attempts == 0
        with pytest.raises(outbound.OutboundError):
            await outbound.request(url + "/close", "PUT", data=b"fixture")
        assert attempts == 1
    finally:
        await runner.cleanup()


@pytest.fixture
def local_tls(tmp_path: Path) -> tuple[ssl.SSLContext, ssl.SSLContext, datetime]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "OpsDesk test")])
    time = datetime.now(UTC).replace(microsecond=0)
    expiry = time + timedelta(days=7)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(time - timedelta(days=1))
        .not_valid_after(expiry)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), False
        )
        .sign(key, hashes.SHA256())
    )
    certificate_file = tmp_path / "certificate.pem"
    key_file = tmp_path / "key.pem"
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(certificate_file, key_file)
    client = ssl.create_default_context(cafile=str(certificate_file))
    return server, client, expiry


async def test_https_checks_verify_and_read_expiration(
    local_tls: tuple[ssl.SSLContext, ssl.SSLContext, datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, client, expected = local_tls
    monkeypatch.setattr(outbound, "address_allowed", lambda address: address == "127.0.0.1")

    async def health(_: web.Request) -> web.Response:
        return web.Response(status=204)

    app = web.Application()
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=server)
        await site.start()
        url = f"https://127.0.0.1:{runner.addresses[0][1]}/health"
        with pytest.raises(outbound.DestinationBlocked, match="TLS verification failed"):
            await outbound.request(url, "GET", check_tls=True)
        monkeypatch.setattr(outbound, "TLS_CONTEXT", client)
        status, elapsed, expiry = await outbound.request(url, "GET", check_tls=True)
        assert status == 204 and elapsed >= 0 and expiry == expected
    finally:
        await runner.cleanup()

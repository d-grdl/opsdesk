import asyncio
import socket
import ssl
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address
from time import monotonic

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from aiohttp.client_middlewares import ClientHandlerType
from yarl import URL

from opsdesk.config import config

TIMEOUT = 12
TLS_CONTEXT = ssl.create_default_context()


class OutboundError(ValueError):
    pass


class DestinationBlocked(OutboundError):
    pass


def parse_url(value: str) -> URL:
    try:
        url = URL(value)
        if (
            any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
            or url.scheme not in {"http", "https"}
            or not url.raw_host
            or url.user is not None
            or url.password is not None
            or "#" in value
            or not url.port
            or "%" in url.raw_host
            or "\\" in value
        ):
            raise ValueError
    except (ValueError, UnicodeError) as exc:
        raise DestinationBlocked("Use an HTTP(S) URL without credentials or a fragment") from exc
    return url


def address_allowed(value: str) -> bool:
    address: IPv4Address | IPv6Address = ip_address(value)
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_multicast or address.is_unspecified or address.is_link_local:
        return False
    if isinstance(address, IPv6Address) and (
        address.sixtofour or address.teredo or any(address in prefix for prefix in NAT64_PREFIXES)
    ):
        return False
    return address.is_global or any(
        address in network for network in config().http_allowed_networks
    )


# IPv6 translation prefixes can reach IPv4 addresses outside the IPv6 policy.
NAT64_PREFIXES = (IPv6Network("64:ff9b::/96"), IPv6Network("64:ff9b:1::/48"))


class PinnedResolver(AbstractResolver):
    def __init__(self, host: str, addresses: list[ResolveResult]) -> None:
        self.host = host
        self.addresses = addresses

    async def resolve(
        self, host: str, port: int = 0, family: int = socket.AF_INET
    ) -> list[ResolveResult]:
        if host != self.host:
            raise OutboundError("Unexpected DNS hostname")
        return [entry for entry in self.addresses if family in {0, entry["family"]}]

    async def close(self) -> None:
        pass


async def pinned_resolver(url: URL) -> PinnedResolver:
    host, port = url.raw_host, url.port
    assert host is not None and port is not None
    addresses = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    )
    if not addresses or any(not address_allowed(entry[4][0]) for entry in addresses):
        raise DestinationBlocked("Destination resolves to a blocked address")
    return PinnedResolver(
        host,
        [
            ResolveResult(
                hostname=host,
                host=entry[4][0],
                port=port,
                family=entry[0],
                proto=entry[2],
                flags=socket.AI_NUMERICHOST,
            )
            for entry in addresses
        ],
    )


async def certificate_expiry(resolver: PinnedResolver, port: int) -> datetime | None:
    # Use the same vetted DNS results while preserving SNI and certificate verification.
    for address in resolver.addresses:
        try:
            async with asyncio.timeout(1.5):
                _, writer = await asyncio.open_connection(
                    address["host"],
                    port,
                    ssl=TLS_CONTEXT,
                    server_hostname=resolver.host,
                )
                try:
                    tls: ssl.SSLObject = writer.get_extra_info("ssl_object")
                    certificate = tls.getpeercert()
                    expires = certificate.get("notAfter") if certificate else None
                    if isinstance(expires, str):
                        return datetime.fromtimestamp(ssl.cert_time_to_seconds(expires), UTC)
                finally:
                    writer.close()
        except (OSError, TimeoutError):
            continue
    return None


async def request(
    value: str,
    method: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    check_tls: bool = False,
) -> tuple[int, int, datetime | None]:
    url = parse_url(value)
    attempted = False

    async def send_once(
        outgoing: aiohttp.ClientRequest,
        send: ClientHandlerType,
    ) -> aiohttp.ClientResponse:
        nonlocal attempted
        if attempted:
            raise OutboundError("Connection lost before the response was received")
        attempted = True
        return await send(outgoing)

    try:
        async with asyncio.timeout(TIMEOUT):
            start = monotonic()
            resolver = await pinned_resolver(url)
            connector = aiohttp.TCPConnector(
                resolver=resolver, use_dns_cache=False, ssl=TLS_CONTEXT
            )
            async with (
                aiohttp.ClientSession(
                    connector=connector,
                    trust_env=False,
                    auto_decompress=False,
                    cookie_jar=aiohttp.DummyCookieJar(),
                ) as client,
                client.request(
                    method,
                    url,
                    data=data,
                    headers=headers,
                    allow_redirects=False,
                    middlewares=(send_once,),
                ) as response,
            ):
                status = response.status
                duration = round((monotonic() - start) * 1000)

    except TimeoutError as exc:
        raise OutboundError("Request timed out") from exc
    except aiohttp.ClientSSLError as exc:
        raise DestinationBlocked("TLS verification failed") from exc
    except (OSError, aiohttp.ClientError) as exc:
        raise OutboundError("Could not reach destination") from exc

    expiry = None
    if check_tls and url.scheme == "https" and url.port:
        try:
            async with asyncio.timeout(2):
                expiry = await certificate_expiry(resolver, url.port)
        except TimeoutError:
            pass
    return status, duration, expiry

"""Fetch public shop pages through validated, address-pinned connections."""

import asyncio
import ipaddress
import socket

import httpx

MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = 8
REDIRECT_CODES = {301, 302, 303, 307, 308}
GLOBAL_V6 = ipaddress.ip_network("2000::/3")
SPECIAL_V6 = tuple(map(ipaddress.ip_network, ("2001::/23", "2002::/16", "3fff::/20")))
SPECIAL_V4 = ipaddress.ip_network("192.0.0.0/24")


class ShopRefusedError(Exception):
    """A URL or shop response could not be used for preview."""


def web_url(value: str) -> httpx.URL:
    try:
        url = httpx.URL(value)
    except (httpx.InvalidURL, ValueError) as exc:
        raise ShopRefusedError("invalid_url") from exc
    if (
        len(value) > 2048
        or url.scheme not in {"http", "https"}
        or not url.host
        or url.userinfo
        or "%" in url.host
    ):
        raise ShopRefusedError("invalid_url")
    return url


def public_ip(address: str) -> str:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ShopRefusedError("non_public_address")
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.is_site_local or ip not in GLOBAL_V6 or any(ip in network for network in SPECIAL_V6):
            raise ShopRefusedError("non_public_address")
    elif ip in SPECIAL_V4:
        raise ShopRefusedError("non_public_address")
    return str(ip)


async def resolve_public(url: httpx.URL) -> list[str]:
    records = await asyncio.get_running_loop().getaddrinfo(
        url.raw_host.decode("ascii"),
        url.port if url.port is not None else (443 if url.scheme == "https" else 80),
        type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )
    if not records:
        raise ShopRefusedError("network")
    # Refuse the entire hop if DNS returns any non-public address.
    return list(dict.fromkeys(public_ip(record[4][0]) for record in records))


async def _read_hop(url: httpx.URL, address: str) -> bytes | httpx.URL:
    # Use a fresh client per attempt, so TLS connections and cookies never carry over.
    # The numeric URL pins the socket. Host and SNI still identify and authenticate the shop.
    pinned = url.copy_with(host=address)
    async with httpx.AsyncClient(trust_env=False) as client:
        async with client.stream(
            "GET",
            pinned,
            headers={
                "Host": url.netloc.decode("ascii"),
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Encoding": "identity",
            },
            extensions={"sni_hostname": url.raw_host.decode("ascii").rstrip(".")},
        ) as response:
            if response.status_code in REDIRECT_CODES and "location" in response.headers:
                return url.join(response.headers["location"])
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ShopRefusedError("unsupported_encoding")
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if content_type and content_type not in {"text/html", "application/xhtml+xml"}:
                raise ShopRefusedError("not_html")
            size = response.headers.get("content-length", "")
            if size.isascii() and size.isdigit() and int(size) > MAX_BYTES:
                raise ShopRefusedError("oversize")
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > MAX_BYTES:
                    raise ShopRefusedError("oversize")
                body.extend(chunk)
            return bytes(body)


async def fetch_shop_page(value: str) -> tuple[bytes, httpx.URL]:
    try:
        async with asyncio.timeout(TIMEOUT):
            url = web_url(value)
            for _ in range(MAX_REDIRECTS + 1):
                addresses = await resolve_public(url)
                for index, address in enumerate(addresses):
                    try:
                        result = await _read_hop(url, address)
                        break
                    except httpx.ConnectError:
                        if index == len(addresses) - 1:
                            raise
                if isinstance(result, bytes):
                    return result, url
                url = web_url(str(result))
            raise ShopRefusedError("redirect_limit")
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise ShopRefusedError("timeout") from exc
    except httpx.HTTPStatusError as exc:
        raise ShopRefusedError(f"http_{exc.response.status_code}") from exc
    except (httpx.InvalidURL, ValueError) as exc:
        raise ShopRefusedError("invalid_url") from exc
    except (httpx.RequestError, OSError) as exc:
        raise ShopRefusedError("network") from exc

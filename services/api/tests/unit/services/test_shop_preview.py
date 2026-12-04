import asyncio
import socket
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import shop_page
from app.services.shop_preview import ProductDetails, parse_product

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "shop_pages"
URL = httpx.URL("https://catalog.example/product")
PUBLIC = "8.8.8.8"


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        (
            "json_ld",
            ProductDetails(
                "Pocket Observatory",
                "https://catalog.example/observatory.png",
                Decimal("24.99"),
                False,
                "USD",
                "Little Orbit",
            ),
        ),
        (
            "og_only",
            ProductDetails(
                "Wooden Cloud Puzzle",
                "https://catalog.example/puzzle.png",
                Decimal("0"),
                False,
                "CAD",
                None,
            ),
        ),
        (
            "regex_only",
            ProductDetails(
                "Paper Planet",
                None,
                Decimal("12.50"),
                True,
                "USD",
                None,
            ),
        ),
        ("none", ProductDetails(None, None, None, False, None, None)),
    ],
)
def test_parser_fixtures(fixture, expected):
    assert parse_product((FIXTURES / f"{fixture}.html").read_bytes(), URL) == expected


def test_structured_title_blocks_loose_price():
    details = parse_product(b'<meta property="og:title" content="Puzzle">Other item $42.00', URL)
    assert details.title == "Puzzle"
    assert details.price is None
    assert not details.price_unsure


def fake_dns(monkeypatch, answers):
    async def resolve(host, port, **kwargs):
        return [(socket.AF_UNSPEC, None, None, "", (address, port)) for address in answers[host]]

    dns = AsyncMock(side_effect=resolve)
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    return dns


def fake_http(monkeypatch, handler):
    client = httpx.AsyncClient

    def make_client(**kwargs):
        assert kwargs == {"trust_env": False}
        return client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(shop_page.httpx, "AsyncClient", make_client)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "address",
    [
        "10.1.2.3",
        "127.0.0.1",
        "169.254.1.2",
        "100.64.0.1",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "2001:db8::1",
    ],
)
async def test_refuses_dns_with_any_non_public_answer(monkeypatch, address):
    fake_dns(monkeypatch, {URL.host: [PUBLIC, address]})
    fake_http(monkeypatch, lambda request: pytest.fail("Public connection must not be attempted"))
    with pytest.raises(shop_page.ShopRefusedError, match="non_public_address"):
        await shop_page.fetch_shop_page(str(URL))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "destination", ["file:///example.html", "https://user:password@catalog.example"]
)
async def test_refuses_non_http_or_credentials_without_dns(monkeypatch, destination):
    dns = fake_dns(monkeypatch, {})
    with pytest.raises(shop_page.ShopRefusedError, match="invalid_url"):
        await shop_page.fetch_shop_page(destination)
    dns.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("location", "reason"),
    [("https://other.example/path", "non_public_address"), ("ftp://other.example", "invalid_url")],
)
async def test_rechecks_redirect_safety(monkeypatch, location, reason):
    fake_dns(monkeypatch, {URL.host: [PUBLIC], "other.example": ["192.168.1.8"]})
    requests = []

    def redirect(request):
        requests.append(request)
        return httpx.Response(302, headers={"location": location})

    fake_http(monkeypatch, redirect)
    with pytest.raises(shop_page.ShopRefusedError, match=reason):
        await shop_page.fetch_shop_page(str(URL))
    assert len(requests) == 1
    assert requests[0].url.host == PUBLIC


class Body(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"<html>"
        yield b"body"


@pytest.mark.asyncio
async def test_pins_each_hop_preserving_http_host_and_tls_identity_without_cookies(monkeypatch):
    dns = fake_dns(monkeypatch, {URL.host: [PUBLIC], "other.example": ["1.1.1.1"]})
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                302,
                headers={
                    "location": "https://other.example:8443/product",
                    "set-cookie": "sensitive=example; Path=/",
                },
            )
        return httpx.Response(200, stream=Body())

    fake_http(monkeypatch, handler)
    body, final = await shop_page.fetch_shop_page(str(URL))
    assert body == b"<html>body"
    assert str(final) == "https://other.example:8443/product"
    assert dns.await_count == 2
    assert [r.url.host for r in requests] == [PUBLIC, "1.1.1.1"]
    assert [r.headers["host"] for r in requests] == [URL.host, "other.example:8443"]
    assert [r.extensions["sni_hostname"] for r in requests] == [URL.host, "other.example"]
    assert all("cookie" not in r.headers and "authorization" not in r.headers for r in requests)


@pytest.mark.asyncio
async def test_caps_redirects(monkeypatch):
    dns = fake_dns(monkeypatch, {URL.host: [PUBLIC]})
    fake_http(monkeypatch, lambda request: httpx.Response(301, headers={"location": "/again"}))
    with pytest.raises(shop_page.ShopRefusedError, match="redirect_limit"):
        await shop_page.fetch_shop_page(str(URL))
    assert dns.await_count == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"content-length": "10"}])
async def test_caps_response_with_or_without_content_length(monkeypatch, headers):
    fake_dns(monkeypatch, {URL.host: [PUBLIC]})
    fake_http(monkeypatch, lambda request: httpx.Response(200, headers=headers, stream=Body()))
    monkeypatch.setattr(shop_page, "MAX_BYTES", 9)
    with pytest.raises(shop_page.ShopRefusedError, match="oversize"):
        await shop_page.fetch_shop_page(str(URL))


@pytest.mark.asyncio
async def test_total_timeout_covers_dns(monkeypatch):
    async def stalled(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", stalled)
    monkeypatch.setattr(shop_page, "TIMEOUT", 0.01)
    with pytest.raises(shop_page.ShopRefusedError, match="timeout"):
        await shop_page.fetch_shop_page(str(URL))


def test_ignores_storefront_and_challenge_title_fallbacks():
    for title in (b"Catalog.Example", b"Robot or human?"):
        details = parse_product(b"<title>" + title + b"</title>", URL)
        assert details.title is None

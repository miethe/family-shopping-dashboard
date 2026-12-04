"""Read product metadata and match it to the local gift catalog."""

import asyncio
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.brand import Brand
from app.models.store import Store
from app.repositories.catalog import CatalogRepository
from app.schemas.gift_preview import GiftLinkPreview, ShopRefusal
from app.services.catalog import BrandService, catalog_entry
from app.services.shop_page import TIMEOUT, ShopRefusedError, fetch_shop_page, web_url

CHALLENGE_TITLES = {"access denied", "just a moment", "robot or human", "verify you are human"}
LOOSE_PRICES = (
    (re.compile(r"\$\s*(\d{1,8}(?:\.\d{2})?)(?![\d.])"), "USD"),
    (re.compile(r"(?<![\d.])(\d{1,8}(?:\.\d{2})?)\s*USD\b", re.I), "USD"),
    (re.compile(r"""price["']?\s*:\s*["']?(\d{1,8}(?:\.\d{2})?)(?![\d.])""", re.I), None),
)


@dataclass
class ProductDetails:
    title: str | None
    image_url: str | None
    price: Decimal | None
    price_unsure: bool
    currency: str | None
    brand: str | None
    page_url: str | None = None


def _text(value: object) -> str | None:
    return " ".join(value.split())[:255] or None if isinstance(value, str) else None


def _entries(value: object) -> Iterator[dict]:
    items = value if isinstance(value, list) else [value]
    yield from (item for item in items if isinstance(item, dict))


def _product(soup: BeautifulSoup) -> dict:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            nodes = list(_entries(json.loads(script.string or "")))
        except (ValueError, RecursionError):
            continue
        while nodes:
            node = nodes.pop()
            types = node.get("@type")
            if any(
                isinstance(kind, str)
                and kind in {"Product", "https://schema.org/Product", "http://schema.org/Product"}
                for kind in (types if isinstance(types, list) else [types])
            ):
                return node
            nodes.extend(reversed(list(_entries(node.get("@graph")))))
            nodes.extend(reversed(list(_entries(node.get("mainEntity")))))
    return {}


def _price(value: object) -> Decimal | None:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).strip())
        if amount.is_finite() and 0 <= amount < 100_000_000 and amount == round(amount, 2):
            return amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        pass
    return None


def _currency(value: object) -> str | None:
    return value.upper() if isinstance(value, str) and re.fullmatch(r"[A-Za-z]{3}", value) else None


def _image(value: object, page: httpx.URL) -> str | None:
    for image in value if isinstance(value, list) else [value]:
        if isinstance(image, dict):
            image = image.get("contentUrl") or image.get("url")
        if isinstance(image, str) and image.strip():
            try:
                return str(web_url(str(page.join(image.strip()))))
            except (ShopRefusedError, httpx.InvalidURL):
                continue
    return None


def parse_product(html: bytes, page: httpx.URL) -> ProductDetails:
    soup = BeautifulSoup(html, "html.parser")
    product = _product(soup)
    meta: dict[str, str] = {}
    for tag in soup.find_all("meta", content=True):
        key = tag.get("property") or tag.get("name") or tag.get("itemprop")
        if isinstance(key, str) and tag["content"].strip():
            meta.setdefault(key.lower(), tag["content"].strip())

    title = _text(product.get("name")) or _text(
        meta.get("og:title") or meta.get("twitter:title") or meta.get("name")
    )
    image = _image(product.get("image"), page) or _image(
        [meta.get(key) for key in ("og:image", "og:image:secure_url", "twitter:image", "image")],
        page,
    )
    brand = product.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name")
    brand = _text(brand) or _text(meta.get("product:brand") or meta.get("brand"))
    price, currency = None, None
    for offer in _entries(product.get("offers")):
        price = _price(offer.get("price"))
        if price is not None:
            currency = _currency(offer.get("priceCurrency"))
            break
    if price is None:
        price = _price(meta.get("product:price:amount") or meta.get("price"))
        currency = _currency(meta.get("product:price:currency") or meta.get("pricecurrency"))

    unsure = False
    if price is None and not (product or title or image or brand or currency):
        plain = html.decode("utf-8", errors="replace")
        for pattern, hint in LOOSE_PRICES:
            match = pattern.search(plain)
            if match:
                price, currency, unsure = _price(match[1]), hint, True
                break

    if title is None and soup.title:
        fallback = _text(soup.title.get_text())
        if fallback:
            normalized = fallback.casefold().rstrip(".!?")
            if normalized not in CHALLENGE_TITLES and normalized != page.host.removeprefix("www."):
                title = fallback
    return ProductDetails(
        title, image, price, unsure, currency if price is not None else None, brand
    )


async def read_product(url: str) -> ProductDetails:
    try:
        async with asyncio.timeout(TIMEOUT):
            html, page = await fetch_shop_page(url)
            product = await asyncio.to_thread(parse_product, html, page)
            product.page_url = str(page)
            return product
    except TimeoutError as exc:
        raise ShopRefusedError("timeout") from exc


async def preview_gift_link(url: str, db: AsyncSession) -> GiftLinkPreview | ShopRefusal:
    try:
        product = await read_product(url)
    except ShopRefusedError as exc:
        return ShopRefusal(url=url, reason=str(exc))
    if not product.title and not product.image_url and product.price is None and not product.brand:
        return ShopRefusal(url=url, reason="no_details")

    store = await CatalogRepository(db, Store).store_for_host(web_url(url).host)
    brand = await CatalogRepository(db, Brand).get_by_name(product.brand) if product.brand else None
    guesses = await BrandService(db).guess(product.title) if not brand and product.title else []
    return GiftLinkPreview(
        title=product.title,
        image_url=product.image_url,
        price=product.price,
        price_unsure=product.price_unsure,
        currency=product.currency,
        store=catalog_entry(store) if store else None,
        brand_guess=catalog_entry(brand) if brand else next(iter(guesses), None),
        url=url,
    )

"""Search for candidate pages, then read them through the shared shop reader."""

import asyncio
import json
from datetime import datetime, timezone
from typing import Protocol

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.brand import Brand
from app.models.store import Store
from app.repositories.catalog import CatalogRepository, domain_parts
from app.repositories.user import UserRepository
from app.schemas.gift_lookup import (
    GiftLookupAvailability,
    GiftLookupDraft,
    GiftLookupOffer,
    GiftLookupResults,
)
from app.services.catalog import catalog_entry
from app.services.shop_page import ShopRefusedError, resolve_public, web_url
from app.services.shop_preview import ProductDetails, read_product

PAGE_LIMIT = 8
LOOKUP_BUDGET = 8
SEARCH_BYTES = 1024 * 1024


class SearchProvider(Protocol):
    async def search(self, query: str) -> list[str]: ...


async def _search_json(url: str, params: dict, headers: dict | None = None) -> dict:
    # This client talks only to the installation's search endpoint. Candidate
    # pages never go through it, and redirects cannot forward provider credentials.
    async with httpx.AsyncClient(trust_env=False) as client:
        async with client.stream("GET", url, params=params, headers=headers) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > SEARCH_BYTES:
                    return {}
                body.extend(chunk)
    value = json.loads(body)
    return value if isinstance(value, dict) else {}


def _urls(items: object) -> list[str]:
    urls: dict[str, None] = {}
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("url"), str):
                try:
                    url = web_url(item["url"]).copy_with(fragment=None)
                except ShopRefusedError:
                    continue
                urls[str(url)] = None
                if len(urls) == PAGE_LIMIT:
                    break
    return list(urls)


class EstateSearch:
    def __init__(self, endpoint: str):
        self.endpoint = endpoint

    async def search(self, query: str) -> list[str]:
        if not self.endpoint:
            return []
        payload = await _search_json(self.endpoint, {"q": query, "format": "json", "safesearch": 1})
        return _urls(payload.get("results"))


class BraveSearch:
    def __init__(self, key: str):
        self.key = key

    async def search(self, query: str) -> list[str]:
        if not self.key:
            return []
        payload = await _search_json(
            "https://api.search.brave.com/res/v1/web/search",
            {"q": query, "count": PAGE_LIMIT, "safesearch": "moderate"},
            {"X-Subscription-Token": self.key},
        )
        web = payload.get("web")
        return _urls(web.get("results")) if isinstance(web, dict) else []


class OffSearch:
    async def search(self, query: str) -> list[str]:
        return []


def search_provider(settings: Settings) -> SearchProvider:
    if settings.LOOKUP_PROVIDER == "estate":
        return EstateSearch(settings.LOOKUP_ESTATE_SEARCH_URL or "")
    if settings.LOOKUP_PROVIDER == "brave":
        return BraveSearch(settings.BRAVE_SEARCH_API_KEY.get_secret_value())
    return OffSearch()


async def availability(
    settings: Settings, db: AsyncSession, user_id: int
) -> GiftLookupAvailability:
    if settings.LOOKUP_PROVIDER == "off":
        return GiftLookupAvailability(status="off")
    if settings.LOOKUP_PREMIUM_REQUIRED and not await UserRepository(db).has_premium(user_id):
        return GiftLookupAvailability(status="premium_required")
    return GiftLookupAvailability(status="available")


def gift_query(name: str, *hints: str | None) -> str:
    query = " ".join(name.split())
    for hint in hints:
        if hint and hint.casefold() not in query.casefold():
            query = f"{query} {hint}"
    # Brave caps its query at 600 characters and 75 words.
    return " ".join(query.split()[:75])[:600]


async def draft_query(db: AsyncSession, draft: GiftLookupDraft) -> str:
    brand = await CatalogRepository(db, Brand).get(draft.brand_id) if draft.brand_id else None
    store = await CatalogRepository(db, Store).get(draft.store_id) if draft.store_id else None
    return gift_query(draft.name, brand.name if brand else None, store.name if store else None)


async def _read_candidate(url: str) -> tuple[ProductDetails, str | None] | None:
    try:
        product = await read_product(url)
    except ShopRefusedError:
        return None
    image = product.image_url
    if image:
        try:
            async with asyncio.timeout(1):
                await resolve_public(web_url(image))
        except (ShopRefusedError, OSError, ValueError, TimeoutError):
            image = None
    return product, image


async def lookup_gift(db: AsyncSession, provider: SearchProvider, query: str) -> GiftLookupResults:
    result = GiftLookupResults(looked_up_at=datetime.now(timezone.utc))
    deadline = asyncio.get_running_loop().time() + LOOKUP_BUDGET
    try:
        async with asyncio.timeout_at(deadline):
            urls = (await provider.search(query))[:PAGE_LIMIT]
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError):
        return result
    if not urls:
        return result

    tasks = [asyncio.create_task(_read_candidate(url)) for url in urls]
    try:
        done, _ = await asyncio.wait(
            tasks, timeout=max(0, deadline - asyncio.get_running_loop().time())
        )
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    catalog = CatalogRepository(db, Store)
    seen_stores: set[str] = set()
    for url, task in zip(urls, tasks, strict=True):
        if task not in done or (candidate := task.result()) is None:
            continue
        product, image = candidate
        if image and image not in result.pictures:
            result.pictures.append(image)
        if product.price is None:
            continue
        url = product.page_url or url
        host = web_url(url).host
        domain = domain_parts(host).top_domain_under_public_suffix or host
        if domain in seen_stores:
            continue
        store = await catalog.store_for_host(host)
        seen_stores.add(domain)
        result.seen_at.append(
            GiftLookupOffer(
                store=catalog_entry(store) if store else domain,
                price=product.price,
                price_unsure=product.price_unsure,
                currency=product.currency,
                url=url,
            )
        )
    return result

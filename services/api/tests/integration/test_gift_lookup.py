import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.core.config import settings
from app.models.brand import Brand
from app.models.gift import Gift
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.store import Store
from app.services import gift_lookup
from app.services.shop_preview import ProductDetails

BASE = "/api/v1/gifts"
PAGE = "https://toys.example.com/puzzle"
IMAGE = "https://toys.example.com/puzzle.jpg"


@pytest.fixture
def search(monkeypatch):
    monkeypatch.setattr(settings, "LOOKUP_PROVIDER", "estate")
    monkeypatch.setattr(settings, "LOOKUP_ESTATE_SEARCH_URL", "http://search.example:8888/search")
    search = AsyncMock(return_value={"results": [{"url": PAGE}]})
    monkeypatch.setattr(gift_lookup, "_search_json", search)
    read = AsyncMock(
        return_value=ProductDetails("Orbit puzzle", IMAGE, Decimal("8.50"), False, "USD", None)
    )
    monkeypatch.setattr(gift_lookup, "read_product", read)
    monkeypatch.setattr(gift_lookup, "resolve_public", AsyncMock(return_value=["93.184.216.34"]))
    return search, read


@pytest.mark.asyncio
async def test_lookup_builds_query_and_does_not_write(client, auth_headers, async_session, search):
    search_client, read = search
    brand = Brand(name="Orbit", name_key="orbit")
    store = Store(name="Toy Shop", domain="example.com")
    gift = Gift(name="Puzzle", brand=brand, stores=[store])
    async_session.add(gift)
    await async_session.commit()
    before = (gift.price, gift.image_url, gift.updated_at)

    response = await client.post(f"{BASE}/{gift.id}/lookup", headers=auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()["pictures"] == [IMAGE]
    (offer,) = response.json()["seen_at"]
    assert offer["price"] == "8.50"
    assert offer["url"] == PAGE
    assert offer["store"]["id"] == store.id
    assert response.json()["looked_up_at"]
    search_client.assert_awaited_once_with(
        "http://search.example:8888/search",
        {"q": "Puzzle Orbit Toy Shop", "format": "json", "safesearch": 1},
    )
    read.assert_awaited_once_with(PAGE)
    await async_session.refresh(gift)
    assert (gift.price, gift.image_url, gift.updated_at) == before
    assert await async_session.scalar(select(func.count()).select_from(Store)) == 1


@pytest.mark.asyncio
async def test_hidden_gift_matches_missing_even_with_premium_gate(
    client,
    auth_headers,
    async_session,
    test_person,
    monkeypatch,
    search,
):
    search_client, read = search
    monkeypatch.setattr(settings, "LOOKUP_PREMIUM_REQUIRED", True)
    assert (
        await client.post(f"/api/v1/person-bindings/{test_person.id}", headers=auth_headers)
    ).status_code == 204
    gift = Gift(name="Surprise puzzle")
    async_session.add(gift)
    await async_session.flush()
    async_session.add(
        GiftPerson(gift_id=gift.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT)
    )
    await async_session.commit()
    hidden = await client.post(f"{BASE}/{gift.id}/lookup", headers=auth_headers)
    missing = await client.post(f"{BASE}/{gift.id + 100}/lookup", headers=auth_headers)
    assert hidden.status_code == missing.status_code == 404
    for key in ("message", "code"):
        assert hidden.json()["error"][key] == missing.json()["error"][key]
    search_client.assert_not_called()
    read.assert_not_called()


@pytest.mark.asyncio
async def test_premium_gate_and_entitlement(
    client, auth_headers, async_session, test_user, monkeypatch, search
):
    search_client, read = search
    monkeypatch.setattr(settings, "LOOKUP_PREMIUM_REQUIRED", True)
    gift = Gift(name="Orbit puzzle")
    async_session.add(gift)
    await async_session.commit()
    path = f"{BASE}/{gift.id}/lookup"

    assert (await client.get(f"{BASE}/lookup", headers=auth_headers)).json() == {
        "status": "premium_required"
    }
    assert (await client.post(path, headers=auth_headers)).json() == {"status": "premium_required"}
    assert (
        await client.post(f"{BASE}/lookup", json={"name": gift.name}, headers=auth_headers)
    ).json() == {
        "status": "premium_required",
    }
    search_client.assert_not_called()
    read.assert_not_called()

    test_user.lookup_premium = True
    await async_session.commit()
    assert (await client.get(f"{BASE}/lookup", headers=auth_headers)).json() == {
        "status": "available"
    }
    assert (await client.post(path, headers=auth_headers)).json()["status"] == "results"
    read.assert_awaited_once_with(PAGE)


@pytest.mark.asyncio
async def test_off_returns_404_without_search(client, auth_headers, monkeypatch, search):
    monkeypatch.setattr(settings, "LOOKUP_PROVIDER", "off")
    assert isinstance(gift_lookup.search_provider(settings), gift_lookup.OffSearch)
    assert not await gift_lookup.search_provider(settings).search("puzzle")
    assert (await client.get(f"{BASE}/lookup", headers=auth_headers)).json() == {"status": "off"}
    for response in (
        await client.post(f"{BASE}/lookup", json={"name": "Puzzle"}, headers=auth_headers),
        await client.post(f"{BASE}/99/lookup", headers=auth_headers),
    ):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "FEATURE_OFF"
    search[0].assert_not_called()
    search[1].assert_not_called()


@pytest.mark.asyncio
async def test_brave_and_draft_are_explicit_and_read_only(
    client, auth_headers, async_session, monkeypatch, search
):
    search_client, read = search
    monkeypatch.setattr(settings, "LOOKUP_PROVIDER", "brave")
    monkeypatch.setattr(settings, "BRAVE_SEARCH_API_KEY", SecretStr("test-fixture-only"))
    search_client.return_value = {"web": {"results": [{"url": PAGE}] * 10}}
    response = await client.post(f"{BASE}/lookup", json={"name": "Puzzle"}, headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["pictures"] == [IMAGE]
    search_client.assert_awaited_once_with(
        "https://api.search.brave.com/res/v1/web/search",
        {"q": "Puzzle", "count": 8, "safesearch": "moderate"},
        {"X-Subscription-Token": "test-fixture-only"},
    )
    read.assert_awaited_once_with(PAGE)
    assert await async_session.scalar(select(func.count()).select_from(Gift)) == 0


@pytest.mark.asyncio
async def test_network_budget_preserves_finished_reads_and_caps_candidates(
    async_session,
    monkeypatch,
):
    monkeypatch.setattr(gift_lookup, "LOOKUP_BUDGET", 0.15)
    provider = AsyncMock()
    provider.search.return_value = [PAGE] + [f"{PAGE}/{index}" for index in range(12)]
    canceled = []

    async def reader(url: str) -> ProductDetails:
        if url == PAGE:
            return ProductDetails("Orbit puzzle", None, Decimal("8.50"), False, "USD", None)
        try:
            await asyncio.Future()
        finally:
            canceled.append(url)

    read = AsyncMock(side_effect=reader)
    monkeypatch.setattr(gift_lookup, "read_product", read)
    results = await gift_lookup.lookup_gift(async_session, provider, "Puzzle")
    assert read.await_count == gift_lookup.PAGE_LIMIT
    assert len(canceled) == gift_lookup.PAGE_LIMIT - 1
    assert [offer.url for offer in results.seen_at] == [PAGE]

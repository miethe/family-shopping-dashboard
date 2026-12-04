"""Integration tests for gift endpoints."""

from typing import Any

import pytest
from httpx import AsyncClient

from app.models.gift import Gift


@pytest.mark.asyncio
async def test_create_gift(
    client: AsyncClient, auth_headers: dict[str, str], sample_gift_data: dict[str, Any]
) -> None:
    """Test creating a gift."""
    response = await client.post("/api/v1/gifts", json=sample_gift_data, headers=auth_headers)

    assert response.status_code == 201
    data = response.json()
    assert data["name"] == sample_gift_data["name"]


@pytest.mark.asyncio
async def test_get_gift(
    client: AsyncClient, auth_headers: dict[str, str], test_gift: Gift
) -> None:
    """Test getting a gift by ID."""
    response = await client.get(f"/api/v1/gifts/{test_gift.id}", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == test_gift.id
    assert data["name"] == test_gift.name


@pytest.mark.asyncio
async def test_get_gift_not_found(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """Test getting non-existent gift returns 404."""
    response = await client.get("/api/v1/gifts/99999", headers=auth_headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_gifts(
    client: AsyncClient, auth_headers: dict[str, str], test_gift: Gift
) -> None:
    """Test listing gifts."""
    response = await client.get("/api/v1/gifts", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()["items"]  # PaginatedResponse envelope
    assert isinstance(data, list)
    assert len(data) > 0


@pytest.mark.asyncio
async def test_search_gifts(
    client: AsyncClient, auth_headers: dict[str, str], test_gift: Gift
) -> None:
    """Test searching gifts by name."""
    response = await client.get(
        f"/api/v1/gifts/search?q={test_gift.name}", headers=auth_headers
    )

    assert response.status_code == 200
    data = response.json()["items"]  # PaginatedResponse envelope
    assert isinstance(data, list)


@pytest.mark.asyncio
async def test_update_gift(
    client: AsyncClient, auth_headers: dict[str, str], test_gift: Gift
) -> None:
    """Test updating a gift."""
    update_data = {"name": "Updated Gift Name"}

    response = await client.patch(
        f"/api/v1/gifts/{test_gift.id}", json=update_data, headers=auth_headers
    )

    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "Updated Gift Name"


@pytest.mark.asyncio
async def test_delete_gift(
    client: AsyncClient, auth_headers: dict[str, str], test_gift: Gift
) -> None:
    """Test deleting a gift."""
    response = await client.delete(f"/api/v1/gifts/{test_gift.id}", headers=auth_headers)
    assert response.status_code == 204


@pytest.mark.asyncio
async def test_preview_reads_catalog_and_saves_nothing(client, auth_headers, async_session, monkeypatch):
    from pathlib import Path

    import httpx
    from sqlalchemy import func, select

    from app.models.brand import Brand
    from app.models.store import Store
    from app.services import shop_preview

    brand = Brand(name="Little Orbit", name_key="little orbit")
    store = Store(name="Cloud Cart", name_key="cloud cart", domain="cloudcart.co.uk")
    async_session.add_all([brand, store])
    await async_session.commit()

    fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "shop_pages"
    url = "https://toys.cloudcart.co.uk/pocket-observatory"

    async def fixture_page(value):
        assert value == url
        return (fixtures / "json_ld.html").read_bytes(), httpx.URL(value)

    monkeypatch.setattr(shop_preview, "fetch_shop_page", fixture_page)
    before = await async_session.scalar(select(func.count(Gift.id)))
    response = await client.post("/api/v1/gifts/preview", json={"url": url}, headers=auth_headers)
    assert response.status_code == 200
    assert response.json() == {
        "status": "preview", "title": "Pocket Observatory",
        "image_url": "https://toys.cloudcart.co.uk/observatory.png",
        "price": "24.99", "price_unsure": False, "currency": "USD",
        "store": {"id": store.id, "name": "Cloud Cart", "domain": "cloudcart.co.uk", "mark_url": None},
        "brand_guess": {"id": brand.id, "name": "Little Orbit", "domain": None, "mark_url": None},
        "url": url,
    }
    assert await async_session.scalar(select(func.count(Gift.id))) == before


@pytest.mark.asyncio
async def test_preview_returns_typed_refusal(client, auth_headers):
    url = "file:///fixture.html"
    response = await client.post("/api/v1/gifts/preview", json={"url": url}, headers=auth_headers)
    assert response.status_code == 200
    assert response.json() == {"status": "shop_refused", "url": url, "reason": "invalid_url"}

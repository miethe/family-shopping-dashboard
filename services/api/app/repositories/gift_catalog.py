"""Catalog references written as part of a gift transaction."""

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.models.brand import Brand
from app.models.store import GiftStore, Store


async def require_brand(session: AsyncSession, brand_id: int | None) -> None:
    if brand_id is not None and await session.scalar(select(Brand.id).where(Brand.id == brand_id)) is None:
        raise ValidationError(message="Unknown brand")


async def require_stores(session: AsyncSession, store_ids: list[int]) -> None:
    ids = set(store_ids)
    if ids:
        existing = set(await session.scalars(select(Store.id).where(Store.id.in_(ids))))
        if ids != existing:
            raise ValidationError(message="Unknown store")


async def replace_gift_stores(session: AsyncSession, gift_id: int, store_ids: list[int]) -> None:
    ids = set(store_ids)
    links = GiftStore.__table__
    current = set(await session.scalars(select(links.c.store_id).where(links.c.gift_id == gift_id)))
    removed = current - ids
    if removed:
        await session.execute(
            delete(GiftStore).where(GiftStore.gift_id == gift_id, GiftStore.store_id.in_(removed))
        )
    session.add_all(
        GiftStore(gift_id=gift_id, store_id=store_id) for store_id in sorted(ids - current)
    )

"""Capture creator-authored fields before anyone can add surprise details."""

from fastapi.encoders import jsonable_encoder
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.brand import Brand
from app.models.gift import Gift, GiftStatus
from app.models.list import List
from app.models.list_item import ListItem
from app.models.store import Store
from app.repositories.gift_visibility import (
    account_person_ids,
    creator_wish_visible,
    viewer_gift_predicate,
)

WISH_FIELDS = (
    "name", "url", "price", "image_url", "source", "description", "notes", "priority",
    "quantity", "brand_id",
)
WISH_STATUSES = (GiftStatus.IDEA, GiftStatus.SELECTED)


async def remember_wish(
    session: AsyncSession, gift: Gift, recipients: list[int], store_ids: list[int]
) -> None:
    user_id = gift.creator_user_id
    if user_id is None or not recipients:
        return
    binding = account_person_ids(user_id).subquery()
    own = await session.scalar(select(binding.c.person_id).where(binding.c.person_id.in_(recipients)))
    if own is None:
        return
    brand = await session.get(Brand, gift.brand_id) if gift.brand_id is not None else None
    stores = await session.scalars(select(Store).where(Store.id.in_(store_ids)).order_by(Store.id))
    gift.creator_wish = jsonable_encoder({
        **{field: getattr(gift, field) for field in WISH_FIELDS},
        "additional_urls": gift.additional_urls or [],
        "brand": {"id": brand.id, "name": brand.name, "domain": brand.domain} if brand else None,
        "stores": [{"id": store.id, "name": store.name, "url": store.url} for store in stores],
        "status": gift.status if gift.status in WISH_STATUSES else GiftStatus.IDEA,
        "person_id": own,
        "person_ids": recipients,
        "updated_at": gift.created_at,
    })


def remember_wish_item(item: ListItem, user_id: int) -> None:
    item.creator_wish = jsonable_encoder({
        "user_id": user_id,
        "status": item.status if item.status in WISH_STATUSES else "idea",
        "notes": item.notes,
        "price": item.price,
        "quantity": item.quantity,
        "updated_at": item.created_at,
    })


async def owns_wish_item(
    session: AsyncSession, gift_id: int, list_id: int | None, user_id: int
) -> bool:
    if "gift_viewer_id" not in session.info:
        return False
    return await session.scalar(
        select(List.id)
        .join(Gift, Gift.id == gift_id)
        .where(
            List.id == list_id,
            List.user_id == user_id,
            List.person_id == Gift.creator_wish["person_id"].as_integer(),
            creator_wish_visible(user_id, None),
        ).execution_options(gift_write_receipt=True)
    ) is not None


def projected_field(session, gift, live_value, wish_value):
    if not session.info.get("include_creator_wishes"):
        return live_value
    user_id = session.info.get("gift_viewer_id")
    if user_id is None:
        return live_value
    person_id = session.info.get("gift_viewer_person_id")
    return case(
        (creator_wish_visible(user_id, person_id, gift)
         & ~viewer_gift_predicate(user_id, person_id, gift), wish_value),
        else_=live_value,
    )

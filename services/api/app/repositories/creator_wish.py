"""Capture creator-authored fields before anyone can add surprise details."""

from datetime import datetime, timezone

from fastapi.encoders import jsonable_encoder
from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.core.exceptions import ValidationError
from app.models.brand import Brand
from app.models.gift import Gift, GiftStatus
from app.models.list import List, ListType
from app.models.list_item import ListItem
from app.models.store import GiftStore, Store
from app.repositories.gift_catalog import require_brand, require_stores
from app.repositories.gift_visibility import (
    account_person_ids,
    creator_wish_visible,
    masked_wish_predicate,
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
    if user_id is None:
        return
    own = await session.scalar(account_person_ids(user_id)) if recipients else None
    if own is not None and own not in recipients:
        return
    gift.creator_wish = jsonable_encoder({
        **{field: getattr(gift, field) for field in WISH_FIELDS},
        "additional_urls": gift.additional_urls or [],
        **await wish_catalog_fields(session, {"brand_id": gift.brand_id, "store_ids": store_ids}),
        "status": gift.status if gift.status in WISH_STATUSES else GiftStatus.IDEA,
        "person_id": own if own is not None else next(iter(recipients), None),
        "person_ids": recipients,
        "updated_at": gift.created_at,
    })


async def wish_catalog_fields(session: AsyncSession, changes: dict) -> dict:
    fields = {}
    if "brand_id" in changes:
        brand_id = changes["brand_id"]
        brand = await session.get(Brand, brand_id) if brand_id is not None else None
        fields["brand"] = (
            {"id": brand.id, "name": brand.name, "domain": brand.domain} if brand else None
        )
    if changes.get("store_ids") is not None:
        stores = await session.scalars(
            select(Store).where(Store.id.in_(changes["store_ids"])).order_by(Store.id)
        )
        fields["stores"] = [
            {"id": store.id, "name": store.name, "url": store.url} for store in stores
        ]
    return fields


async def save_wish_fields(session: AsyncSession, row: Gift | ListItem, changes: dict) -> None:
    wish = jsonable_encoder({**row.creator_wish, **changes, "updated_at": datetime.now(timezone.utc)})
    model = type(row)
    await session.execute(
        update(model).where(model.id == row.id)
        .values(creator_wish=wish, updated_at=model.updated_at)
        .execution_options(synchronize_session=False)
    )
    set_committed_value(row, "creator_wish", wish)


async def revise_wish(session: AsyncSession, gift: Gift, changes: dict) -> None:
    fields = {
        key: value for key, value in changes.items()
        if key in (*WISH_FIELDS, "additional_urls", "status")
    }
    await require_brand(session, changes.get("brand_id"))
    await require_stores(session, changes.get("store_ids") or [])
    fields.update(await wish_catalog_fields(session, changes))
    if fields:
        await save_wish_fields(session, gift, fields)


async def viewer_person_id(session: AsyncSession) -> int | None:
    user_id = session.info.get("gift_viewer_id")
    if user_id is None:
        return None
    person_id = session.info.get("gift_viewer_person_id")
    if person_id is not None:
        return person_id
    return await session.scalar(account_person_ids(user_id))


async def promote_stale_wish(session: AsyncSession, gift: Gift) -> bool:
    """A wish captured while the creator was unbound names its first recipient as the
    creator. Once the account is bound to someone else, the creator is a giver for that
    recipient, so their writes belong on the shared gift, not on a private projection."""
    own = await viewer_person_id(session)
    if own is None or own in (gift.creator_wish or {}).get("person_ids", []):
        return False
    await session.execute(
        update(Gift).where(Gift.id == gift.id)
        .values(creator_wish=None, updated_at=Gift.updated_at)
        .execution_options(synchronize_session=False)
    )
    set_committed_value(gift, "creator_wish", None)
    return True


def validate_wish_changes(gift: Gift, changes: dict) -> None:
    if (
        any(changes.get(field) is not None for field in (
            "purchaser_id", "purchase_date", "sale_price", "occurrence_id",
        ))
        or changes.get("from_santa")
        or changes.get("status") not in (None, *WISH_STATUSES)
        or changes.get("person_ids") not in (None, gift.creator_wish["person_ids"])
    ):
        raise ValidationError(message="Only wish details can be changed")


def remember_wish_item(item: ListItem, user_id: int) -> None:
    item.creator_wish = jsonable_encoder({
        "user_id": user_id,
        "status": item.status if item.status in WISH_STATUSES else "idea",
        "notes": item.notes,
        "price": item.price,
        "quantity": item.quantity,
        "updated_at": item.created_at,
    })


async def prepare_wish_item(
    session: AsyncSession, gift_id: int, list_id: int | None, user_id: int
) -> bool:
    if "gift_viewer_id" not in session.info:
        return False
    if await session.scalar(
        select(List.id)
        .join(Gift, Gift.id == gift_id)
        .where(
            List.id == list_id,
            List.user_id == user_id,
            List.person_id == Gift.creator_wish["person_id"].as_integer(),
            creator_wish_visible(user_id, None),
        ).with_for_update(of=Gift).execution_options(gift_write_receipt=True)
    ) is not None:
        return True

    # Prefer the creator's draft, including when the shared gift is now concealed.
    person_id = await session.scalar(
        select(List.person_id).where(
            List.id == list_id, List.user_id == user_id, List.type == ListType.wishlist,
        )
    )
    if person_id is None:
        return False
    own_person = await session.scalar(account_person_ids(user_id))
    if own_person is not None and own_person != person_id:
        return False
    viewer_person = session.info.get("gift_viewer_person_id")
    draft = Gift.creator_wish.is_not(None) & Gift.creator_wish["person_id"].as_integer().is_(None)
    gift = await session.scalar(
        select(Gift).where(
            Gift.id == gift_id, Gift.creator_user_id == user_id,
            draft | viewer_gift_predicate(user_id, viewer_person),
        ).with_for_update().execution_options(gift_write_receipt=True)
    )
    if gift is None:
        return False
    if gift.creator_wish is None:
        # Older plain gifts have no snapshot. Capture only from the visible row.
        stores = list(await session.scalars(
            select(GiftStore.store_id).where(GiftStore.gift_id == gift.id)
        ))
        await remember_wish(session, gift, [person_id], stores)
    elif gift.creator_wish["person_id"] is None:
        await save_wish_fields(
            session, gift, {"person_id": person_id, "person_ids": [person_id]}
        )
    else:
        return False
    return True


def projected_field(session, gift, live_value, wish_value):
    if not session.info.get("include_creator_wishes"):
        return live_value
    user_id = session.info.get("gift_viewer_id")
    if user_id is None:
        return live_value
    person_id = session.info.get("gift_viewer_person_id")
    return case(
        (masked_wish_predicate(user_id, person_id, gift), wish_value),
        else_=live_value,
    )

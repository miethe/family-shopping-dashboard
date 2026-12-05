"""Shared SQL policy for recipient-scoped gift reads."""

from collections.abc import Collection

from sqlalchemy import event, exists, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session, aliased, with_loader_criteria
from sqlalchemy.sql import CompoundSelect, Select
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.activity import ActivityLog
from app.models.comment import Comment
from app.models.entity_budget import EntityBudget
from app.models.gift import Gift
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftReveal
from app.models.list import List
from app.models.list_item import ListItem
from app.models.occurrence import OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.store import GiftStore
from app.models.user import User
from app.repositories.person_binding import recipient_ids_for, verified_person_ids


def gift_recipients(gift=Gift):
    """Recipient relationships through direct links, lists and event placements."""
    links = GiftPerson.__table__
    items = ListItem.__table__
    lists = List.__table__
    placements = OccurrenceGift.__table__
    envelopes = RecipientEnvelope.__table__
    return union(
        select(links.c.person_id).where(
            links.c.gift_id == gift.id, links.c.role == GiftPersonRole.RECIPIENT,
        ).correlate(gift),
        select(lists.c.person_id).select_from(items.join(lists)).where(
            items.c.gift_id == gift.id, lists.c.person_id.is_not(None),
        ).correlate(gift),
        select(envelopes.c.person_id).select_from(placements.join(envelopes)).where(
            placements.c.gift_id == gift.id,
        ).correlate(gift),
    )


def visible_gift_predicate(
    recipient_ids: Collection[int] | Select | CompoundSelect,
    gift=Gift,
) -> ColumnElement[bool]:
    """Omit a gift if any protected recipient has yet to receive explicit disclosure."""
    recipients = tuple(recipient_ids) if isinstance(recipient_ids, Collection) else recipient_ids
    people = Person.__table__
    reveals = GiftReveal.__table__
    unrevealed = (
        select(people.c.id)
        .where(
            people.c.id.in_(recipients),
            people.c.id.in_(gift_recipients(gift)),
            ~exists(select(1).where(
                reveals.c.gift_id == gift.id, reveals.c.person_id == people.c.id,
            ).correlate(gift, people)),
        )
        .correlate(gift)
    )
    return ~exists(unrevealed)


def _visible_gift_ids(recipient_ids) -> Select:
    gift = aliased(Gift)
    return select(gift.id).where(visible_gift_predicate(recipient_ids, gift)).correlate(None)


async def reveal_gift(session: AsyncSession, gift_id: int, person_id: int, actor_id: int) -> None:
    gift = await session.scalar(select(Gift).where(Gift.id == gift_id).with_for_update())
    if gift is None or not await session.scalar(
        select(Gift.id).where(Gift.id == gift_id, person_id_in_gift(person_id))
    ):
        raise NotFoundError(message="Gift or recipient not found")
    if actor_id != settings.HOUSEHOLD_OWNER_USER_ID:
        actor_people = verified_person_ids(actor_id)
        purchaser = await session.scalar(
            select(Gift.id).where(
                Gift.id == gift_id,
                or_(
                    Gift.purchaser_id.in_(actor_people),
                    exists(select(GiftPerson.id).where(
                        GiftPerson.gift_id == Gift.id,
                        GiftPerson.person_id.in_(actor_people),
                        GiftPerson.role == GiftPersonRole.PURCHASER,
                    )),
                ),
            )
        )
        if purchaser is None:
            raise ForbiddenError(message="Only the owner or a verified purchaser can reveal this gift")
    if await session.get(GiftReveal, (gift_id, person_id)) is None:
        session.add(GiftReveal(gift_id=gift_id, person_id=person_id))
        session.add(ActivityLog(
            action="GIFT_REVEALED", actor_id=actor_id, entity_type="gift", entity_id=gift_id,
            entity_name=gift.name, extra_data={"person_id": person_id},
        ))
    await session.commit()


def person_id_in_gift(person_id: int):
    return exists(select(1).where(Person.__table__.c.id == person_id,
                                  Person.__table__.c.id.in_(gift_recipients())).correlate(Gift))


def gift_reference_visible(gift_ids: Select, kind, identifier) -> ColumnElement[bool]:
    items = ListItem.__table__
    item_ids = select(items.c.id).where(items.c.gift_id.in_(gift_ids)).correlate(None)
    return or_(kind != "gift", identifier.in_(gift_ids)) & or_(
        kind != "list_item", identifier.in_(item_ids)
    )


def scope_gift_reads(
    session: AsyncSession, user_id: int, person_id: int | None = None
) -> None:
    session.info["gift_viewer_id"] = user_id
    session.info["gift_viewer_person_id"] = person_id


@event.listens_for(Session, "do_orm_execute")
def filter_gift_reads(state: ORMExecuteState) -> None:
    user_id = state.session.info.get("gift_viewer_id")
    if (
        user_id is None
        or not state.is_select
        or not state.is_orm_statement
        or state.is_column_load
        or state.execution_options.get("gift_write_receipt")
    ):
        return
    recipients = recipient_ids_for(user_id, state.session.info.get("gift_viewer_person_id"))
    gift_ids = _visible_gift_ids(recipients)
    state.statement = state.statement.options(
        with_loader_criteria(
            Gift, visible_gift_predicate(recipients), propagate_to_loaders=False
        ),
        with_loader_criteria(ListItem, ListItem.gift_id.in_(gift_ids), propagate_to_loaders=False),
        with_loader_criteria(
            GiftStore, GiftStore.gift_id.in_(gift_ids), propagate_to_loaders=False
        ),
        with_loader_criteria(
            ActivityLog,
            gift_reference_visible(gift_ids, ActivityLog.entity_type, ActivityLog.entity_id),
            propagate_to_loaders=False,
        ),
        with_loader_criteria(
            Comment,
            gift_reference_visible(gift_ids, Comment.parent_type, Comment.parent_id),
            propagate_to_loaders=False,
        ),
        with_loader_criteria(
            EntityBudget,
            gift_reference_visible(gift_ids, EntityBudget.entity_type, EntityBudget.entity_id),
            propagate_to_loaders=False,
        ),
    )


async def gift_is_visible(
    session: AsyncSession, gift_id: int, user_id: int, person_id: int | None = None
) -> bool:
    viewer_exists = (
        exists(select(User.id).where(User.id == user_id)) if person_id is None
        else exists(select(Person.id).where(Person.id == person_id))
    )
    return bool(
        await session.scalar(
            select(
                viewer_exists & exists(
                    select(1)
                    .select_from(Gift.__table__)
                    .where(Gift.id == gift_id,
                           visible_gift_predicate(recipient_ids_for(user_id, person_id)))
                )
            ).execution_options(gift_write_receipt=True)
        )
    )


async def gift_parent_is_visible(session: AsyncSession, kind: str, identifier: int) -> bool:
    user_id = session.info.get("gift_viewer_id")
    if user_id is None or kind not in {"gift", "list_item"}:
        return True
    model = Gift if kind == "gift" else ListItem
    return await session.scalar(select(model.id).where(model.id == identifier)) is not None

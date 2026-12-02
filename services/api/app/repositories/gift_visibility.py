"""Shared SQL policy for recipient-scoped gift reads."""

from collections.abc import Collection

from sqlalchemy import event, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session, aliased, with_loader_criteria
from sqlalchemy.sql import CompoundSelect, Select
from sqlalchemy.sql.elements import ColumnElement

from app.models.activity import ActivityLog
from app.models.comment import Comment
from app.models.entity_budget import EntityBudget
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.list import List
from app.models.list_item import ListItem
from app.models.occurrence import OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.store import GiftStore
from app.repositories.placement_status import standalone_status


def recipient_ids_for(user_id: int) -> CompoundSelect:
    """Resolve the current claim, or all unclaimed people, in the read statement."""
    bindings = PersonBinding.__table__
    people = Person.__table__
    own = select(bindings.c.person_id).where(bindings.c.user_id == user_id).correlate(None)
    claimed = select(bindings.c.person_id).correlate(None)
    candidates = select(people.c.id).where(~exists(own), people.c.id.not_in(claimed))
    return own.union_all(candidates)


def visible_gift_predicate(
    recipient_ids: Collection[int] | Select | CompoundSelect,
    gift=Gift,
) -> ColumnElement[bool]:
    """Select received gifts and gifts unrelated to any protected recipient."""
    recipients = tuple(recipient_ids) if isinstance(recipient_ids, Collection) else recipient_ids
    links = GiftPerson.__table__
    items = ListItem.__table__
    lists = List.__table__
    placements = OccurrenceGift.__table__
    envelopes = RecipientEnvelope.__table__
    direct = exists(
        select(1).where(
            links.c.gift_id == gift.id,
            links.c.person_id.in_(recipients),
            links.c.role == GiftPersonRole.RECIPIENT,
        )
    ).correlate(gift)
    list_gifts = (
        select(1)
        .select_from(items.join(lists, lists.c.id == items.c.list_id))
        .where(
            items.c.gift_id == gift.id,
            lists.c.person_id.in_(recipients),
        )
    )
    list_owned = exists(list_gifts).correlate(gift)
    placed = exists(
        select(1)
        .select_from(placements.join(envelopes, envelopes.c.id == placements.c.envelope_id))
        .where(
            placements.c.gift_id == gift.id,
            envelopes.c.person_id.in_(recipients),
        )
    ).correlate(gift)
    return or_(standalone_status(gift) == GiftStatus.RECEIVED.value, ~(direct | list_owned | placed))


def _visible_gift_ids(user_id: int) -> Select:
    # Criteria target the base mapper, so the aliased policy subquery stays independent.
    gift = aliased(Gift)
    return (
        select(gift.id)
        .where(visible_gift_predicate(recipient_ids_for(user_id), gift))
        .correlate(None)
    )


def gift_reference_visible(gift_ids: Select, kind, identifier) -> ColumnElement[bool]:
    items = ListItem.__table__
    item_ids = select(items.c.id).where(items.c.gift_id.in_(gift_ids)).correlate(None)
    return or_(kind != "gift", identifier.in_(gift_ids)) & or_(
        kind != "list_item", identifier.in_(item_ids)
    )


def scope_gift_reads(session: AsyncSession, user_id: int) -> None:
    session.info["gift_viewer_id"] = user_id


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
    gift_ids = _visible_gift_ids(user_id)
    state.statement = state.statement.options(
        with_loader_criteria(
            Gift, visible_gift_predicate(recipient_ids_for(user_id)), propagate_to_loaders=False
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


async def gift_is_visible(session: AsyncSession, gift_id: int, user_id: int) -> bool:
    return bool(
        await session.scalar(
            select(
                exists(
                    select(1)
                    .select_from(Gift.__table__)
                    .where(Gift.id == gift_id, visible_gift_predicate(recipient_ids_for(user_id)))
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

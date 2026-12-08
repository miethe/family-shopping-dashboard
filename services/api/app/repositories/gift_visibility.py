"""Shared SQL policy for recipient-scoped gift reads."""

from collections.abc import Collection
from functools import wraps

from sqlalchemy import delete, event, exists, insert, or_, select, union_all
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session, aliased, with_loader_criteria
from sqlalchemy.sql import CompoundSelect, Select
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import settings
from app.core.exceptions import AppException, ForbiddenError, NotFoundError
from app.models.activity import ActivityLog
from app.models.brand import Brand
from app.models.comment import Comment
from app.models.entity_budget import EntityBudget
from app.models.gift import Gift
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import (
    GiftPurchaseAccount,
    GiftRecipientHold,
    GiftReveal,
    GiftRevealKeep,
    LegacyRevealReview,
)
from app.models.list import List
from app.models.list_item import ListItem
from app.models.occurrence import OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.store import GiftStore, Store
from app.models.user import User
from app.repositories.person_binding import recipient_ids_for, verified_person_ids


def gift_recipients(gift=Gift):
    """Recipient relationships through direct links, lists and event placements."""
    links = GiftPerson.__table__
    items = ListItem.__table__
    lists = List.__table__
    placements = OccurrenceGift.__table__
    envelopes = RecipientEnvelope.__table__
    holds = GiftRecipientHold.__table__
    wish = Gift.__table__.alias()
    return union_all(
        select(links.c.person_id).where(
            links.c.gift_id == gift.id, links.c.role == GiftPersonRole.RECIPIENT,
        ).correlate(gift),
        select(lists.c.person_id).select_from(items.join(lists)).where(
            items.c.gift_id == gift.id, lists.c.person_id.is_not(None),
        ).correlate(gift),
        select(envelopes.c.person_id).select_from(placements.join(envelopes)).where(
            placements.c.gift_id == gift.id,
        ).correlate(gift),
        select(holds.c.person_id).where(holds.c.gift_id == gift.id).correlate(gift),
        select(wish.c.creator_wish["person_id"].as_integer()).where(
            wish.c.id == gift.id, wish.c.creator_wish["person_id"].as_integer().is_not(None),
        ).correlate(gift),
    )


def account_person_ids(user_id: int, person_id: int | None = None):
    if person_id is not None:
        return (person_id,)
    # A retained claim can restrict visibility, but cannot verify purchaser identity.
    return select(PersonBinding.person_id).where(PersonBinding.user_id == user_id).correlate(None)


def visible_gift_predicate(
    recipient_ids: Collection[int] | Select | CompoundSelect,
    gift=Gift,
    *,
    user_id: int | None = None,
    person_id: int | None = None,
) -> ColumnElement[bool]:
    """Apply recipient protection before considering account provenance."""
    recipients = tuple(recipient_ids) if isinstance(recipient_ids, Collection) else recipient_ids
    people = Person.__table__
    reveals = GiftReveal.__table__
    protects_person = people.c.id.in_(recipients)
    if user_id is not None:
        is_creator = gift.creator_user_id == user_id
        provenance = or_(
            is_creator, has_purchase_record(gift, user_id), is_verified_purchaser(gift, user_id),
        ).is_(True)
        account_people = account_person_ids(user_id, person_id)
        is_own_recipient = people.c.id.in_(account_people)
        if person_id is None:
            is_own_recipient |= ~exists(account_people) | (is_creator & (
                people.c.id == gift.creator_wish["person_id"].as_integer()
            ))
        protects_person = is_own_recipient | (protects_person & ~provenance)
    return ~exists(
        select(1)
        .where(
            protects_person,
            people.c.id.in_(gift_recipients(gift)),
            ~exists(select(1).where(
                reveals.c.gift_id == gift.id, reveals.c.person_id == people.c.id,
            ).correlate(gift, people)),
        )
        .correlate(gift)
    )


def has_purchase_record(gift, user_id: int):
    purchases = GiftPurchaseAccount.__table__
    return exists(select(1).where(
        purchases.c.gift_id == gift.id, purchases.c.user_id == user_id,
    ).correlate(gift))


async def record_purchase_account(session: AsyncSession, gift_id: int, user_id: int | None):
    if user_id is not None:
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
        await session.execute(
            insert(GiftPurchaseAccount).values(gift_id=gift_id, user_id=user_id)
            .on_conflict_do_nothing()
        )


async def hold_removed_recipients(session: AsyncSession, pairs: Select) -> None:
    """Keep a surprise protected when a non-owner removes a recipient relationship.

    ``pairs`` selects ``(gift_id, person_id)`` for the recipient inputs being removed. A pair
    on an unrevealed legacy reveal candidate gets a private hold, which participates in the
    shared visibility and owner review predicates. The owner's own removals write nothing.
    Call under the gift lock, so the reveal check is a fresh read after any decision committed.
    """
    owner_id = settings.HOUSEHOLD_OWNER_USER_ID
    if owner_id is not None and session.info.get("gift_viewer_id") == owner_id:
        return
    removed = pairs.subquery()
    gifts = Gift.__table__
    reveals = GiftReveal.__table__
    held = select(removed.c.gift_id, removed.c.person_id).join(
        gifts, gifts.c.id == removed.c.gift_id
    ).where(
        gifts.c.legacy_reveal_candidate.is_(True),
        ~exists().where(
            reveals.c.gift_id == removed.c.gift_id, reveals.c.person_id == removed.c.person_id,
        ),
    )
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    await session.execute(
        insert(GiftRecipientHold.__table__).from_select(["gift_id", "person_id"], held)
        .on_conflict_do_nothing()
    )


def is_verified_purchaser(gift, user_id: int):
    people = verified_person_ids(user_id)
    links = GiftPerson.__table__
    return or_(
        gift.purchaser_id.in_(people),
        exists(select(1).where(
            links.c.gift_id == gift.id,
            links.c.person_id.in_(people),
            links.c.role == GiftPersonRole.PURCHASER,
        ).correlate(gift)),
    )


def viewer_gift_predicate(user_id: int, person_id: int | None, gift=Gift):
    return visible_gift_predicate(
        recipient_ids_for(user_id, person_id), gift, user_id=user_id, person_id=person_id
    )


def creator_wish_visible(user_id: int, person_id: int | None, gift=Gift):
    recipient = gift.creator_wish["person_id"].as_integer()
    same_viewer = recipient.is_not(None) if person_id is None else recipient == person_id
    return (
        (gift.creator_user_id == user_id) & same_viewer
        & gift.creator_wish["deleted"].as_boolean().is_not(True)
    )


def masked_wish_predicate(user_id: int, person_id: int | None, gift=Gift):
    return creator_wish_visible(user_id, person_id, gift) & ~viewer_gift_predicate(
        user_id, person_id, gift
    )


def with_creator_wishes(read):
    """Opt in only where the response explicitly serializes the creator's projection."""
    @wraps(read)
    async def wrapped(self, *args, **kwargs):
        if "gift_viewer_id" not in self.session.info:
            return await read(self, *args, **kwargs)
        previous = self.session.info.get("include_creator_wishes", False)
        self.session.info["include_creator_wishes"] = True
        try:
            return await read(self, *args, **kwargs)
        finally:
            self.session.info["include_creator_wishes"] = previous
    return wrapped


def _gift_ids_matching(predicate, user_id: int, person_id: int | None) -> Select:
    gift = aliased(Gift)
    return select(gift.id).where(predicate(user_id, person_id, gift)).correlate(None)


def _wish_item_visible(item, user_id: int, wish_ids: Select):
    return (
        item.creator_wish["user_id"].as_integer() == user_id
    ) & item.gift_id.in_(wish_ids)


async def masked_wish_ids(session: AsyncSession, gift_ids: Collection[int]) -> set[int]:
    if "gift_viewer_id" not in session.info or not gift_ids:
        return set()
    user_id = session.info["gift_viewer_id"]
    person_id = session.info.get("gift_viewer_person_id")
    return set(await session.scalars(
        select(Gift.id).where(
            Gift.id.in_(gift_ids),
            masked_wish_predicate(user_id, person_id),
        ).execution_options(gift_write_receipt=True)
    ))


def catalog_entry_visible(model, user_id: int, gift_ids: Select):
    if model is Brand:
        gifts = Gift.__table__
        used = exists(select(1).where(gifts.c.brand_id == model.id, gifts.c.id.in_(gift_ids)))
    else:
        links = GiftStore.__table__
        used = exists(select(1).where(links.c.store_id == model.id, links.c.gift_id.in_(gift_ids)))
    return or_(model.shared.is_(True), model.creator_user_id == user_id, used.correlate(model))


def _legacy_pair_decided(gift=Gift, person=Person):
    reveals = GiftReveal.__table__
    keeps = GiftRevealKeep.__table__
    return or_(
        exists(select(1).where(reveals.c.gift_id == gift.id, reveals.c.person_id == person.id)),
        exists(select(1).where(keeps.c.gift_id == gift.id, keeps.c.person_id == person.id)),
    )


async def legacy_reveal_candidates(session: AsyncSession):
    """Undecided (gift, recipient) pairs. Runs under the owner's gift scope, so a gift
    concealed from the owner never appears here."""
    return (await session.execute(
        select(Gift.id, Person.id, Gift.name, Person.display_name)
        .join(Person, Person.id.in_(gift_recipients()))
        .where(Gift.legacy_reveal_candidate.is_(True), ~_legacy_pair_decided())
        .order_by(Gift.id, Person.id)
    )).all()


async def decide_legacy_reveal(
    session: AsyncSession, gift_id: int, person_id: int, actor_id: int, *, reveal: bool,
) -> None:
    """Record the owner's decision for one legacy candidate pair. Idempotent per decision.

    The caller has already proven the actor is the household owner. Nothing here writes to
    the household activity feed: the audit row lives in ``legacy_reveal_reviews``, whose key
    no household member can read, so a decision changes nothing a recipient can fetch.
    """
    await _lock_visible_pair(session, gift_id, person_id, candidate_only=True)
    if reveal:
        await _review_reveal(session, gift_id, person_id, actor_id)
    elif await _pair_revealed(session, gift_id, person_id):
        raise AppException(
            code="ALREADY_REVEALED", status_code=409,
            message="This gift is already revealed to that person",
        )
    elif not await session.scalar(select(exists().where(
        GiftRevealKeep.__table__.c.gift_id == gift_id,
        GiftRevealKeep.__table__.c.person_id == person_id,
    ))):
        await session.execute(
            insert(GiftRevealKeep.__table__).values(gift_id=gift_id, person_id=person_id)
        )
        _audit_review(session, gift_id, person_id, actor_id, "keep_hidden")
    await session.commit()


async def reveal_gift(session: AsyncSession, gift_id: int, person_id: int, actor_id: int) -> None:
    name, legacy = await _lock_visible_pair(session, gift_id, person_id)
    if legacy:
        # A legacy candidate is the owner's review decision, whichever route asks for it,
        # and it stays private: no household activity, so no id moves in anyone's feed.
        if actor_id != settings.HOUSEHOLD_OWNER_USER_ID:
            raise ForbiddenError(message="Only the household owner can reveal this older gift")
        await _review_reveal(session, gift_id, person_id, actor_id)
        await session.commit()
        return
    if actor_id != settings.HOUSEHOLD_OWNER_USER_ID:
        purchaser = await session.scalar(
            select(Gift.id).where(
                Gift.id == gift_id,
                or_(has_purchase_record(Gift, actor_id), is_verified_purchaser(Gift, actor_id)),
            )
        )
        if purchaser is None:
            raise ForbiddenError(message="Only the owner or a recorded purchaser can reveal this gift")
    if await _apply_reveal(session, gift_id, person_id):
        session.add(ActivityLog(
            action="GIFT_REVEALED", actor_id=actor_id, entity_type="gift", entity_id=gift_id,
            entity_name=name, extra_data={"person_id": person_id},
        ))
    await session.commit()


def _visible_pair(gift_id: int, person_id: int, *, candidate_only: bool):
    """One statement under the viewer's gift scope: a missing gift, a gift hidden from the
    viewer and a non-recipient all return no row through this same query."""
    query = select(Gift.name, Gift.legacy_reveal_candidate).where(
        Gift.id == gift_id, person_id_in_gift(person_id)
    )
    if candidate_only:
        query = query.where(Gift.legacy_reveal_candidate.is_(True))
    return query


async def _lock_visible_pair(
    session: AsyncSession, gift_id: int, person_id: int, *, candidate_only: bool = False,
) -> tuple[str, bool]:
    """Resolve the pair through the viewer's scope first, then lock the gift and recheck.

    The recheck is a fresh statement after the lock, so on PostgreSQL it reads recipient
    links committed by a concurrent detach while this request waited for the lock.

    The lock is FOR NO KEY UPDATE: it still conflicts with the FOR UPDATE that detach and
    other gift writers take, but not with the key-share lock a foreign-key check takes, so a
    recipient's own list change that inserts a privacy hold never waits on a decision.
    Returns the gift name and whether it is a legacy reveal candidate.
    """
    pair = _visible_pair(gift_id, person_id, candidate_only=candidate_only)
    if (await session.execute(pair)).first() is None:
        raise NotFoundError(message="Gift or recipient not found")
    gifts = Gift.__table__
    await session.execute(
        select(gifts.c.id).where(gifts.c.id == gift_id).with_for_update(key_share=True)
    )
    row = (await session.execute(pair)).first()
    if row is None:
        raise NotFoundError(message="Gift or recipient not found")
    return row.name, row.legacy_reveal_candidate


async def _pair_revealed(session: AsyncSession, gift_id: int, person_id: int) -> bool:
    reveals = GiftReveal.__table__
    return bool(await session.scalar(select(exists().where(
        reveals.c.gift_id == gift_id, reveals.c.person_id == person_id,
    ))))


async def _apply_reveal(session: AsyncSession, gift_id: int, person_id: int) -> bool:
    """The one reveal transition for every route. Caller holds the gift lock.

    Always clears a keep-hidden decision (also on a retry of an existing reveal), so a pair
    is never both revealed and kept. Returns whether a new reveal was stored.
    """
    keeps = GiftRevealKeep.__table__
    await session.execute(
        delete(keeps).where(keeps.c.gift_id == gift_id, keeps.c.person_id == person_id)
    )
    if await _pair_revealed(session, gift_id, person_id):
        return False
    await session.execute(
        insert(GiftReveal.__table__).values(gift_id=gift_id, person_id=person_id)
    )
    return True


async def _review_reveal(session: AsyncSession, gift_id: int, person_id: int, actor_id: int):
    """Private reveal of a legacy pair: shared transition plus the review audit only."""
    if await _apply_reveal(session, gift_id, person_id):
        _audit_review(session, gift_id, person_id, actor_id, "reveal")


def _audit_review(session: AsyncSession, gift_id: int, person_id: int, actor_id: int, decision):
    session.add(LegacyRevealReview(
        gift_id=gift_id, person_id=person_id, actor_id=actor_id, decision=decision,
    ))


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
    person_id = state.session.info.get("gift_viewer_person_id")
    gift_ids = _gift_ids_matching(viewer_gift_predicate, user_id, person_id)
    wish_ids = _gift_ids_matching(creator_wish_visible, user_id, person_id)
    gift_visible = viewer_gift_predicate(user_id, person_id)
    item_visible = ListItem.gift_id.in_(gift_ids)
    items = ListItem.__table__
    visible_item_row = items.c.gift_id.in_(gift_ids)
    if state.session.info.get("include_creator_wishes"):
        gift_visible |= creator_wish_visible(user_id, person_id)
        item_visible |= _wish_item_visible(ListItem, user_id, wish_ids)
        visible_item_row |= _wish_item_visible(items.c, user_id, wish_ids)
    visible_items = exists(
        select(1).where(items.c.list_id == List.id, visible_item_row).correlate(List)
    )
    state.statement = state.statement.options(
        with_loader_criteria(
            Gift, gift_visible, propagate_to_loaders=False
        ),
        with_loader_criteria(
            Brand, catalog_entry_visible(Brand, user_id, gift_ids), propagate_to_loaders=False
        ),
        with_loader_criteria(
            Store, catalog_entry_visible(Store, user_id, gift_ids), propagate_to_loaders=False
        ),
        with_loader_criteria(
            List,
            or_(List.generated_for_gift.is_(False), List.user_id == user_id, visible_items),
            propagate_to_loaders=False,
        ),
        with_loader_criteria(ListItem, item_visible, propagate_to_loaders=False),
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
            or_(
                gift_reference_visible(gift_ids, Comment.parent_type, Comment.parent_id),
                (Comment.author_id == user_id) & or_(
                    (Comment.parent_type == "gift")
                    & Comment.parent_id.in_(wish_ids),
                    (Comment.parent_type == "list_item") & Comment.parent_id.in_(
                        select(items.c.id).where(_wish_item_visible(items.c, user_id, wish_ids))
                    ),
                ),
            ),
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
                           viewer_gift_predicate(user_id, person_id))
                )
            ).execution_options(gift_write_receipt=True)
        )
    )


async def gift_parent_is_visible(
    session: AsyncSession, kind: str, identifier: int, *, attaching: bool = False,
) -> bool:
    user_id = session.info.get("gift_viewer_id")
    if user_id is None or kind not in {"gift", "list_item"}:
        return True
    model = Gift if kind == "gift" else ListItem
    query = select(model.id).where(model.id == identifier)
    if attaching and kind == "gift":
        # Protect polymorphic references from racing a compensating gift delete.
        query = query.with_for_update(read=True, key_share=True)
    return await session.scalar(query) is not None

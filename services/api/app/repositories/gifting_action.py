"""Scoped action reads and the atomic receipt, placement and gift writes."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Integer,
    delete,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base
from app.core.exceptions import AppException, ForbiddenError, NotFoundError
from app.models.comment import Comment
from app.models.entity_budget import EntityBudget
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftPurchaseAccount, GiftRecipientHold, GiftReveal
from app.models.gifting_action import GiftingActionReceipt
from app.models.list_item import ListItem
from app.models.occasion import Occasion
from app.models.occurrence import (
    Occurrence,
    OccurrenceGift,
    OccurrenceGroup,
    OccurrenceGroupMember,
    RecipientEnvelope,
)
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.store import GiftStore
from app.models.tag import gift_tags
from app.models.user import User
from app.repositories.envelope_handles import write_envelope
from app.repositories.gift_visibility import record_purchase_account
from app.repositories.gifting import GiftingRepository
from app.repositories.person_binding import verified_person_ids
from app.repositories.placement_status import synced_metadata


class GiftingActionRepository(GiftingRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session)
        self.postgres = session.get_bind().dialect.name == "postgresql"

    def require_viewer(self, actor_id: int) -> None:
        scope = self.session.info
        if (
            scope.get("gift_viewer_id") != actor_id
            or scope.get("gift_viewer_person_id") is not None
        ):
            raise ForbiddenError(message="A scoped human session is required")

    @asynccontextmanager
    async def transaction(self, actor_id: int):
        self.require_viewer(actor_id)
        try:
            # Serialize request keys while allowing foreign-key checks during binding edits.
            if not await self.session.scalar(
                select(User.id).where(User.id == actor_id).with_for_update(key_share=True)
            ):
                raise NotFoundError()
            yield await self.require_verified_binding(actor_id, lock=True)
            await self.session.commit()
        except DBAPIError as exc:
            await self.session.rollback()
            if getattr(exc.orig, "sqlstate", None) in {
                "40001",
                "40P01",
                "55P03",
            }:
                raise AppException(
                    "GIFTING_ACTION_RETRYABLE",
                    "Gifting is temporarily busy. Retry the same action.",
                    409,
                ) from None
            if isinstance(exc, IntegrityError):
                raise AppException(
                    "CONFLICT", "The gifting state changed. Preview again.", 409
                ) from None
            raise
        except Exception:
            await self.session.rollback()
            raise

    def revision(self, model):
        if self.postgres:
            # xmin changes on every row write, including same-value edits and
            # catalog updates that intentionally preserve visible timestamps.
            return literal_column(f"{model.__tablename__}.xmin::text")
        return model.updated_at

    async def require_verified_binding(self, actor_id: int, *, lock: bool):
        query = select(PersonBinding.person_id, PersonBinding.verified).where(
            PersonBinding.user_id == actor_id, PersonBinding.verified.is_(True)
        )
        if self.postgres:
            query = query.add_columns(self.revision(PersonBinding))
        if lock:
            query = query.with_for_update(read=True)
        row = (await self.session.execute(query)).one_or_none()
        if row is None:
            raise NotFoundError(message="Verified recipient binding not found")
        return tuple(row)

    async def target(self, occurrence_id: int, person_id: int, actor_id: int, *, lock: bool):
        account_people = verified_person_ids(actor_id)
        query = (
            select(
                Occurrence,
                Occasion.name,
                RecipientEnvelope,
                Person.display_name,
                self.revision(Occurrence),
                self.revision(RecipientEnvelope),
            )
            .join(Occasion, Occasion.id == Occurrence.occasion_id)
            .join(RecipientEnvelope, RecipientEnvelope.occurrence_id == Occurrence.id)
            .join(Person, Person.id == RecipientEnvelope.person_id)
            .where(
                Occurrence.id == occurrence_id,
                Person.id == person_id,
                exists(account_people),
                Person.id.not_in(account_people),
                or_(
                    RecipientEnvelope.planned,
                    RecipientEnvelope.money_allowance.is_not(None),
                    RecipientEnvelope.count_allowance.is_not(None),
                ),
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update(of=RecipientEnvelope, nowait=True)
        row = (await self.session.execute(query)).one_or_none()
        if row is None:
            raise NotFoundError(message="Planned recipient not found")
        return row

    async def plan_event(self, occurrence_id: int):
        query = (
            select(Occurrence, Occasion.name, self.revision(Occurrence))
            .join(Occasion, Occasion.id == Occurrence.occasion_id)
            .where(Occurrence.id == occurrence_id)
            .execution_options(populate_existing=True)
        )
        row = (await self.session.execute(query)).one_or_none()
        if row is None:
            raise NotFoundError(message="Occurrence not found")
        return row

    async def plan_person(self, occurrence_id: int, person_id: int, actor_id: int, *, lock: bool):
        person_query = (
            select(Person, self.revision(Person))
            .where(Person.id == person_id, Person.id.not_in(verified_person_ids(actor_id)))
            .execution_options(populate_existing=True)
        )
        if lock:
            person_query = person_query.with_for_update(of=Person, nowait=True)
        person_row = (await self.session.execute(person_query)).one_or_none()
        if person_row is None:
            raise NotFoundError(message="Recipient not found")
        envelope_query = (
            select(RecipientEnvelope, self.revision(RecipientEnvelope))
            .where(
                RecipientEnvelope.occurrence_id == occurrence_id,
                RecipientEnvelope.person_id == person_id,
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            envelope_query = envelope_query.with_for_update(nowait=True)
        return person_row, (await self.session.execute(envelope_query)).one_or_none()

    async def lock_recipient_names(self):
        if self.postgres:
            await self.session.execute(
                text("LOCK TABLE persons IN SHARE ROW EXCLUSIVE MODE NOWAIT")
            )

    async def matching_people(self, name: str):
        rows = await self.session.execute(select(Person.id, Person.display_name))
        return [
            person_id
            for person_id, display_name in rows
            if display_name.strip().casefold() == name.casefold()
        ]

    async def add_plan_person(self, name: str):
        person = Person(display_name=name)
        self.session.add(person)
        await self.session.flush()
        return person

    async def flush_plan(self):
        await self.session.flush()

    async def write_plan_envelope(self, occurrence_id, person_id, target):
        envelope = RecipientEnvelope.__table__
        insert = pg_insert if self.postgres else sqlite_insert
        plan = insert(envelope).values(
            occurrence_id=occurrence_id, person_id=person_id, planned=True, count_allowance=target
        )
        plan = plan.on_conflict_do_update(
            index_elements=[envelope.c.occurrence_id, envelope.c.person_id],
            set_={"planned": True, "count_allowance": target, "updated_at": func.now()},
            where=or_(~envelope.c.planned, envelope.c.count_allowance.is_distinct_from(target)),
        )

        async def write():
            await self.session.execute(plan)

        await write_envelope(self.session, write)

    async def plan_placements(self, actor_id: int, envelope_id: int | None):
        # A bound NULL matches no placements and keeps the same SQL for both plan paths.
        return await self.action_placements(actor_id, envelope_id=literal(envelope_id, Integer))

    async def remove_plan_person(self, person, envelope):
        # A gift, profile or list added after creation must survive an undo attempt.
        checks = []
        for table in Base.metadata.tables.values():
            for foreign_key in table.foreign_keys:
                if foreign_key.column.table is Person.__table__:
                    condition = foreign_key.parent == person.id
                    if table is RecipientEnvelope.__table__:
                        condition &= table.c.id != envelope.id
                    checks.append(exists().where(condition))
        # Polymorphic comments and budgets do not have a person's foreign key.
        for table, type_column in (
            (Comment.__table__, Comment.__table__.c.parent_type),
            (EntityBudget.__table__, EntityBudget.__table__.c.entity_type),
        ):
            identifier = table.c.parent_id if table is Comment.__table__ else table.c.entity_id
            checks.append(exists().where(type_column == "person", identifier == person.id))
        if await self.session.scalar(select(or_(*checks))):
            raise AppException("CONFLICT", "This recipient is now used elsewhere", 409)
        items = OccurrenceGift.__table__.c
        if await self.session.scalar(select(exists().where(items.envelope_id == envelope.id))):
            # The same words as any other use: the blocker may be a gift hidden from the actor.
            raise AppException("CONFLICT", "This recipient is now used elsewhere", 409)
        await self.delete_envelope(envelope.id)
        await self.session.execute(
            delete(Person.__table__).where(Person.__table__.c.id == person.id)
        )

    async def remove_plan_envelope(self, envelope, actor_id: int):
        if await self.action_placements(actor_id, envelope_id=envelope.id):
            raise AppException("CONFLICT", "This plan now has gifts and could not be undone", 409)
        items = OccurrenceGift.__table__.c
        if await self.session.scalar(select(exists().where(items.envelope_id == envelope.id))):
            # Only gifts hidden from the actor remain. Refusing would disclose them, so clear
            # the plan and leave the unplanned envelope that a hidden gift creates by itself.
            envelope.planned = False
            envelope.count_allowance = None
            envelope.money_allowance = None
            return
        await self.delete_envelope(envelope.id)

    async def delete_envelope(self, envelope_id: int):
        await self.session.execute(
            delete(RecipientEnvelope.__table__).where(
                RecipientEnvelope.__table__.c.id == envelope_id
            )
        )

    async def mark_action_bought(self, row, actor_id, price):
        item, gift, _, _ = row
        item.phase = "bought"
        if price is not None:
            item.unit_price = price
        item.updated_at = datetime.now(UTC)
        await record_purchase_account(self.session, gift.id, actor_id)
        await self._write_catalog_status(gift.id, GiftStatus.PURCHASED, synced_metadata(gift))
        await self.session.flush()

    async def restore_action_idea(self, row, actor_id, previous):
        item, gift, _, _ = row
        item.phase = "considering"
        item.unit_price = previous["price"]
        item.updated_at = datetime.now(UTC)
        await self._write_catalog_status(
            gift.id, GiftStatus(previous["status"]), previous["metadata"]
        )
        if not previous["was_purchaser"]:
            account = GiftPurchaseAccount.__table__
            await self.session.execute(
                delete(account).where(account.c.gift_id == gift.id, account.c.user_id == actor_id)
            )

    async def action_placements(
        self, actor_id: int, *, lock: bool = False, envelope_id=None, placement_id=None
    ):
        query = self.placement_query(
            actor_id,
            envelope_id=envelope_id,
            placement_id=placement_id,
        ).add_columns(self.revision(OccurrenceGift), self.revision(Gift))
        if lock:
            query = query.with_for_update(of=(Gift, OccurrenceGift), nowait=True)
        return (await self.session.execute(query.execution_options(populate_existing=True))).all()

    async def receipt(self, actor_id: int, *, request_id=None, receipt_id=None):
        query = select(GiftingActionReceipt).where(GiftingActionReceipt.actor_id == actor_id)
        key = (
            GiftingActionReceipt.request_id == request_id
            if request_id is not None
            else (GiftingActionReceipt.id == receipt_id)
        )
        return await self.session.scalar(query.where(key).execution_options(populate_existing=True))

    async def create_action_gift(self, actor_id, envelope, action):
        gift = Gift(
            name=action.name,
            creator_user_id=actor_id,
            price=action.unit_price,
            quantity=action.quantity,
            status=GiftStatus.PURCHASED if action.phase == "bought" else GiftStatus.IDEA,
        )
        if gift.status == GiftStatus.IDEA:
            gift.extra_data = synced_metadata(gift)
        self.session.add(gift)
        await self.session.flush()
        item = OccurrenceGift(
            gift_id=gift.id,
            envelope_id=envelope.id,
            phase=action.phase,
            unit_price=action.unit_price,
            quantity=action.quantity,
        )
        self.session.add_all(
            [
                item,
                GiftPerson(
                    gift_id=gift.id, person_id=envelope.person_id, role=GiftPersonRole.RECIPIENT
                ),
            ]
        )
        if action.phase == "bought":
            await record_purchase_account(self.session, gift.id, actor_id)
        await self.session.flush()
        return item

    def add_receipt(
        self,
        actor_id,
        request,
        item,
        confirmation_digest,
        applied_revision,
        *,
        person_id=None,
        previous=None,
        occurrence_id=None,
    ):
        row = GiftingActionReceipt(
            id=uuid4(),
            actor_id=actor_id,
            request_id=request.request_id,
            action_type=request.action.type,
            occurrence_id=occurrence_id
            if occurrence_id is not None
            else request.action.occurrence_id,
            person_id=person_id if person_id is not None else request.action.person_id,
            gift_id=item.gift_id if item is not None else None,
            placement_id=item.id if item is not None else None,
            previous=previous,
            confirmation_digest=confirmation_digest,
            applied_revision=applied_revision,
        )
        self.session.add(row)
        return row

    async def owned_relationships(self, gift_id: int, person_id: int, actor_id: int, *, lock: bool):
        links = GiftPerson.__table__
        purchases = GiftPurchaseAccount.__table__
        link_revisions = self.revision(GiftPerson) if self.postgres else links.c.updated_at
        link_query = select(links.c.id, links.c.person_id, links.c.role, link_revisions).where(
            links.c.gift_id == gift_id,
            links.c.person_id == person_id,
            links.c.role == GiftPersonRole.RECIPIENT,
        )
        purchase_query = select(purchases.c.user_id).where(
            purchases.c.gift_id == gift_id, purchases.c.user_id == actor_id
        )
        if self.postgres:
            purchase_query = purchase_query.add_columns(self.revision(GiftPurchaseAccount))
        if lock:
            # Read the revisions after locking the owned rows through compensation.
            link_query = link_query.with_for_update()
            purchase_query = purchase_query.with_for_update()
        link_rows = await self.session.execute(link_query)
        purchase_rows = await self.session.execute(purchase_query)
        return [list(map(tuple, link_rows)), list(map(tuple, purchase_rows))]

    async def undo_safe(self, receipt):
        # Guard deletion using relationship existence only. Some dependents may
        # be private, and cascading a catalog delete would remove them too.
        gift_id = receipt.gift_id
        people = GiftPerson.__table__.c
        purchases = GiftPurchaseAccount.__table__.c
        checks = [
            exists().where(
                people.gift_id == gift_id,
                or_(
                    people.person_id != receipt.person_id,
                    people.role != GiftPersonRole.RECIPIENT,
                ),
            ),
            exists().where(purchases.gift_id == gift_id, purchases.user_id != receipt.actor_id),
            exists().where(
                OccurrenceGift.__table__.c.gift_id == gift_id,
                OccurrenceGift.__table__.c.id != receipt.placement_id,
            ),
            exists().where(
                Comment.__table__.c.parent_type == "gift", Comment.__table__.c.parent_id == gift_id
            ),
            exists().where(
                EntityBudget.__table__.c.entity_type == "gift",
                EntityBudget.__table__.c.entity_id == gift_id,
            ),
        ]
        for table in (
            ListItem.__table__,
            GiftStore.__table__,
            gift_tags,
            GiftReveal.__table__,
            GiftRecipientHold.__table__,
        ):
            checks.append(exists().where(table.c.gift_id == gift_id))
        return not await self.session.scalar(select(or_(*checks)))

    async def compensate(self, receipt):
        # Core deletes avoid ORM cascades. The scope, owned rows and current
        # revisions have been checked with locks held.
        gift_id = receipt.gift_id
        for table in (GiftPerson.__table__, GiftPurchaseAccount.__table__):
            await self.session.execute(delete(table).where(table.c.gift_id == gift_id))
        await self.session.execute(
            delete(OccurrenceGift.__table__).where(
                OccurrenceGift.__table__.c.id == receipt.placement_id
            )
        )
        await self.session.execute(delete(Gift.__table__).where(Gift.__table__.c.id == gift_id))
        receipt.undone_at = datetime.now(UTC)

    async def lock_event_names(self):
        if self.postgres:
            await self.session.execute(
                text("LOCK TABLE occasions, occurrences IN SHARE ROW EXCLUSIVE MODE")
            )

    async def matching_events(self, name, date):
        rows = await self.session.execute(
            select(Occasion.name)
            .join(Occurrence, Occurrence.occasion_id == Occasion.id)
            .where(Occurrence.date == date)
        )
        return any(label.strip().casefold() == name.casefold() for label in rows.scalars())

    async def add_action_event(self, action):
        occasion = Occasion(name=action.name, date=action.date, type=action.occasion_type)
        self.session.add(occasion)
        await self.session.flush()
        event = Occurrence(occasion_id=occasion.id, date=action.date)
        self.session.add(event)
        await self.session.flush()
        return event

    async def event_snapshot(self, event_id, *, lock=False):
        query = (
            select(Occurrence, Occasion, self.revision(Occurrence), self.revision(Occasion))
            .join(Occasion, Occasion.id == Occurrence.occasion_id)
            .where(Occurrence.id == event_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return (await self.session.execute(query)).one_or_none()

    async def event_is_empty(self, event, occasion):
        checks = []
        # Include even concealed dependents without describing them in a conflict.
        for table in Base.metadata.tables.values():
            for fk in table.foreign_keys:
                if fk.column.table is Occurrence.__table__:
                    checks.append(exists().where(fk.parent == event.id))
                elif fk.column.table is Occasion.__table__ and table is not Occurrence.__table__:
                    checks.append(exists().where(fk.parent == occasion.id))
        checks.append(
            exists().where(Occurrence.occasion_id == occasion.id, Occurrence.id != event.id)
        )
        for model, kind, identifier in (
            (Comment, "occurrence", event.id),
            (Comment, "occasion", occasion.id),
            (EntityBudget, "occurrence", event.id),
            (EntityBudget, "occasion", occasion.id),
        ):
            table = model.__table__.c
            type_col = table.parent_type if model is Comment else table.entity_type
            id_col = table.parent_id if model is Comment else table.entity_id
            checks.append(exists().where(type_col == kind, id_col == identifier))
        return not await self.session.scalar(select(or_(*checks)))

    async def remove_action_event(self, event, occasion):
        await self.session.execute(delete(Occurrence).where(Occurrence.id == event.id))
        await self.session.execute(delete(Occasion).where(Occasion.id == occasion.id))

    async def action_group(self, occurrence_id, name, *, lock=False):
        query = (
            select(OccurrenceGroup, self.revision(OccurrenceGroup))
            .where(
                OccurrenceGroup.occurrence_id == occurrence_id,
                OccurrenceGroup.name_key == name.casefold(),
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return (await self.session.execute(query)).one_or_none()

    async def group_member(self, group_id, person_id, *, lock=False):
        query = (
            select(OccurrenceGroupMember, self.revision(OccurrenceGroupMember))
            .where(
                OccurrenceGroupMember.group_id == group_id,
                OccurrenceGroupMember.person_id == person_id,
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return (await self.session.execute(query)).one_or_none()

    async def remove_action_member(self, group_id, person_id):
        await self.session.execute(
            delete(OccurrenceGroupMember).where(
                OccurrenceGroupMember.group_id == group_id,
                OccurrenceGroupMember.person_id == person_id,
            )
        )

    async def remove_empty_action_group(self, group_id):
        if not await self.session.scalar(
            select(exists().where(OccurrenceGroupMember.group_id == group_id))
        ):
            await self.session.execute(
                delete(OccurrenceGroup).where(OccurrenceGroup.id == group_id)
            )

    async def add_event_group(self, occurrence_id: int, name: str):
        group = OccurrenceGroup(
            occurrence_id=occurrence_id, name=name, name_key=name.casefold(), shape="per_person"
        )
        self.session.add(group)
        await self.session.flush()
        return group

    async def add_group_members(self, group_id: int, person_ids):
        self.session.add_all(
            OccurrenceGroupMember(group_id=group_id, person_id=person_id)
            for person_id in sorted(person_ids)
        )
        await self.session.flush()

    async def restore_prior_plan_revision(self, receipt, before, after):
        # A compensated interest write is the only change allowed between these versions.
        # Keep other edits protected by matching the complete prior plan revision.
        await self.session.execute(
            update(GiftingActionReceipt)
            .where(
                GiftingActionReceipt.actor_id == receipt.actor_id,
                GiftingActionReceipt.occurrence_id == receipt.occurrence_id,
                GiftingActionReceipt.person_id == receipt.person_id,
                GiftingActionReceipt.action_type.in_(
                    ["create_recipient", "plan_recipient", "set_budget"]
                ),
                GiftingActionReceipt.undone_at.is_(None),
                GiftingActionReceipt.applied_revision == before,
            )
            .values(applied_revision=after)
        )

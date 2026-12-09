"""All persistence for occurrence gifting; legacy catalog and lists remain reusable."""

from datetime import UTC, datetime

from sqlalchemy import delete, exists, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundError
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.group import Group, PersonGroup
from app.models.list import List, ListType, ListVisibility
from app.models.list_item import ListItem, ListItemStatus
from app.models.occasion import Occasion
from app.models.occurrence import (
    Occurrence,
    OccurrenceGift,
    OccurrenceGroup,
    OccurrenceGroupMember,
    RecipientEnvelope,
)
from app.models.person import Person, PersonOccasion
from app.models.person_binding import PersonBinding
from app.repositories.creator_wish import projected_field, remember_wish, remember_wish_item
from app.repositories.envelope_handles import insert_envelope
from app.repositories.gift_catalog import replace_gift_stores, require_brand, require_stores
from app.repositories.gift_visibility import (
    hold_removed_recipients,
    record_purchase_account,
    with_creator_wishes,
)
from app.repositories.placement_status import (
    STANDALONE_STATUS,
    STATUS_BY_PHASE,
    placement_source_visible,
    synced_metadata,
)


class GiftingRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def require(self, model, identifier):
        row = await self.session.scalar(select(model).where(model.id == identifier))
        if row is None:
            raise NotFoundError(message=f"{model.__name__} not found")
        return row

    async def save(self, row):
        self.session.add(row)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise AppException(
                "CONFLICT", "This record already exists or conflicts with its references", 409
            ) from None
        await self.session.refresh(row)
        return row

    async def occurrences(self):
        return (
            await self.session.execute(
                select(Occurrence, Occasion)
                .join(Occasion, Occasion.id == Occurrence.occasion_id)
                .order_by(Occurrence.date, Occurrence.id)
            )
        ).all()

    def own_person(self, user_id: int):
        person_id = self.session.info.get("gift_viewer_person_id")
        if person_id is not None:
            return Person.id == person_id
        return exists().where(
            PersonBinding.user_id == user_id, PersonBinding.person_id == Person.id,
            PersonBinding.verified.is_(True),
        )

    def visible_envelope(self, user_id: int):
        """Envelopes a viewer may see: planned or budgeted, or holding a placement they see.

        Envelope creation can come from a gift this viewer cannot see; such an incidental
        envelope is excluded in SQL so it is never fetched or serialized for the viewer.
        """
        # Uncorrelated: the viewer's visible placements are computed once per statement, not
        # re-evaluated per envelope row.
        visible_placement_envelopes = (
            self.placement_query(user_id)
            .with_only_columns(OccurrenceGift.envelope_id)
            .order_by(None)
        )
        return or_(
            RecipientEnvelope.planned,
            RecipientEnvelope.money_allowance.is_not(None),
            RecipientEnvelope.count_allowance.is_not(None),
            RecipientEnvelope.id.in_(visible_placement_envelopes),
        )

    async def envelopes(self, user_id: int):
        return (
            await self.session.execute(
                select(
                    RecipientEnvelope, Person, self.own_person(user_id),
                ).join(Person, Person.id == RecipientEnvelope.person_id)
                .where(self.visible_envelope(user_id))
                .order_by(Person.id)
            )
        ).all()

    async def closet_event(self, occurrence_id: int):
        row = (
            await self.session.execute(
                select(Occurrence, Occasion.name)
                .join(Occasion, Occasion.id == Occurrence.occasion_id)
                .where(Occurrence.id == occurrence_id)
            )
        ).one_or_none()
        if row is None:
            raise NotFoundError(message="Occurrence not found")
        return row

    async def closet_recipients(
        self, occurrence: Occurrence, user_id: int, *, include_candidates: bool = False
    ):
        own = self.own_person(user_id)
        linked = exists().where(
            PersonOccasion.occasion_id == occurrence.occasion_id,
            PersonOccasion.person_id == Person.id,
        )
        query = select(
            Person,
            RecipientEnvelope.id,
            own,
            linked,
            RecipientEnvelope.money_allowance,
            RecipientEnvelope.count_allowance,
            RecipientEnvelope.planned,
        ).outerjoin(
            RecipientEnvelope,
            (RecipientEnvelope.person_id == Person.id)
            & (RecipientEnvelope.occurrence_id == occurrence.id),
        )
        if not include_candidates:
            query = query.where(or_(own, RecipientEnvelope.id.is_not(None)))
        return (await self.session.execute(query)).all()

    async def occurrence_groups(self, occurrence_id: int):
        return (
            await self.session.execute(
                select(OccurrenceGroup, OccurrenceGroupMember.person_id)
                .outerjoin(
                    OccurrenceGroupMember, OccurrenceGroupMember.group_id == OccurrenceGroup.id
                )
                .where(OccurrenceGroup.occurrence_id == occurrence_id)
                .order_by(OccurrenceGroup.id)
            )
        ).all()

    async def legacy_groups(self):
        return (
            await self.session.execute(
                select(Group, PersonGroup.person_id)
                .join(PersonGroup, PersonGroup.group_id == Group.id)
                .order_by(Group.id)
            )
        ).all()

    async def create_occurrence_group(self, occurrence_id, data):
        occurrence = await self.session.scalar(
            select(Occurrence).where(Occurrence.id == occurrence_id).with_for_update()
        )
        if occurrence is None:
            raise NotFoundError(message="Occurrence not found")
        if occurrence.closed:
            raise AppException("CONFLICT", "Reopen the event to add a group", 409)
        if data.member_ids:
            known = await self.session.scalars(
                select(Person.id).where(Person.id.in_(data.member_ids))
            )
            if set(known) != data.member_ids:
                raise NotFoundError(message="Group member not found")
        group = OccurrenceGroup(
            occurrence_id=occurrence_id,
            name_key=data.name.casefold(),
            **data.model_dump(exclude={"member_ids"}),
        )
        self.session.add(group)
        try:
            await self.session.flush()
            self.session.add_all(
                OccurrenceGroupMember(group_id=group.id, person_id=person_id)
                for person_id in sorted(data.member_ids)
            )
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise AppException(
                "CONFLICT", "This group name is already used in the event", 409
            ) from None

    def placement_query(
        self, user_id: int, *, occurrence_id: int | None = None,
        placement_id: int | None = None, envelope_id: int | None = None,
    ):
        # Gift reads inherit the session's slice-1 ORM criteria.
        query = (
            select(OccurrenceGift, Gift)
            .join(Gift, Gift.id == OccurrenceGift.gift_id)
            .where(placement_source_visible(user_id))
            .order_by(OccurrenceGift.id)
        )
        if occurrence_id is not None:
            query = query.join(
                RecipientEnvelope, RecipientEnvelope.id == OccurrenceGift.envelope_id
            ).where(RecipientEnvelope.occurrence_id == occurrence_id)
        if envelope_id is not None:
            query = query.where(OccurrenceGift.envelope_id == envelope_id)
        if placement_id is not None:
            query = query.where(OccurrenceGift.id == placement_id)
        return query

    async def placements(
        self, user_id: int, *, occurrence_id: int | None = None,
        placement_id: int | None = None, envelope_id: int | None = None, lock: bool = False,
    ):
        query = self.placement_query(
            user_id, occurrence_id=occurrence_id, placement_id=placement_id, envelope_id=envelope_id
        )
        if lock:
            query = query.with_for_update(of=OccurrenceGift).execution_options(populate_existing=True)
        return (await self.session.execute(query)).all()

    async def create_occurrence(self, data):
        await self.require(Occasion, data.occasion_id)
        row = Occurrence(**data.model_dump())
        self.session.add(row)
        try:
            await self.session.flush()
            links = (
                await self.session.scalars(
                    select(PersonOccasion).where(PersonOccasion.occasion_id == data.occasion_id)
                )
            ).all()
            for link in links:
                await insert_envelope(
                    self.session,
                    occurrence_id=row.id,
                    person_id=link.person_id,
                    money_allowance=link.recipient_budget_total,
                )
            return await self.save(row)
        except IntegrityError:
            await self.session.rollback()
            raise AppException(
                "CONFLICT", "An occurrence already exists for this date", 409
            ) from None

    async def lock_occurrence(self, occurrence_id):
        occurrence = await self.session.scalar(
            select(Occurrence).where(Occurrence.id == occurrence_id)
            .with_for_update().execution_options(populate_existing=True)
        )

        if occurrence is None:
            raise NotFoundError(message="Occurrence not found")
        return occurrence

    async def ensure_envelope(self, occurrence_id, person_id):
        row = await self.session.scalar(
            select(RecipientEnvelope).where(
                RecipientEnvelope.occurrence_id == occurrence_id,
                RecipientEnvelope.person_id == person_id,
            )
        )
        if row is None:
            try:
                row = await insert_envelope(
                    self.session, occurrence_id=occurrence_id, person_id=person_id
                )
            except IntegrityError:
                # Same answer the later commit gave before envelopes were flushed here.
                await self.session.rollback()
                raise AppException(
                    "CONFLICT", "This record already exists or conflicts with its references", 409
                ) from None
        return row

    async def start_planning(self, occurrence_id, person_id):
        row = await self.ensure_envelope(occurrence_id, person_id)
        if not row.planned and row.money_allowance is None and row.count_allowance is None:
            row.planned = True
            row.count_allowance = 1
        return row

    async def allowance(self, occurrence_id, person_id, data):
        occurrence = await self.lock_occurrence(occurrence_id)
        if data.start_planning and occurrence.closed:
            raise AppException("CONFLICT", "Reopen the event to add recipients", 409)
        await self.require(Person, person_id)
        if data.start_planning:
            row = await self.start_planning(occurrence_id, person_id)
        else:
            row = await self.ensure_envelope(occurrence_id, person_id)
            row.planned = True
            row.money_allowance = data.money_allowance
            row.count_allowance = data.count_allowance
        return await self.save(row)

    async def place(self, public_id: str, data, user_id):
        # The handle is matched only against the viewer-visible envelope set, built first and
        # materialized, so the handle never selects a row that is then filtered: a hidden
        # handle and an unknown one run the same statement, plan and work, and miss alike.
        viewer_envelopes = (
            select(
                RecipientEnvelope.id.label("id"), RecipientEnvelope.public_id.label("public_id")
            )
            .where(self.visible_envelope(user_id))
            .cte("viewer_envelopes")
            .prefix_with("MATERIALIZED")
        )
        envelope_id = await self.session.scalar(
            select(viewer_envelopes.c.id).where(viewer_envelopes.c.public_id == public_id)
        )
        if envelope_id is None:
            raise NotFoundError(message="RecipientEnvelope not found")
        gift = await self.lock_gift(data.gift_id)
        return await self.save_placement(envelope_id, data, gift), gift

    async def lock_gift(self, identifier: int):
        gift = await self.session.scalar(
            select(Gift).where(Gift.id == identifier)
            .with_for_update().execution_options(populate_existing=True)
        )
        if gift is None:
            raise NotFoundError(message="Gift not found")
        return gift

    async def save_placement(self, envelope_id, data, gift):
        values = data.model_dump()
        if values["unit_price"] is None:
            values["unit_price"] = gift.sale_price if gift.sale_price is not None else gift.price
        return await self.save(OccurrenceGift(envelope_id=envelope_id, **values))

    async def unmatched_ideas(self, user_id: int, *, gift_id: int | None = None):
        # Raw relationship checks preserve assignment and list membership even
        # when the scoped ORM filters hide other gift records.
        items = ListItem.__table__
        lists = List.__table__
        assigned_directly = exists().where(
            GiftPerson.gift_id == Gift.id, GiftPerson.role == GiftPersonRole.RECIPIENT
        )
        assigned_on_list = exists(
            select(1)
            .select_from(items.join(lists))
            .where(items.c.gift_id == Gift.id, lists.c.person_id.is_not(None))
        )
        placed = exists().where(OccurrenceGift.gift_id == Gift.id)
        listed = exists().where(items.c.gift_id == Gift.id)
        available_on_list = exists(
            select(1)
            .select_from(items.join(lists))
            .where(
                items.c.gift_id == Gift.id,
                lists.c.type == ListType.ideas,
                or_(lists.c.visibility != ListVisibility.private, lists.c.user_id == user_id),
            )
        )
        query = select(Gift).where(
            Gift.status == GiftStatus.IDEA,
            ~assigned_directly,
            ~assigned_on_list,
            ~placed,
            or_(~listed, available_on_list),
        )
        if gift_id is not None:
            query = query.where(Gift.id == gift_id)
        return (await self.session.scalars(query.order_by(Gift.id.desc()))).all()

    async def remove_considering_placement(
        self, identifier: int, gift_id: int, *, envelope_id: int | None = None,
    ) -> bool:
        gift = await self.lock_gift(gift_id)
        # The caller validated the placement before the lock; a move committed while it waited
        # changes the envelope, so pin the delete to the envelope it validated.
        pinned = () if envelope_id is None else (OccurrenceGift.envelope_id == envelope_id,)
        removed = (await self.session.execute(
            delete(OccurrenceGift)
            .where(
                OccurrenceGift.id == identifier,
                OccurrenceGift.phase == "considering",
                OccurrenceGift.source_list_item_id.is_(None),
                *pinned,
            )
            .returning(OccurrenceGift.id, OccurrenceGift.envelope_id)
        )).first()
        if removed:
            # The envelope person was a recipient input; protect them like a removed direct link.
            envelopes = RecipientEnvelope.__table__
            await hold_removed_recipients(self.session, select(
                literal(gift.id).label("gift_id"), envelopes.c.person_id,
            ).where(envelopes.c.id == removed.envelope_id))
        if removed and STANDALONE_STATUS in gift.extra_data:
            has_placements = await self.session.scalar(
                select(exists().where(OccurrenceGift.gift_id == gift.id))
            )
            if not has_placements:
                metadata = dict(gift.extra_data)
                status = GiftStatus(metadata.pop(STANDALONE_STATUS))
                await self._write_catalog_status(gift.id, status, metadata)
        await self.session.commit()
        return removed is not None

    async def set_phase(self, placement_id: int, phase: str, user_id: int):
        rows = await self.placements(user_id, placement_id=placement_id)
        if not rows:
            raise NotFoundError()
        _, gift = rows[0]
        # Serialize both catalog and phase writes on the gift first.
        gift = await self.lock_gift(gift.id)
        rows = await self.placements(user_id, placement_id=placement_id, lock=True)
        if not rows:
            raise NotFoundError()
        item, _ = rows[0]
        if phase == "bought" and item.phase != "bought":
            await record_purchase_account(self.session, gift.id, user_id)
        if item.phase != phase:
            item.phase = phase
            item.updated_at = datetime.now(UTC)
        await self._write_catalog_status(gift.id, STATUS_BY_PHASE[phase], synced_metadata(gift))
        return await self.save(item)

    async def _write_catalog_status(self, gift_id: int, status: GiftStatus, metadata: dict):
        await self.session.execute(
            update(Gift).where(Gift.id == gift_id).values(
                status=status,
                extra_data=metadata,
                # A hidden placement must not change visible catalog timestamps.
                updated_at=Gift.updated_at,
            )
        )

    @with_creator_wishes
    async def person_lists(self, person_id, user_id):
        return (
            await self.session.execute(
                select(Gift, List.type)
                .join(ListItem, ListItem.gift_id == Gift.id)
                .join(List, List.id == ListItem.list_id)
                .where(
                    List.person_id == person_id,
                    List.type.in_([ListType.ideas, ListType.wishlist]),
                    or_(List.visibility != ListVisibility.private, List.user_id == user_id),
                )
                .order_by(Gift.id.desc())
            )
        ).all()

    @with_creator_wishes
    async def floating_ideas(self, person_id=None):
        items = ListItem.__table__
        has_list_item = exists(select(1).where(items.c.gift_id == Gift.id).correlate(Gift))
        has_wish_item = exists(select(1).where(
            items.c.gift_id == Gift.id,
            items.c.creator_wish["user_id"].as_integer() == Gift.creator_user_id,
        ).correlate(Gift))
        query = select(Gift).where(~projected_field(self.session, Gift, has_list_item, has_wish_item))
        if person_id is not None:
            linked = exists(select(1).where(
                GiftPerson.gift_id == Gift.id, GiftPerson.person_id == person_id,
                GiftPerson.role == GiftPersonRole.RECIPIENT,
            ).correlate(Gift))
            query = query.where(projected_field(
                self.session, Gift, linked,
                Gift.creator_wish["person_id"].as_integer() == person_id,
            ))
        return (await self.session.scalars(query.order_by(Gift.id.desc()))).all()

    @with_creator_wishes
    async def idea_cards(self, user_id):
        listed = (
            await self.session.scalars(
                select(Gift)
                .join(ListItem, ListItem.gift_id == Gift.id)
                .join(List, List.id == ListItem.list_id)
                .where(
                    List.type.in_([ListType.ideas, ListType.wishlist]),
                    or_(List.visibility != ListVisibility.private, List.user_id == user_id),
                )
                .order_by(Gift.id.desc())
            )
        ).all()
        return sorted(
            {g.id: g for g in [*listed, *await self.floating_ideas()]}.values(),
            key=lambda g: g.id,
            reverse=True,
        )

    async def capture(self, data, user_id):
        if data.person_id is not None:
            await self.require(Person, data.person_id)
        if data.occurrence_id is not None:
            await self.lock_occurrence(data.occurrence_id)
        await require_brand(self.session, data.brand_id)
        await require_stores(self.session, data.store_ids)
        gift = Gift(
            name=data.name.strip(),
            creator_user_id=user_id,
            url=str(data.url) if data.url else None,
            price=data.price,
            brand_id=data.brand_id,
        )
        self.session.add(gift)
        await self.session.flush()
        if data.store_ids:
            await replace_gift_stores(self.session, gift.id, data.store_ids)
        await remember_wish(
            self.session, gift, [data.person_id] if data.person_id is not None else [], data.store_ids
        )
        if data.person_id is not None:
            self.session.add(
                GiftPerson(gift_id=gift.id, person_id=data.person_id, role=GiftPersonRole.RECIPIENT)
            )
            gift_list = await self.session.scalar(
                select(List)
                .where(
                    List.person_id == data.person_id,
                    List.user_id == user_id,
                    List.type == ListType(data.kind),
                    List.occasion_id.is_(None),
                )
                .limit(1)
            )
            if gift_list is None:
                gift_list = List(
                    name=data.kind.title(),
                    generated_for_gift=True,
                    type=ListType(data.kind),
                    visibility=ListVisibility.family,
                    person_id=data.person_id,
                    user_id=user_id,
                )
                self.session.add(gift_list)
                await self.session.flush()
            item = ListItem(
                list_id=gift_list.id, gift_id=gift.id, status=ListItemStatus.idea, price=data.price,
                is_creator_wish=gift.creator_wish is not None,
            )
            self.session.add(item)
            if gift.creator_wish is not None:
                await self.session.flush()
                remember_wish_item(item, user_id)
        if data.occurrence_id is not None and data.person_id is not None:
            envelope = await self.ensure_envelope(data.occurrence_id, data.person_id)
            await self.session.flush()
            self.session.add(
                OccurrenceGift(envelope_id=envelope.id, gift_id=gift.id, unit_price=data.price)
            )
        return await self.save(gift)

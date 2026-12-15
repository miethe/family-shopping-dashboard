"""Reads and uncommitted writes for the reviewed bulk import.

Every write here only flushes. The service runs them inside ``transaction()``, which
commits once at the end, so a failure anywhere leaves nothing behind.
"""

from collections import defaultdict
from uuid import uuid4

from sqlalchemy import select

from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gifting_action import GiftingActionReceipt
from app.models.occurrence import (
    OccurrenceGift,
    OccurrenceGroup,
    OccurrenceGroupMember,
    RecipientEnvelope,
)
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.repositories.gift_visibility import record_purchase_account
from app.repositories.gifting_action import GiftingActionRepository
from app.repositories.placement_status import synced_metadata

# state -> (occurrence phase, catalog status). "to_buy" is a placement that is still being
# considered whose catalog status is "selected", exactly as the closet derives it.
STATES = {
    "idea": ("considering", GiftStatus.IDEA),
    "to_buy": ("considering", GiftStatus.SELECTED),
    "bought": ("bought", GiftStatus.PURCHASED),
    "wrapped": ("wrapped", GiftStatus.RECEIVED),
    "given": ("given", GiftStatus.RECEIVED),
}
IMPORT_ACTION = "bulk_import"


class GiftingImportRepository(GiftingActionRepository):
    async def people_by_id(self, ids):
        if not ids:
            return {}
        rows = await self.session.scalars(select(Person).where(Person.id.in_(ids)))
        return {person.id: person for person in rows}

    async def all_people(self):
        rows = await self.session.execute(select(Person.id, Person.display_name))
        return [(person_id, name) for person_id, name in rows]

    async def own_person_ids(self, actor_id: int):
        rows = await self.session.scalars(
            select(PersonBinding.person_id).where(
                PersonBinding.user_id == actor_id, PersonBinding.verified.is_(True)
            )
        )
        return set(rows)

    async def event_envelopes(self, occurrence_id: int, lock: bool = False):
        query = select(RecipientEnvelope).where(RecipientEnvelope.occurrence_id == occurrence_id)
        if lock:
            query = query.with_for_update()
        query = query.execution_options(populate_existing=True)
        return {row.person_id: row for row in await self.session.scalars(query)}

    async def placed_names(self, actor_id: int, occurrence_id: int):
        """Casefolded gift names the importer can already see, per envelope."""
        names = defaultdict(set)
        for item, gift in await self.placements(actor_id, occurrence_id=occurrence_id):
            names[item.envelope_id].add(gift.name.strip().casefold())
        return names

    async def create_import_gift(self, actor_id: int, envelope, gift):
        phase, status = STATES[gift.status]
        row = Gift(
            name=gift.name,
            creator_user_id=actor_id,
            price=gift.unit_price,
            quantity=gift.quantity,
            status=status,
        )
        if status == GiftStatus.IDEA:
            row.extra_data = synced_metadata(row)
        self.session.add(row)
        await self.session.flush()
        self.session.add_all(
            [
                OccurrenceGift(
                    gift_id=row.id,
                    envelope_id=envelope.id,
                    phase=phase,
                    unit_price=gift.unit_price,
                    quantity=gift.quantity,
                ),
                GiftPerson(
                    gift_id=row.id, person_id=envelope.person_id, role=GiftPersonRole.RECIPIENT
                ),
            ]
        )
        if phase != "considering":
            await record_purchase_account(self.session, row.id, actor_id)
        await self.session.flush()
        return row

    async def event_group_members(self, group_id: int):
        rows = await self.session.scalars(
            select(OccurrenceGroupMember.person_id).where(
                OccurrenceGroupMember.group_id == group_id
            )
        )
        return set(rows)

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

    def add_import_receipt(self, actor_id, request, digest, summary):
        row = GiftingActionReceipt(
            id=uuid4(),
            actor_id=actor_id,
            request_id=request.request_id,
            action_type=IMPORT_ACTION,
            occurrence_id=request.occurrence_id,
            # A batch has no single recipient; the column predates batches.
            person_id=0,
            gift_id=None,
            placement_id=None,
            previous=summary,
            confirmation_digest=digest,
            applied_revision=digest,
        )
        self.session.add(row)
        return row

"""Scoped family reads and transactional fact writes."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, exists, func, insert, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError
from app.family_record.tables import facts, id_map, outbox, people
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User

INTERESTS = "interests"
IMPORT_FIELDS = (INTERESTS, "sizes", "size_profile")
PROFILE_PURPOSE = "recipient_profile"
IMPORT_SOURCE = "confetti-import"


class FamilyRecordRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def lock_writes(self) -> None:
        """Serialize Confetti writers with import and rollback for this small household."""
        await self.session.execute(select(func.pg_advisory_xact_lock(67142004)))

    async def legacy_rows(self, *, read_only: bool):
        if read_only:
            await self.session.execute(text("SET TRANSACTION READ ONLY"))
        else:
            await self.lock_writes()
            # Serialize the snapshot with Confetti's legacy writes during import.
            await self.session.execute(text("LOCK TABLE persons IN SHARE MODE"))

        # The standalone command only needs these columns, without ORM relationships.
        recipients = Person.__table__
        bindings = PersonBinding.__table__
        result = await self.session.execute(
            select(
                recipients.c.id,
                recipients.c.display_name,
                recipients.c.interests,
                recipients.c.sizes,
                recipients.c.size_profile,
                bindings.c.user_id,
                id_map.c.person_id,
            )
            .select_from(recipients)
            .outerjoin(bindings, and_(bindings.c.person_id == recipients.c.id, bindings.c.verified))
            .outerjoin(id_map, id_map.c.confetti_person_id == recipients.c.id)
            .order_by(recipients.c.id)
        )
        return result.all()

    async def ensure_person(self, confetti_person_id: int, *, imported: bool = False) -> UUID:
        person_id = await self.session.scalar(
            select(id_map.c.person_id).where(id_map.c.confetti_person_id == confetti_person_id)
        )
        if person_id is None:
            person_id = uuid4()
            await self.session.execute(insert(people).values(id=person_id))
            await self.session.execute(
                insert(id_map).values(
                    confetti_person_id=confetti_person_id, person_id=person_id, imported=imported
                )
            )
        return person_id

    async def visible_interests(
        self,
        confetti_ids: list[int],
        viewer_id: int | None,
    ) -> dict[int, list[str]]:
        if viewer_id is None or not confetti_ids:
            return {}
        bound_viewer = (
            select(PersonBinding.person_id)
            .where(PersonBinding.user_id == viewer_id, PersonBinding.verified.is_(True))
            .scalar_subquery()
        )
        result = await self.session.execute(
            select(id_map.c.confetti_person_id, facts.c.value)
            .select_from(id_map)
            .join(facts, facts.c.person_id == id_map.c.person_id)
            .where(
                id_map.c.confetti_person_id.in_(confetti_ids),
                facts.c.field == INTERESTS,
                facts.c.purpose == PROFILE_PURPOSE,
                facts.c.withdrawn_at.is_(None),
                exists().where(User.id == viewer_id),
                or_(
                    facts.c.audience == "household",
                    and_(
                        facts.c.audience == "person_only",
                        id_map.c.confetti_person_id == bound_viewer,
                    ),
                ),
            )
        )
        return dict(result.tuples().all())

    async def edit_interests(
        self,
        confetti_person_id: int,
        value: list[str] | None,
        viewer_id: int | None,
    ) -> None:
        if viewer_id is None or not await self.session.scalar(
            select(User.id).where(User.id == viewer_id)
        ):
            raise ForbiddenError(message="A signed-in viewer is required to edit interests.")
        person_id = await self.ensure_person(confetti_person_id)
        current = (
            await self.session.execute(
                select(facts.c.audience, facts.c.revision, facts.c.purpose).where(
                    facts.c.person_id == person_id, facts.c.field == INTERESTS
                )
            )
        ).one_or_none()
        if current:
            if current.purpose != PROFILE_PURPOSE:
                raise ForbiddenError(message="These interests cannot be edited here.")
            if current.audience == "person_only":
                bound_id = await self.session.scalar(
                    select(PersonBinding.person_id)
                    .where(PersonBinding.user_id == viewer_id, PersonBinding.verified.is_(True))
                    .with_for_update(read=True)
                )
                if bound_id != confetti_person_id:
                    raise ForbiddenError(message="These interests cannot be edited here.")

        await self._write_fact(
            person_id,
            INTERESTS,
            value,
            source="confetti",
            editor=f"confetti-user:{viewer_id}",
            audience=current.audience if current else "household",
            revision=current.revision + 1 if current else 1,
        )

    async def import_person(self, confetti_person_id: int, values: dict[str, Any]) -> None:
        person_id = await self.ensure_person(confetti_person_id, imported=True)
        for field, value in values.items():
            await self._write_fact(
                person_id,
                field,
                value,
                source=IMPORT_SOURCE,
                editor=IMPORT_SOURCE,
                audience="household",
                revision=1,
            )

    async def _write_fact(
        self,
        person_id: UUID,
        field: str,
        value: Any,
        *,
        source: str,
        editor: str,
        audience: str,
        revision: int,
    ) -> None:
        withdrawn = value is None
        record = dict(
            value=value,
            source=source,
            editor=editor,
            audience=audience,
            revision=revision,
            purpose=PROFILE_PURPOSE,
            withdrawn_at=datetime.now(timezone.utc) if withdrawn else None,
        )
        if revision == 1:
            await self.session.execute(
                insert(facts).values(person_id=person_id, field=field, **record)
            )
        else:
            await self.session.execute(
                update(facts)
                .where(facts.c.person_id == person_id, facts.c.field == field)
                .values(**record)
            )
        await self.session.execute(
            insert(outbox).values(
                person_id=person_id,
                field=field,
                revision=revision,
                operation="withdraw" if withdrawn else "upsert",
                source=source,
            )
        )

    async def revert_import(self) -> tuple[int, int]:
        await self.lock_writes()
        imported_ids = select(id_map.c.person_id).where(id_map.c.imported.is_(True))
        # Later writes still need their stable UUID and mapping. Remove just the
        # imported facts and events for these recipients and keep their edits.
        adopted_ids = list(
            await self.session.scalars(
                select(outbox.c.person_id)
                .where(outbox.c.person_id.in_(imported_ids), outbox.c.source != IMPORT_SOURCE)
                .distinct()
            )
        )
        if adopted_ids:
            await self.session.execute(
                delete(facts).where(
                    facts.c.person_id.in_(adopted_ids), facts.c.source == IMPORT_SOURCE
                )
            )
            await self.session.execute(
                delete(outbox).where(
                    outbox.c.person_id.in_(adopted_ids), outbox.c.source == IMPORT_SOURCE
                )
            )
            await self.session.execute(
                update(id_map).where(id_map.c.person_id.in_(adopted_ids)).values(imported=False)
            )
        result = await self.session.execute(
            delete(people).where(people.c.id.in_(imported_ids)).returning(people.c.id)
        )
        return len(result.all()), len(adopted_ids)

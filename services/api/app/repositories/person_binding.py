"""Resolve verified account links and record owner changes transactionally."""

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundError
from app.models.activity import ActivityLog
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User


def verified_person_ids(user_id: int):
    return (
        select(PersonBinding.person_id)
        .where(PersonBinding.user_id == user_id, PersonBinding.verified.is_(True))
        .correlate(None)
    )


def recipient_ids_for(user_id: int, person_id: int | None = None):
    """An unverified account might represent any person, even a claimed one."""
    people = Person.__table__
    if person_id is not None:
        return select(people.c.id).where(people.c.id == person_id).correlate(None)
    own = verified_person_ids(user_id)
    return own.union_all(select(people.c.id).where(~exists(own)))


class PersonBindingRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def all(self):
        return (
            await self.session.execute(
                select(PersonBinding.user_id, PersonBinding.person_id, User.email,
                       PersonBinding.verified)
                .join(User, User.id == PersonBinding.user_id)
                .order_by(PersonBinding.person_id)
            )
        ).all()

    async def accounts(self):
        return (await self.session.execute(select(User.id, User.email).order_by(User.email))).all()

    async def require_person(self, person_id: int) -> Person:
        person = await self.session.get(Person, person_id)
        if person is None:
            raise NotFoundError(message="Person not found")
        return person

    async def preview_user(self, person_id: int) -> int:
        return await self.session.scalar(
            select(PersonBinding.user_id).where(
                PersonBinding.person_id == person_id, PersonBinding.verified.is_(True)
            )
        ) or 0

    async def change(self, actor_id: int, person_id: int, user_id: int | None) -> None:
        person = await self.require_person(person_id)
        binding = await self.session.scalar(
            select(PersonBinding).where(PersonBinding.person_id == person_id).with_for_update()
        )
        if user_id is None:
            if binding is None:
                raise NotFoundError(message="Binding not found")
            user_id = binding.user_id
            await self.session.delete(binding)
            action = "PERSON_UNBOUND"
        else:
            if await self.session.scalar(select(User.id).where(User.id == user_id)) is None:
                raise NotFoundError(message="Account not found")
            if binding is None:
                self.session.add(PersonBinding(user_id=user_id, person_id=person_id, verified=True))
            elif binding.user_id == user_id:
                binding.verified = True
            else:
                raise AppException("CONFLICT", "Remove the existing binding first", 409)
            action = "PERSON_CLAIMED"

        self.session.add(
            ActivityLog(
                action=action, actor_id=actor_id, entity_type="person", entity_id=person_id,
                entity_name=person.display_name, extra_data={"user_id": user_id},
            )
        )
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise AppException("CONFLICT", "This account or person already has a binding", 409) from None

    async def audit_preview(self, actor_id: int, person_id: int) -> None:
        person = await self.require_person(person_id)
        self.session.add(ActivityLog(
            action="VIEW_AS_STARTED", actor_id=actor_id, entity_type="person",
            entity_id=person.id, entity_name=person.display_name,
        ))
        await self.session.commit()

"""Read and change account claims, with an audit row in the same transaction."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundError
from app.models.activity import ActivityLog
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User


class PersonBindingRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def all(self):
        return (
            await self.session.execute(
                select(PersonBinding.user_id, PersonBinding.person_id, User.email)
                .join(User, User.id == PersonBinding.user_id)
                .order_by(PersonBinding.person_id)
            )
        ).all()

    async def change(self, actor_id: int, person_id: int, *, claim: bool) -> None:
        person = await self.session.get(Person, person_id)
        if person is None:
            raise NotFoundError(message="Person not found")

        if claim:
            binding = PersonBinding(user_id=actor_id, person_id=person_id)
            self.session.add(binding)
        else:
            binding = await self.session.scalar(
                select(PersonBinding).where(PersonBinding.person_id == person_id).with_for_update()
            )
            if binding is None:
                raise NotFoundError(message="Binding not found")
            await self.session.delete(binding)

        self.session.add(
            ActivityLog(
                action="PERSON_CLAIMED" if claim else "PERSON_UNBOUND",
                actor_id=actor_id,
                entity_type="person",
                entity_id=person_id,
                entity_name=person.display_name,
                extra_data={"user_id": binding.user_id},
            )
        )
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise AppException(
                "CONFLICT", "This account or person already has a binding", 409
            ) from None

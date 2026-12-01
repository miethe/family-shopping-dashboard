from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.person_binding import PersonBindingRepository
from app.schemas.person_binding import PersonClaim, PersonClaims


class PersonBindingService:
    def __init__(self, session: AsyncSession):
        self.repo = PersonBindingRepository(session)

    async def list(self, user_id: int) -> PersonClaims:
        bindings = [
            PersonClaim(user_id=account_id, person_id=person_id, email=email)
            for account_id, person_id, email in await self.repo.all()
        ]
        return PersonClaims(
            viewer_person_id=next(
                (claim.person_id for claim in bindings if claim.user_id == user_id), None
            ),
            bindings=bindings,
        )

    async def claim(self, user_id: int, person_id: int) -> None:
        await self.repo.change(user_id, person_id, claim=True)

    async def undo(self, user_id: int, person_id: int) -> None:
        await self.repo.change(user_id, person_id, claim=False)

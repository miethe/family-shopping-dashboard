from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.repositories.person_binding import PersonBindingRepository
from app.schemas.person_binding import BindingAccount, PersonClaim, PersonClaims


class PersonBindingService:
    def __init__(self, session: AsyncSession):
        self.repo = PersonBindingRepository(session)

    async def list(self, user_id: int, person_id: int | None = None) -> PersonClaims:
        rows = await self.repo.all()
        can_manage = person_id is None and user_id == settings.HOUSEHOLD_OWNER_USER_ID
        viewer_person_id = person_id if person_id is not None else next(
            (person for account, person, _, verified in rows if account == user_id and verified),
            None,
        )
        return PersonClaims(
            viewer_person_id=viewer_person_id,
            can_manage=can_manage,
            bindings=[
                PersonClaim(user_id=account, person_id=person, email=email, verified=verified)
                for account, person, email, verified in rows if can_manage or account == user_id
            ],
            accounts=[
                BindingAccount(user_id=account, email=email) for account, email in
                (await self.repo.accounts() if can_manage else [])
            ],
        )

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db
from app.schemas.person_binding import PersonClaims
from app.services.person_binding import PersonBindingService

router = APIRouter(prefix="/person-bindings", tags=["person-bindings"])


@router.get("", response_model=PersonClaims)
async def list_bindings(
    user_id: int = Depends(get_current_user), session: AsyncSession = Depends(get_db)
) -> PersonClaims:
    return await PersonBindingService(session).list(user_id)


@router.post("/{person_id}", status_code=204)
async def claim_person(
    person_id: int,
    user_id: int = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> None:
    await PersonBindingService(session).claim(user_id, person_id)


@router.delete("/{person_id}", status_code=204)
async def undo_claim(
    person_id: int,
    user_id: int = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> None:
    await PersonBindingService(session).undo(user_id, person_id)

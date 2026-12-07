from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db, require_household_owner
from app.repositories.person_binding import PersonBindingRepository
from app.schemas.person_binding import BindingChange, PersonClaims, ViewerPreview
from app.services.auth import VIEWER_PREVIEW_SECONDS, AuthService
from app.services.person_binding import PersonBindingService

router = APIRouter(prefix="/person-bindings", tags=["person-bindings"])


@router.get("", response_model=PersonClaims)
async def list_bindings(
    request: Request,
    user_id: int = Depends(get_current_user), session: AsyncSession = Depends(get_db)
) -> PersonClaims:
    return await PersonBindingService(session).list(
        user_id, getattr(request.state, "preview_person_id", None)
    )


@router.post("/{person_id}", status_code=204)
async def bind_person(
    person_id: int,
    data: BindingChange,
    actor_id: int = Depends(require_household_owner),
    session: AsyncSession = Depends(get_db),
) -> None:
    await PersonBindingRepository(session).change(actor_id, person_id, data.user_id)


@router.delete("/{person_id}", status_code=204)
async def unbind_person(
    person_id: int,
    actor_id: int = Depends(require_household_owner),
    session: AsyncSession = Depends(get_db),
) -> None:
    await PersonBindingRepository(session).change(actor_id, person_id, None)


@router.post("/{person_id}/preview", response_model=ViewerPreview)
async def preview_person(
    person_id: int,
    actor_id: int = Depends(require_household_owner),
    session: AsyncSession = Depends(get_db),
) -> ViewerPreview:
    await PersonBindingRepository(session).audit_preview(actor_id, person_id)
    return ViewerPreview(
        access_token=AuthService().create_viewer_token(actor_id, person_id),
        expires_in=VIEWER_PREVIEW_SECONDS,
    )

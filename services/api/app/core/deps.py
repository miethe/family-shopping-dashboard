"""FastAPI dependency injection functions."""

from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from app.core.config import settings
from app.core.database import get_db as _get_db
from app.models.user import User
from app.repositories.person_binding import PersonBindingRepository
from app.services.auth import AuthService

# Re-export get_db for convenience
get_db = _get_db

# OAuth2 scheme for extracting Bearer tokens from Authorization header
oauth2_scheme = HTTPBearer()


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_db),
) -> int:
    """Resolve an ordinary bearer or a read-only, signed recipient preview."""
    person_id = AuthService().decode_viewer_token(credentials.credentials)
    if person_id is None:
        user_id = _authenticated_user(credentials)
        if not await session.scalar(select(User.id).where(User.id == user_id)):
            raise HTTPException(401, "Invalid or expired authentication token")
        return user_id
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        raise HTTPException(403, "Recipient preview is read-only")
    if not await session.scalar(select(User.id).where(User.id == settings.HOUSEHOLD_OWNER_USER_ID)):
        raise HTTPException(401, "Invalid or expired authentication token")
    repo = PersonBindingRepository(session)
    await repo.require_person(person_id)
    viewer = await repo.preview_user(person_id)
    request.state.preview_person_id = person_id
    return viewer


async def require_household_owner(
    request: Request, user_id: int = Depends(get_current_user)
) -> int:
    if (user_id != settings.HOUSEHOLD_OWNER_USER_ID
            or getattr(request.state, "preview_person_id", None) is not None):
        raise HTTPException(403, "Household owner required")
    return user_id


async def reject_preview_writes(request: HTTPConnection) -> None:
    if request.scope.get("method", "GET") in {"GET", "HEAD", "OPTIONS"}:
        return
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and AuthService().decode_viewer_token(token) is not None:
        raise HTTPException(403, "Recipient preview is read-only")


async def get_legacy_refresh_user(
    credentials: HTTPAuthorizationCredentials = Depends(oauth2_scheme),
) -> int:
    """Authenticate the bearer for the legacy refresh endpoint."""
    return _authenticated_user(credentials, legacy_refresh=True)


def _authenticated_user(
    credentials: HTTPAuthorizationCredentials, *, legacy_refresh: bool = False
) -> int:
    user_id = AuthService().decode_token(credentials.credentials, legacy_refresh=legacy_refresh)

    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user_id


__all__ = ["get_db", "get_current_user", "get_legacy_refresh_user", "oauth2_scheme"]


async def get_gift_db(
    request: Request,
    user_id: int = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> AsyncIterator[AsyncSession]:
    """Apply the authenticated viewer to every gift-bearing ORM read."""
    from app.repositories.gift_visibility import scope_gift_reads

    scope_gift_reads(session, user_id, getattr(request.state, "preview_person_id", None))
    try:
        yield session
    finally:
        session.info.pop("gift_viewer_id", None)
        session.info.pop("gift_viewer_person_id", None)

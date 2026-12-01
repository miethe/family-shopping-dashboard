"""FastAPI dependency injection functions."""

from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db as _get_db
from app.services.auth import AuthService

# Re-export get_db for convenience
get_db = _get_db

# OAuth2 scheme for extracting Bearer tokens from Authorization header
oauth2_scheme = HTTPBearer()


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(oauth2_scheme),
) -> int:
    """
    FastAPI dependency that validates JWT token and returns current user ID.

    Extracts the Bearer token from the Authorization header, validates it using
    AuthService, and returns the authenticated user's ID.

    Args:
        credentials: Bearer credentials containing the JWT token

    Returns:
        User ID extracted from valid JWT token

    Raises:
        HTTPException: 401 if token is missing, invalid, or expired

    Example:
        ```python
        @router.get("/me")
        async def get_profile(user_id: int = Depends(get_current_user)):
            # user_id is validated and extracted from JWT
            return {"user_id": user_id}
        ```

    Note:
        This dependency should be used on all protected routes that require
        authentication. It will automatically return a 401 error if the token
        is invalid or missing.
    """
    return _authenticated_user(credentials)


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
    user_id: int = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> AsyncIterator[AsyncSession]:
    """Apply the authenticated viewer to every gift-bearing ORM read."""
    from app.repositories.gift_visibility import scope_gift_reads

    scope_gift_reads(session, user_id)
    try:
        yield session
    finally:
        session.info.pop("gift_viewer_id", None)

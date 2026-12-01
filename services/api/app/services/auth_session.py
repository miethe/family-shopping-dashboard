"""Hash-only rotating sessions with deterministic, bounded retry recovery."""

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.auth_session import AuthSession
from app.repositories.auth_session import AuthSessionRepository
from app.schemas.auth_session import SessionTokenResponse
from app.services.auth import AuthService


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utc(value: datetime) -> datetime:
    # SQLite drops timezone metadata; persisted values are always UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def successor_token(token: str) -> str:
    """256-bit HMAC PRF output seeded by a CSPRNG credential, domain separated.

    Recoverable only with BOTH the submitted predecessor and server key. The DB
    contains hashes only. Unlike a plaintext/encrypted retry cache this works
    across workers and restarts without persisting a recoverable credential.
    """
    key = hmac.digest(settings.JWT_SECRET_KEY.encode(), b"auth-session-rotation-v1", "sha256")
    return (
        base64.urlsafe_b64encode(hmac.digest(key, token.encode(), "sha256")).rstrip(b"=").decode()
    )


class AuthSessionService:
    def __init__(self, session: AsyncSession):
        self.repo = AuthSessionRepository(session)

    def outcome(self, row: AuthSession, raw: str, issued_at: datetime) -> SessionTokenResponse:
        return SessionTokenResponse(
            access_token=AuthService().create_access_token(
                row.user_id, issued_at=issued_at, native_session=True
            ),
            expires_in=86400,
            refresh_token=raw,
            refresh_expires_in=int((utc(row.expires_at) - issued_at).total_seconds()),
        )

    async def issue(
        self, user_id: int, client_label: str = "iPhone"
    ) -> SessionTokenResponse | None:
        async with self.repo.transaction():
            return await self.issue_in_transaction(user_id, client_label)

    async def issue_in_transaction(
        self, user_id: int, client_label: str = "iPhone"
    ) -> SessionTokenResponse | None:
        """Issue with the caller owning the commit and rollback."""
        if await self.repo.lock_user(user_id=user_id) is None:
            return None
        now = utcnow()
        await self.repo.cleanup(user_id, now)
        raw = secrets.token_urlsafe(32)
        row = await self.repo.add(
            AuthSession(
                user_id=user_id,
                token_hash=hash_token(raw),
                family_id=uuid4(),
                created_at=now,
                last_used_at=now,
                expires_at=now
                + timedelta(
                    days=min(settings.AUTH_SESSION_IDLE_DAYS, settings.AUTH_SESSION_MAX_DAYS)
                ),
                client_label=client_label,
            )
        )
        return self.outcome(row, raw, now)

    async def refresh(self, raw: str) -> SessionTokenResponse | None:
        digest = hash_token(raw)
        async with self.repo.transaction():
            user_id = await self.repo.lock_user(token_hash=digest)
            if user_id is None:
                return None
            # Capture time AFTER waiting for the lock, so waits don't extend grace.
            now = utcnow()
            row = await self.repo.by_hash(digest)
            if row is None or row.revoked_at is not None:
                return None
            start = utc(await self.repo.family_start(row.family_id))
            deadline = start + timedelta(days=settings.AUTH_SESSION_MAX_DAYS)
            if row.replaced_by_id is not None:
                successor = await self.repo.by_id(row.replaced_by_id)
                retry_raw = successor_token(raw)
                if (
                    now
                    < utc(row.last_used_at) + timedelta(seconds=settings.AUTH_SESSION_GRACE_SECONDS)
                    and successor is not None
                    and successor.replaced_by_id is None
                    and successor.revoked_at is None
                    and now < utc(successor.expires_at)
                    and now < deadline
                    and hmac.compare_digest(hash_token(retry_raw), successor.token_hash)
                ):
                    # last_used_at of the predecessor is the original rotation time.
                    return self.outcome(successor, retry_raw, utc(row.last_used_at))
                # Commit the family revocation even though the endpoint returns 401.
                await self.repo.revoke(user_id, now, row.family_id)
                await self.repo.cleanup(user_id, now)
                return None
            if now >= utc(row.expires_at) or now >= deadline:
                # Cleanup may SET NULL on an old anchor's successor pointer.
                # It is still a replay if newer generations remain in the family.
                if await self.repo.has_later_generation(row):
                    await self.repo.revoke(user_id, now, row.family_id)
                await self.repo.cleanup(user_id, now)
                return None
            new_raw = successor_token(raw)
            successor = await self.repo.add(
                AuthSession(
                    user_id=user_id,
                    token_hash=hash_token(new_raw),
                    family_id=row.family_id,
                    created_at=now,
                    last_used_at=now,
                    expires_at=min(now + timedelta(days=settings.AUTH_SESSION_IDLE_DAYS), deadline),
                    client_label=row.client_label,
                )
            )
            row.last_used_at = now
            row.replaced_by_id = successor.id
            await self.repo.cleanup(user_id, now)
            return self.outcome(successor, new_raw, now)

    async def revoke(self, raw: str) -> None:
        digest = hash_token(raw)
        async with self.repo.transaction():
            user_id = await self.repo.lock_user(token_hash=digest)
            if user_id is not None:
                row = await self.repo.by_hash(digest)
                if row is not None:
                    await self.repo.revoke(user_id, utcnow(), row.family_id)

    async def revoke_all(self, user_id: int) -> bool:
        async with self.repo.transaction():
            if await self.repo.lock_user(user_id=user_id) is not None:
                await self.repo.revoke(user_id, utcnow())
                return True
            return False

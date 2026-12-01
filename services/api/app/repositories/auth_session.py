"""Session persistence and transaction locking, shared by every session mutation."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth_session import AuthSession
from app.models.user import User


class AuthSessionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            raise

    async def lock_user(
        self, *, user_id: int | None = None, token_hash: str | None = None
    ) -> int | None:
        """First statement on refresh/revoke: acquire a DB write lock before reading.

        A no-op UPDATE provides a per-user row lock on PostgreSQL and a writer
        lock on SQLite (FOR UPDATE alone is silently ignored by SQLite).
        Explicitly preserve updated_at, including SQLAlchemy's onupdate default.
        Locking the user serializes rotation, issuance, revocation and deletion,
        including operations on different generations/families. No process lock.
        """
        target = user_id
        if token_hash is not None:
            target = (
                select(AuthSession.user_id)
                .where(AuthSession.token_hash == token_hash)
                .scalar_subquery()
            )
        result = await self.session.execute(
            update(User)
            .where(User.id == target)
            .values(id=User.id, updated_at=User.updated_at)
            .returning(User.id)
            .execution_options(synchronize_session=False)
        )
        return result.scalar_one_or_none()

    async def by_hash(self, token_hash: str) -> AuthSession | None:
        return await self.session.scalar(
            select(AuthSession)
            .where(AuthSession.token_hash == token_hash)
            .execution_options(populate_existing=True)
        )

    async def by_id(self, session_id: int) -> AuthSession | None:
        return await self.session.scalar(
            select(AuthSession)
            .where(AuthSession.id == session_id)
            .execution_options(populate_existing=True)
        )

    async def family_start(self, family_id: UUID) -> datetime:
        return await self.session.scalar(
            select(func.min(AuthSession.created_at)).where(AuthSession.family_id == family_id)
        )

    async def has_later_generation(self, row: AuthSession) -> bool:
        return bool(
            await self.session.scalar(
                select(
                    select(AuthSession.id)
                    .where(AuthSession.family_id == row.family_id, AuthSession.id > row.id)
                    .exists()
                )
            )
        )

    async def add(self, row: AuthSession) -> AuthSession:
        self.session.add(row)
        await self.session.flush()
        return row

    async def revoke(self, user_id: int, now: datetime, family_id: UUID | None = None) -> None:
        statement = update(AuthSession).where(
            AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
        )
        if family_id is not None:
            statement = statement.where(AuthSession.family_id == family_id)
        await self.session.execute(statement.values(revoked_at=now))

    async def cleanup(self, user_id: int, now: datetime) -> None:
        """Prune expired history after 30 days, retaining an active family's anchor.

        The oldest row fixes the absolute deadline. It is retained until *all*
        family rows are beyond retention; otherwise pruning could extend 180d.
        The self-FK uses SET NULL so pruning never cascades into a live successor.
        """
        cutoff = now - timedelta(days=30)
        anchors = (
            select(func.min(AuthSession.id))
            .where(AuthSession.user_id == user_id)
            .group_by(AuthSession.family_id)
            .having(func.max(AuthSession.expires_at) >= cutoff)
        )
        await self.session.execute(
            delete(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.expires_at < cutoff,
                AuthSession.id.not_in(anchors),
            )
            .execution_options(synchronize_session=False)
        )

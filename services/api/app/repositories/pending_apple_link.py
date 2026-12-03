"""Serialize operator grants and atomically record their lifecycle outcomes."""

import logging
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.pending_apple_link import PendingAppleLink
from app.models.user import User
from app.repositories.user import UserRepository

logger = logging.getLogger(__name__)


class PendingAppleLinkRepository:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.postgres = session.get_bind().dialect.name == "postgresql"
        self.now = func.clock_timestamp() if self.postgres else func.current_timestamp()
        self.expiry = (
            PendingAppleLink.expires_at
            if self.postgres
            else func.datetime(PendingAppleLink.expires_at)
        )

    async def _active(self) -> list[PendingAppleLink]:
        # A transaction lock also serializes insertion, which row locks cannot cover.
        if self.postgres:
            await self.session.execute(select(func.pg_advisory_xact_lock(501443, 1)))
        await self.session.execute(
            update(PendingAppleLink)
            .where(PendingAppleLink.outcome.is_(None), self.expiry <= self.now)
            .values(outcome="expired", resolved_at=self.now, code_hash=None)
        )
        query = (
            select(PendingAppleLink)
            .where(PendingAppleLink.outcome.is_(None), self.expiry > self.now)
            .order_by(PendingAppleLink.id)
            .with_for_update()
        )
        return list(await self.session.scalars(query))

    async def create(self, user_id: int, minutes: int, code: str) -> PendingAppleLink:
        if not 1 <= minutes <= 15:
            raise ValueError("Duration must be from 1 to 15 minutes")
        await self._active()
        user = await UserRepository(self.session).get_apple_account(user_id)
        if user is None or user.apple_subject is not None:
            raise ValueError("An existing account with no Apple link is required")
        # Use the database clock for both the duration and subsequent expiry checks.
        now = await self.session.scalar(select(self.now))
        if now.tzinfo is None:  # SQLite test dialect
            now = now.replace(tzinfo=timezone.utc)
        grant = PendingAppleLink(
            user_id=user_id,
            code_hash=sha256(code.encode()).hexdigest(),
            created_at=now,
            expires_at=now + timedelta(minutes=minutes),
        )
        self.session.add(grant)
        await self.session.flush()
        return grant

    async def list_active(self) -> list[PendingAppleLink]:
        return await self._active()

    async def cancel(self, grant_id: int) -> bool:
        active = await self._active()
        grant = next((row for row in active if row.id == grant_id), None)
        if grant is None:
            return False
        return await self._resolve(grant.id, "canceled")

    async def _resolve(self, grant_id: int, outcome: str) -> bool:
        query = (
            update(PendingAppleLink)
            .where(
                PendingAppleLink.id == grant_id,
                PendingAppleLink.outcome.is_(None),
                self.expiry > self.now,
            )
            .values(outcome=outcome, resolved_at=self.now, code_hash=None)
            .returning(PendingAppleLink.id)
        )
        return (await self.session.scalars(query)).one_or_none() is not None

    async def consume(self, subject: str, code: str | None) -> User | None:
        active = await self._active()
        if len(active) > 1:
            logger.warning(
                "pending_apple_link outcome=ambiguous user_ids=%s time=%s",
                [grant.user_id for grant in active],
                datetime.now(timezone.utc).isoformat(),
            )
        if len(active) != 1 or code is None:
            return None

        grant = active[0]
        digest = sha256(code.encode()).hexdigest()
        if grant.code_hash is None or not compare_digest(grant.code_hash, digest):
            return None

        # Keep the link and grant consumption in the same transaction.
        transaction = await self.session.begin_nested()
        async with transaction:
            user = await UserRepository(self.session).link_apple_subject(grant.user_id, subject)
            if user is None or not await self._resolve(grant.id, "consumed"):
                await transaction.rollback()
                return None
            return user

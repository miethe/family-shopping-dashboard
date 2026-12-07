"""Pairing storage shared by device approval and agent authentication."""

from datetime import UTC, datetime

from sqlalchemy import delete, func, or_, select, text, update

from app.core.exceptions import AppException
from app.models.gifting_agent import GiftingAgentPairing
from app.models.person_binding import PersonBinding


class GiftingAgentRepository:
    def __init__(self, session):
        self.session = session

    async def start(self, credential_digest, code_digest, expires_at):
        if self.session.get_bind().dialect.name == "postgresql":
            # Cap and insert share a transaction even when several devices start together.
            await self.session.execute(
                text("LOCK TABLE gifting_agent_pairings IN SHARE ROW EXCLUSIVE MODE")
            )
        await self.session.execute(
            delete(GiftingAgentPairing).where(
                GiftingAgentPairing.expires_at <= datetime.now(UTC),
                or_(
                    GiftingAgentPairing.code_digest.is_not(None),
                    GiftingAgentPairing.viewer_id.is_not(None),
                ),
            )
        )
        pending = await self.session.scalar(
            select(func.count())
            .select_from(GiftingAgentPairing)
            .where(GiftingAgentPairing.code_digest.is_not(None))
        )
        if pending >= 128:
            raise AppException(
                "PAIRING_BUSY", "Too many pending pairings. Try again in five minutes.", 429
            )
        self.session.add(
            GiftingAgentPairing(
                credential_digest=credential_digest,
                code_digest=code_digest,
                expires_at=expires_at,
            )
        )
        await self.session.commit()

    @staticmethod
    def verified_binding(viewer_id):
        return select(PersonBinding.person_id).where(
            PersonBinding.user_id == viewer_id, PersonBinding.verified.is_(True)
        )

    async def approve(self, code_digest, viewer_id, expires_at):
        binding = self.verified_binding(viewer_id)
        # Binding changes lock the same row before withdrawing approvals. SQLite
        # checks the binding inside the write, which acquires its write lock.
        if (
            self.session.get_bind().dialect.name == "postgresql"
            and await self.session.scalar(binding.with_for_update(read=True)) is None
        ):
            return False
        pairing = await self.session.scalar(
            update(GiftingAgentPairing)
            .where(
                GiftingAgentPairing.code_digest == code_digest,
                GiftingAgentPairing.viewer_id.is_(None),
                GiftingAgentPairing.expires_at > datetime.now(UTC),
                binding.exists(),
            )
            .values(viewer_id=viewer_id, code_digest=None, expires_at=expires_at)
            .returning(GiftingAgentPairing.credential_digest)
        )
        if pairing is None:
            return False
        await self.session.commit()
        return True

    async def viewer(self, credential_digest):
        pairing = select(GiftingAgentPairing.viewer_id).where(
            GiftingAgentPairing.credential_digest == credential_digest,
        )
        verified = pairing.join(
            PersonBinding, PersonBinding.user_id == GiftingAgentPairing.viewer_id
        ).where(
            GiftingAgentPairing.expires_at > datetime.now(UTC),
            PersonBinding.verified.is_(True),
        )
        if self.session.get_bind().dialect.name == "postgresql":
            viewer_id = await self.session.scalar(
                verified.with_for_update(read=True, of=PersonBinding)
            )
            if viewer_id is None:
                return None
            # The lock may have waited for binding changes to commit. Recheck in
            # a fresh statement and hold the binding through the request.
            return await self.session.scalar(
                pairing.where(
                    GiftingAgentPairing.viewer_id == viewer_id,
                    GiftingAgentPairing.expires_at > datetime.now(UTC),
                )
            )
        return await self.session.scalar(verified)

    async def revoke(self, credential_digest):
        await self.session.execute(
            delete(GiftingAgentPairing).where(
                GiftingAgentPairing.credential_digest == credential_digest,
                GiftingAgentPairing.code_digest.is_not(None),
            )
        )
        await self.session.execute(
            update(GiftingAgentPairing)
            .where(
                GiftingAgentPairing.credential_digest == credential_digest,
                GiftingAgentPairing.viewer_id.is_not(None),
            )
            .values(viewer_id=None)
        )
        await self.session.commit()

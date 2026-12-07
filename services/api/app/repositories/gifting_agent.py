"""Pairing storage shared by device approval and agent authentication."""

from datetime import UTC, datetime

from sqlalchemy import delete, func, select, text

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
            delete(GiftingAgentPairing).where(GiftingAgentPairing.expires_at <= datetime.now(UTC))
        )
        pending = await self.session.scalar(
            select(func.count())
            .select_from(GiftingAgentPairing)
            .where(GiftingAgentPairing.viewer_id.is_(None))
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

    async def approve(self, code_digest, viewer_id, expires_at):
        actor = await self.session.scalar(
            select(PersonBinding.person_id)
            .where(PersonBinding.user_id == viewer_id, PersonBinding.verified.is_(True))
            .with_for_update(read=True)
        )
        if actor is None:
            return False
        pairing = await self.session.scalar(
            select(GiftingAgentPairing)
            .where(
                GiftingAgentPairing.code_digest == code_digest,
                GiftingAgentPairing.viewer_id.is_(None),
                GiftingAgentPairing.expires_at > datetime.now(UTC),
            )
            .with_for_update()
        )
        if pairing is None:
            return False
        pairing.viewer_id = viewer_id
        pairing.code_digest = None
        pairing.expires_at = expires_at
        await self.session.commit()
        return True

    async def viewer(self, credential_digest):
        return await self.session.scalar(
            select(GiftingAgentPairing.viewer_id)
            .join(PersonBinding, PersonBinding.user_id == GiftingAgentPairing.viewer_id)
            .where(
                GiftingAgentPairing.credential_digest == credential_digest,
                GiftingAgentPairing.expires_at > datetime.now(UTC),
                PersonBinding.verified.is_(True),
            )
        )

    async def revoke(self, credential_digest):
        await self.session.execute(
            delete(GiftingAgentPairing).where(
                GiftingAgentPairing.credential_digest == credential_digest
            )
        )
        await self.session.commit()

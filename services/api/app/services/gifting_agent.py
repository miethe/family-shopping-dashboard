"""Issue an approval code for a locally generated, purpose-bound credential."""

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.exceptions import AppException, ForbiddenError, NotFoundError
from app.repositories.gifting_agent import GiftingAgentRepository

PREFIX = "cfa_"
CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
TOKEN = re.compile(r"cfa_[A-Za-z0-9_-]{43}")


def credential_digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


class GiftingAgentService:
    def __init__(self, session):
        self.repo = GiftingAgentRepository(session)

    @staticmethod
    def require_pairing():
        if settings.GIFTING_ASSISTANT == "off":
            raise ForbiddenError(message="The gifting assistant is off; new pairing is disabled.")

    async def start(self, digest):
        self.require_pairing()
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(12))
        expires = datetime.now(UTC) + timedelta(minutes=5)
        try:
            await self.repo.start(digest, credential_digest(code), expires)
        except IntegrityError:
            raise AppException("CONFLICT", "Start a fresh pairing.", 409) from None
        return code, expires

    async def approve(self, code, viewer):
        self.require_pairing()
        expires = datetime.now(UTC) + timedelta(hours=8)
        if not await self.repo.approve(credential_digest(code), viewer, expires):
            raise NotFoundError(message="Pairing code is invalid or expired")

    async def viewer(self, token):
        if TOKEN.fullmatch(token):
            return await self.repo.viewer(credential_digest(token))
        return None

    async def revoke(self, token):
        if TOKEN.fullmatch(token):
            await self.repo.revoke(credential_digest(token))

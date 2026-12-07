"""Issue an approval code for a locally generated, purpose-bound credential."""

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError

from app.core.exceptions import AppException, NotFoundError
from app.repositories.gifting_agent import GiftingAgentRepository

PREFIX = "cfa_"
CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
TOKEN = re.compile(r"cfa_[A-Za-z0-9_-]{43}")


def credential_digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


class GiftingAgentService:
    def __init__(self, session):
        self.repo = GiftingAgentRepository(session)

    async def start(self, digest):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(12))
        expires = datetime.now(UTC) + timedelta(minutes=5)
        try:
            await self.repo.start(digest, credential_digest(code), expires)
        except IntegrityError:
            raise AppException("CONFLICT", "Start a fresh pairing.", 409) from None
        return code, expires

    async def approve(self, code, viewer):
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

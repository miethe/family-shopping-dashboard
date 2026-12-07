"""Explicit device approval using a household member's existing sign-in."""

import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, SecretStr, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db, oauth2_scheme
from app.services.gifting_agent import CODE_ALPHABET, GiftingAgentService

router = APIRouter(prefix="/gifting/chat/pair", tags=["gifting agent"])
TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


@router.get("", include_in_schema=False)
async def pairing_page():
    return FileResponse(
        TEMPLATES / "gifting_agent_pair.html", media_type="text/html", headers=PAGE_HEADERS
    )


@router.get("/page.js", include_in_schema=False)
async def pairing_script():
    return FileResponse(
        TEMPLATES / "gifting_agent_pair.js", media_type="text/javascript", headers=PAGE_HEADERS
    )


class PairStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credential_digest: SecretStr

    @field_validator("credential_digest")
    @classmethod
    def validate_digest(cls, value):
        if not re.fullmatch(r"[0-9a-f]{64}", value.get_secret_value()):
            raise ValueError("Invalid pairing request")
        return value


class PairCode(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: SecretStr

    @field_validator("code")
    @classmethod
    def validate_code(cls, value):
        code = value.get_secret_value().strip().upper()
        if not re.fullmatch(rf"[{CODE_ALPHABET}]{{12}}", code):
            raise ValueError("Invalid pairing code")
        return SecretStr(code)


class PairChallenge(BaseModel):
    code: str
    expires_at: datetime


@router.post("/start", response_model=PairChallenge, status_code=201)
async def start(data: PairStart, response: Response, session: AsyncSession = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    code, expires_at = await GiftingAgentService(session).start(
        data.credential_digest.get_secret_value()
    )
    return PairChallenge(code=code, expires_at=expires_at)


@router.post("/approve", status_code=204)
async def approve(
    data: PairCode,
    user: int = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    await GiftingAgentService(session).approve(data.code.get_secret_value(), user)
    return Response(status_code=204)


@router.post("/revoke", status_code=204)
async def revoke(
    credentials: HTTPAuthorizationCredentials = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_db),
):
    await GiftingAgentService(session).revoke(credentials.credentials)
    return Response(status_code=204)

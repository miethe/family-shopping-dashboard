"""Refresh credentials are secrets in repr/validation diagnostics."""

import re

from pydantic import BaseModel, Field, SecretStr, field_validator

from app.schemas.user import TokenResponse


class SessionTokenRequest(BaseModel):
    refresh_token: SecretStr = Field(min_length=43, max_length=43)

    @field_validator("refresh_token")
    @classmethod
    def valid_credential(cls, value: SecretStr) -> SecretStr:
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", value.get_secret_value()) is None:
            raise ValueError("Invalid session")
        return value


class SessionTokenResponse(TokenResponse):
    refresh_token: str
    refresh_expires_in: int

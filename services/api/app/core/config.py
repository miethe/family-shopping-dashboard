"""Application configuration using Pydantic Settings."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _parse_household_emails(value: str) -> frozenset[str]:
    return frozenset(email.strip().lower() for email in value.split(",") if email.strip())


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    DATABASE_URL: str = "postgresql+psycopg://postgres:postgres@localhost:5432/family_gifting"
    APPLE_HOUSEHOLD_EMAILS: str = ""
    HOUSEHOLD_EMAILS: str = ""
    HOUSEHOLD_OWNER_USER_ID: int | None = Field(default=None, ge=1)
    FAMILY_RECORD_INTERESTS_ENABLED: bool = False
    GIFTING_ASSISTANT: Literal["included", "byo", "off"] = "included"
    LOOKUP_PROVIDER: Literal["estate", "brave", "off"] = "off"
    LOOKUP_ESTATE_SEARCH_URL: str = ""
    LOOKUP_PREMIUM_REQUIRED: bool = False
    BRAVE_SEARCH_API_KEY: SecretStr = SecretStr("")

    @field_validator("HOUSEHOLD_OWNER_USER_ID", mode="before")
    @classmethod
    def empty_owner_is_unconfigured(cls, value):
        return None if value == "" else value

    @field_validator("LOOKUP_ESTATE_SEARCH_URL")
    @classmethod
    def validate_estate_url(cls, value: str) -> str:
        if not value:
            return ""
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or not url.port
            or url.path not in {"", "/search"}
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or any(char.isspace() for char in value)
        ):
            raise ValueError("expected an HTTP(S) search URL with a host and port")
        return f"{url.scheme}://{url.netloc}/search"

    CATALOG_MARKS_ENABLED: bool = False
    CATALOG_MARKS_DIR: str = "/var/lib/family-gifting/marks"

    @property
    def apple_household_emails(self) -> frozenset[str]:
        return _parse_household_emails(self.APPLE_HOUSEHOLD_EMAILS) or _parse_household_emails(
            self.HOUSEHOLD_EMAILS
        )

    API_PORT: int = 8000
    DEBUG: bool = False
    JWT_SECRET_KEY: str = "dev-secret-key-change-in-production"
    AUTH_SESSION_IDLE_DAYS: int = Field(default=30, ge=1, le=30)
    AUTH_SESSION_MAX_DAYS: int = Field(default=180, ge=1, le=180)
    CORS_ORIGINS: str = "http://localhost:3000"
    UPLOAD_DIR: str = "/tmp/uploads"
    MAX_UPLOAD_MB: int = 10
    CDN_BASE_URL: str | None = None
    PUBLIC_API_URL: str | None = None

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


settings = Settings()

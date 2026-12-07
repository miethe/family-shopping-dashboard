"""Wire types for the deterministic, viewer-scoped chat fallback."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.gifting_action import ActionPreview, DatabaseId


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occurrence_id: DatabaseId | None = None
    person_id: DatabaseId | None = None
    target: int | None = Field(default=None, strict=True, ge=0, le=2_147_483_647)
    create: Literal[True] | None = None


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(max_length=1000)
    occurrence_id: DatabaseId | None = None
    continuation: str | None = Field(default=None, max_length=4000)
    selection: Selection | None = None


class Option(BaseModel):
    label: str
    selection: Selection


class Followup(BaseModel):
    kind: Literal["occurrence", "recipient", "target", "create_recipient"]
    continuation: str
    options: list[Option] = Field(default_factory=list)


class ChatReply(BaseModel):
    reply: str
    preview: ActionPreview | None = None
    followup: Followup | None = None
    gift_continuation: str | None = None

"""Bulk import of a reviewed recipient and gift list into one event occurrence."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

# The app's own closet vocabulary: an idea, something still to buy, or a gift that has
# moved on. Each state maps onto an occurrence phase plus the existing catalog status.
ImportStatus = Literal["idea", "to_buy", "bought", "wrapped", "given"]
DatabaseId = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def reject_control_characters(value: str) -> str:
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Text cannot contain control characters")
    return value


class ImportGift(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    status: ImportStatus = "idea"
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)] = 1
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return reject_control_characters(value)

    @field_validator("unit_price")
    @classmethod
    def normalize_price(cls, value: Decimal | None) -> Decimal | None:
        return value.quantize(Decimal("0.01")) if value is not None else None


class ExistingPerson(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["existing"]
    person_id: DatabaseId


class NewPerson(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["new"]
    name: Name
    # The reviewer explicitly chose a second person with an existing name.
    allow_duplicate: bool = False

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return reject_control_characters(value)


ImportPerson = Annotated[ExistingPerson | NewPerson, Field(discriminator="mode")]


class ImportRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    person: ImportPerson
    group: Name | None = None
    gifts: list[ImportGift] = Field(default_factory=list, max_length=50)

    @field_validator("group")
    @classmethod
    def clean_group(cls, value: str | None) -> str | None:
        return reject_control_characters(value) if value is not None else None


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    occurrence_id: DatabaseId
    rows: list[ImportRow] = Field(min_length=1, max_length=200)


class ImportProblem(BaseModel):
    key: str | None = None
    message: str


class ImportSkippedGift(BaseModel):
    key: str
    person_name: str
    gift_name: str
    reason: str


class ImportRowResult(BaseModel):
    key: str
    person_id: int | None
    person_name: str
    person: Literal["created", "matched"]
    group: str | None = None
    planned: bool
    gifts_created: int
    gifts_skipped: int


class ImportSummary(BaseModel):
    occurrence_id: int
    occurrence_name: str
    people_created: int
    people_matched: int
    recipients_planned: int
    gifts_created: int
    gifts_skipped: int
    groups_created: list[str]
    groups_extended: list[str]
    rows: list[ImportRowResult]
    skipped: list[ImportSkippedGift]


class ImportPreview(BaseModel):
    ok: bool
    problems: list[ImportProblem]
    summary: ImportSummary | None


class ImportReceipt(BaseModel):
    receipt_id: UUID
    request_id: UUID
    replayed: bool
    summary: ImportSummary

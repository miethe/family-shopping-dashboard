"""Structured commands for the authenticated gifting action API."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

ActionType = Literal["record_purchase", "save_idea"]
ActionPhase = Literal["bought", "considering"]
DatabaseId = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]


class GiftAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ActionType
    occurrence_id: DatabaseId
    person_id: DatabaseId
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    quantity: DatabaseId = 1
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    currency: Literal["USD"] = "USD"

    @field_validator("name")
    @classmethod
    def reject_null_character(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Name cannot contain a null character")
        return value

    @field_validator("unit_price")
    @classmethod
    def normalize_price(cls, value: Decimal | None) -> Decimal | None:
        return value.copy_abs().quantize(Decimal("0.01")) if value is not None else None

    @property
    def phase(self) -> ActionPhase:
        return "bought" if self.type == "record_purchase" else "considering"


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    action: GiftAction


class ActionConfirmation(ActionRequest):
    preview_token: str = Field(pattern=r"^[0-9]{1,12}\.[0-9a-f]{64}$")


class ActionCoverage(BaseModel):
    target: int
    bought_before: int
    bought_after: int
    ideas_before: int
    ideas_after: int
    remaining_before: int
    remaining_after: int


class ActionPreview(ActionRequest):
    preview_token: str
    expires_at: datetime
    occurrence_name: str
    occurrence_date: date
    recipient_name: str
    phase: ActionPhase
    coverage: ActionCoverage


class ActionReceipt(BaseModel):
    receipt_id: UUID
    request_id: UUID
    type: ActionType
    occurrence_id: int
    person_id: int
    gift_id: int
    placement_id: int
    status: Literal["applied", "undone"]

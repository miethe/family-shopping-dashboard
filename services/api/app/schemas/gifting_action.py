"""Structured commands for the authenticated gifting action API."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

ActionType = Literal[
    "record_purchase",
    "save_idea",
    "plan_recipient",
    "create_recipient",
    "set_budget",
    "mark_bought",
    "create_event",
    "add_to_group",
    "add_interests",
]
ActionPhase = Literal["bought", "considering"]
DatabaseId = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]


class GiftAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["record_purchase", "save_idea"]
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


class RecipientAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    occurrence_id: DatabaseId


class PlanRecipient(RecipientAction):
    type: Literal["plan_recipient"]
    person_id: DatabaseId
    target: int = Field(strict=True, ge=0, le=2_147_483_647)


class CreateRecipient(RecipientAction):
    type: Literal["create_recipient"]
    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
        ),
    ]
    target: int = Field(strict=True, ge=0, le=2_147_483_647)


class SetBudget(RecipientAction):
    type: Literal["set_budget"]
    person_id: DatabaseId
    amount: Decimal = Field(ge=0, max_digits=10, decimal_places=2)

    @field_validator("amount")
    @classmethod
    def normalize_amount(cls, value: Decimal) -> Decimal:
        return value.copy_abs().quantize(Decimal("0.01"))


class MarkBought(RecipientAction):
    type: Literal["mark_bought"]
    person_id: DatabaseId
    placement_id: DatabaseId
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)

    @field_validator("unit_price")
    @classmethod
    def normalize_price(cls, value: Decimal | None) -> Decimal | None:
        return GiftAction.normalize_price(value)


ShortText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class CreateEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["create_event"]
    name: ShortText
    date: date
    occasion_type: Literal["holiday", "recurring", "other"] = "other"


class AddToGroup(RecipientAction):
    type: Literal["add_to_group"]
    person_id: DatabaseId
    group_name: ShortText


class AddInterests(RecipientAction):
    type: Literal["add_interests"]
    person_id: DatabaseId
    interests: list[ShortText] = Field(min_length=1, max_length=10)


GiftingOperation = Annotated[
    GiftAction
    | PlanRecipient
    | CreateRecipient
    | SetBudget
    | MarkBought
    | CreateEvent
    | AddToGroup
    | AddInterests,
    Field(discriminator="type"),
]


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    action: GiftingOperation


class ActionConfirmation(ActionRequest):
    preview_token: str = Field(pattern=r"^[0-9]{1,12}\.[0-9a-f]{64}$")


class CoverageCounts(BaseModel):
    target: int | None
    bought_before: int
    bought_after: int
    ideas_before: int
    ideas_after: int
    remaining_before: int
    remaining_after: int


class ActionCoverage(CoverageCounts):
    target_before: int | None = None


class GiftActionCoverage(CoverageCounts):
    target: int


class PreviewDetails(ActionRequest):
    preview_token: str
    expires_at: datetime
    occurrence_name: str
    occurrence_date: date
    recipient_name: str


class GiftActionPreview(PreviewDetails):
    action: GiftAction
    phase: ActionPhase
    coverage: GiftActionCoverage


class ActionPreview(PreviewDetails):
    phase: ActionPhase | None
    coverage: ActionCoverage
    budget_before: Decimal | None = None
    gift_name: str | None = None
    gift_quantity: int | None = None
    unit_price_before: Decimal | None = None
    group_is_new: bool | None = None
    interests_added: list[str] | None = None


class ActionReceipt(BaseModel):
    receipt_id: UUID
    request_id: UUID
    type: ActionType
    occurrence_id: int
    person_id: int
    gift_id: int | None
    placement_id: int | None
    status: Literal["applied", "undone"]

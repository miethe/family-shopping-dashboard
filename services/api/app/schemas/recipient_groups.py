"""Viewer-scoped recipient groups and event budgets."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from app.schemas.base import BaseSchema
from app.schemas.gifting import ClosetShelf

GroupShape = Literal["per_person", "shared_pot", "exchange"]


class RecipientGroupCreate(BaseSchema):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    shape: GroupShape
    count_target: int | None = Field(default=None, ge=0, le=2147483647)
    money_target: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    member_ids: set[Annotated[int, Field(gt=0)]]

    @model_validator(mode="after")
    def validate_shape(self):
        if self.shape == "shared_pot" and self.count_target is not None:
            raise ValueError("A shared pot has a budget target only")
        return self


class GroupCandidate(BaseSchema):
    id: int
    name: str
    photo_url: str | None


class GroupProgress(BaseSchema):
    bought: int = 0
    planned_count: int = 0
    spent: Decimal = Decimal(0)
    planned: Decimal = Decimal(0)


class GroupPerson(ClosetShelf):
    progress: GroupProgress | None
    count_target: int | None
    money_target: Decimal | None
    covered: bool | None


class FairnessGap(BaseSchema):
    ahead: str
    behind: str
    count: int
    money: Decimal


class GroupCard(BaseSchema):
    id: str
    name: str
    shape: GroupShape
    is_kids: bool = False
    people: list[GroupPerson]
    progress: GroupProgress | None
    count_target: int | None
    money_target: Decimal | None
    unit_count_target: int | None
    unit_money_target: Decimal | None
    covered: int | None
    eligible: int | None
    fairness: FairnessGap | None = None


class BudgetSegment(BaseSchema):
    id: str
    name: str
    spent: Decimal
    planned: Decimal


class RecipientGroupsView(BaseSchema):
    name: str
    date: date
    closed: bool
    budget_total: Decimal | None
    total: GroupProgress
    segments: list[BudgetSegment]
    groups: list[GroupCard]
    ungrouped: list[GroupPerson]
    candidates: list[GroupCandidate]

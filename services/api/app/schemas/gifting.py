"""Surface-independent DTOs for event gifting."""

from datetime import date
from decimal import Decimal
from typing import Literal, get_args

from pydantic import Field, HttpUrl

from app.schemas.base import BaseSchema
from app.schemas.catalog import CatalogEntry

Phase = Literal["considering", "bought", "in_hand", "wrapped", "given"]


class OccurrenceCreate(BaseSchema):
    occasion_id: int
    date: date
    budget_total: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)


class OccurrenceUpdate(BaseSchema):
    closed: bool


class Allowance(BaseSchema):
    money_allowance: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    count_allowance: int | None = Field(default=None, ge=0)


class RecipientPlanUpdate(Allowance):
    start_planning: bool = False


class PlacementCreate(BaseSchema):
    gift_id: int
    quantity: int = Field(default=1, ge=1)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)


class PlacementUpdate(BaseSchema):
    phase: Phase


class CaptureCreate(BaseSchema):
    brand_id: int | None = Field(None, gt=0)
    store_ids: list[int] = Field(default_factory=list)
    name: str = Field(min_length=1, max_length=255)
    url: HttpUrl | None = None
    price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    person_id: int | None = None
    occurrence_id: int | None = None
    kind: Literal["ideas", "wishlist"] = "ideas"


class GiftCard(BaseSchema):
    id: int
    name: str
    url: str | None = None
    price: Decimal | None = None
    placement_id: int | None = None
    phase: Phase = "considering"
    quantity: int = 1


class Totals(BaseSchema):
    spent: Decimal = Decimal("0")
    planned: Decimal = Decimal("0")
    purchased_count: int = 0
    unknown_prices: int = 0
    phases: dict[str, int] = Field(default_factory=lambda: dict.fromkeys(get_args(Phase), 0))


class EnvelopeView(Allowance, Totals):
    # Opaque public id (RecipientEnvelope.public_id), never the integer primary key.
    id: str
    person_id: int
    person_name: str
    is_own: bool = False
    spent: Decimal | None = None
    planned: Decimal | None = None
    purchased_count: int | None = None
    unknown_prices: int | None = None
    phases: dict[str, int] | None = None
    remaining_money: Decimal | None = None
    remaining_count: int | None = None
    gifts: list[GiftCard]


class OccurrenceView(Totals):
    id: int
    occasion_id: int
    name: str
    date: date
    closed: bool
    budget_total: Decimal | None = None
    allocated: Decimal = Decimal("0")
    allowance_over_budget: Decimal | None = None
    gifts_not_given: int = 0
    people_without_bought_gifts: int = 0
    remaining_money: Decimal | None = None
    envelopes: list[EnvelopeView]


class PersonView(BaseSchema):
    id: int
    name: str
    interests: list[str]
    ideas: list[GiftCard]
    wishlist: list[GiftCard]
    past_gifts: list[GiftCard]
    occasions: list[OccurrenceView]


class EventRollup(Totals):
    occasion_id: int
    name: str
    budget_total: Decimal | None = None
    allocated: Decimal
    occurrences: list[OccurrenceView]


class YearRollup(Totals):
    year: int
    allocated: Decimal
    budget_total: Decimal | None = None
    events: list[EventRollup]


ClosetState = Literal["idea", "to_buy", "bought", "wrapped", "given"]


class ClosetGift(BaseSchema):
    brand: CatalogEntry | None = None
    id: int
    name: str
    url: str | None
    image_url: str | None
    price: Decimal | None
    quantity: int
    state: ClosetState


class ClosetShelf(BaseSchema):
    person_id: int
    person_name: str
    photo_url: str | None
    is_own: bool
    gifts: list[ClosetGift]


class ClosetView(BaseSchema):
    name: str
    date: date
    shelves: list[ClosetShelf]


class RollCallPerson(BaseSchema):
    person_id: int
    person_name: str
    photo_url: str | None
    is_child: bool
    linked: bool
    group: str | None = None
    bought: int
    ideas: int
    remaining: int
    target: int


class UnmatchedIdea(BaseSchema):
    id: int
    name: str
    image_url: str | None
    price: Decimal | None


class RollCallView(BaseSchema):
    name: str
    date: date
    closed: bool
    roster: Literal["planned", "suggested"]
    people: list[RollCallPerson]
    suggested_people: list[RollCallPerson]
    ideas: list[UnmatchedIdea]


class QuickMatch(BaseSchema):
    gift_id: int = Field(gt=0)
    person_id: int = Field(gt=0)


class PlacementReceipt(BaseSchema):
    placement_id: int


class MatchReceipt(PlacementReceipt):
    undo_token: str


class UndoMatch(BaseSchema):
    undo_token: str = Field(pattern=r"^[0-9a-f]{64}$")

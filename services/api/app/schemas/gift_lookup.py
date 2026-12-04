"""Gift lookup requests and transient results."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, PositiveInt

from app.schemas.catalog import CatalogEntry, CatalogName


class GiftLookupDraft(BaseModel):
    name: CatalogName
    brand_id: PositiveInt | None = None
    store_id: PositiveInt | None = None


class GiftLookupAvailability(BaseModel):
    status: Literal["off", "available", "premium_required"]


class GiftLookupPremium(BaseModel):
    status: Literal["premium_required"] = "premium_required"


class GiftLookupOffer(BaseModel):
    store: CatalogEntry | str
    price: Decimal
    price_unsure: bool
    currency: str | None
    url: str


class GiftLookupResults(BaseModel):
    status: Literal["results"] = "results"
    pictures: list[str] = Field(default_factory=list)
    seen_at: list[GiftLookupOffer] = Field(default_factory=list)
    looked_up_at: datetime

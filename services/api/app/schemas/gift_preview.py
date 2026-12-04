"""Request and result types for a read-only gift link preview."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.catalog import CatalogEntry


class GiftLinkRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class GiftLinkPreview(BaseModel):
    status: Literal["preview"] = "preview"
    title: str | None
    image_url: str | None
    price: Decimal | None
    price_unsure: bool
    currency: str | None
    store: CatalogEntry | None
    brand_guess: CatalogEntry | None
    url: str


class ShopRefusal(BaseModel):
    status: Literal["shop_refused"] = "shop_refused"
    url: str
    reason: str

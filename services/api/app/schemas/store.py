"""Store schemas for CRUD operations."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.catalog import CatalogName


class StoreBase(BaseModel):
    """Base store schema with shared fields."""

    name: CatalogName
    url: str | None = Field(None, description="Optional URL to store website or product page")


class StoreCreate(StoreBase):
    """Schema for creating a new store."""

    pass


class StoreUpdate(BaseModel):
    """Schema for updating an existing store (all fields optional for partial updates)."""

    name: CatalogName | None = None
    url: str | None = Field(None, description="Optional URL to store website or product page")


class StoreResponse(StoreBase):
    """Schema for store responses including database fields."""

    id: int
    domain: str | None = None
    mark_url: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class StoreWithGiftCount(StoreResponse):
    """Store response with count of associated gifts (for analytics)."""

    gift_count: int = Field(0, description="Number of gifts associated with this store")

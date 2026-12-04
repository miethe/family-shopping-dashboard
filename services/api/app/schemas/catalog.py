"""DTOs for the store and brand pickers."""

from typing import Annotated

from pydantic import BaseModel, StringConstraints

CatalogName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class CatalogCreate(BaseModel):
    name: CatalogName


class CatalogEntry(CatalogCreate):
    id: int
    domain: str | None = None
    mark_url: str | None = None

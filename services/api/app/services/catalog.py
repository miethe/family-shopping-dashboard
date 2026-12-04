"""Catalog DTO conversion and deterministic brand guesses."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.marks import valid_mark_ref
from app.models.brand import Brand
from app.models.store import Store
from app.repositories.catalog import CatalogRepository
from app.schemas.base import PaginatedResponse
from app.schemas.catalog import CatalogCreate, CatalogEntry


def mark_url(ref: str | None) -> str | None:
    if settings.CATALOG_MARKS_ENABLED and valid_mark_ref(ref):
        return f"/catalog-marks/{ref}"
    return None


def catalog_entry(row: Store | Brand) -> CatalogEntry:
    return CatalogEntry(
        id=row.id, name=row.name, domain=row.domain, mark_url=mark_url(row.mark_ref)
    )


class BrandService:
    def __init__(self, session: AsyncSession):
        self.repo = CatalogRepository(session, Brand)

    async def list(self, cursor: int | None, limit: int, q: str) -> PaginatedResponse[CatalogEntry]:
        rows, has_more, next_cursor = await self.repo.directory(cursor, limit, q)
        return PaginatedResponse(
            items=[catalog_entry(row) for row in rows], has_more=has_more, next_cursor=next_cursor
        )

    async def create(self, data: CatalogCreate) -> CatalogEntry:
        row, _ = await self.repo.get_or_create(data.name)
        return catalog_entry(row)

    async def recents(self, user_id: int, limit: int) -> list[CatalogEntry]:
        return [catalog_entry(row) for row in await self.repo.recents(user_id, limit)]

    async def guess(self, gift_name: str) -> list[CatalogEntry]:
        name = gift_name.casefold()
        # Match the most specific known name first, then keep the tie order stable.
        rows = await self.repo.matching_brands(name)
        return [catalog_entry(row) for row in rows]

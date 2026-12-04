"""Store repository."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.store import GiftStore, Store
from app.repositories.catalog import CatalogRepository


class StoreRepository(CatalogRepository[Store]):
    def __init__(self, session: AsyncSession):
        super().__init__(session, Store)

    async def gift_count(self, store_id: int) -> int:
        stmt = select(func.count(GiftStore.id)).where(GiftStore.store_id == store_id)
        return (await self.session.execute(stmt)).scalar_one()

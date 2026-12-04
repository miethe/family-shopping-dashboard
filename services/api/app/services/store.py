"""Store CRUD and picker operations."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.store import Store
from app.repositories.store import StoreRepository
from app.schemas.store import StoreCreate, StoreResponse, StoreUpdate, StoreWithGiftCount
from app.services.catalog import mark_url


def store_response(store: Store) -> StoreResponse:
    return StoreResponse.model_validate(store).model_copy(
        update={"mark_url": mark_url(store.mark_ref)}
    )


class StoreService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = StoreRepository(session)

    async def create(self, data: StoreCreate) -> StoreResponse:
        return await self.get_or_create(data.name, data.url)

    async def get_or_create(self, name: str, url: str | None = None) -> StoreResponse:
        store, _ = await self.repo.get_or_create(name, url=url)
        return store_response(store)

    async def get(self, store_id: int) -> StoreResponse | None:
        store = await self.repo.get(store_id)
        return store_response(store) if store is not None else None

    async def get_with_gift_count(self, store_id: int) -> StoreWithGiftCount | None:
        store = await self.get(store_id)
        if store is None:
            return None
        return StoreWithGiftCount(
            **store.model_dump(), gift_count=await self.repo.gift_count(store_id)
        )

    async def list_stores(
        self, cursor: int | None = None, limit: int = 50, q: str = ""
    ) -> tuple[list[StoreResponse], bool, int | None]:
        stores, has_more, next_cursor = await self.repo.directory(cursor, limit, q)
        return [store_response(store) for store in stores], has_more, next_cursor

    async def search(self, query: str, limit: int = 20) -> list[StoreResponse]:
        stores, _, _ = await self.list_stores(limit=limit, q=query)
        return stores

    async def recents(self, user_id: int, limit: int) -> list[StoreResponse]:
        return [store_response(store) for store in await self.repo.recents(user_id, limit)]

    async def update(self, store_id: int, data: StoreUpdate) -> StoreResponse | None:
        fields = data.model_dump(exclude_none=True)
        if not fields:
            return await self.get(store_id)
        store = await self.repo.rename_fields(store_id, fields)
        return store_response(store) if store is not None else None

    async def delete(self, store_id: int) -> bool:
        return await self.repo.delete(store_id)

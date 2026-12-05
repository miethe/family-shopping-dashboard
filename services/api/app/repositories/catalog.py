"""Store and brand directory queries."""

from typing import TypeVar

from sqlalchemy import and_, func, inspect, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from tldextract import TLDExtract

from app.core.exceptions import AppException
from app.models.brand import Brand
from app.models.gift import Gift
from app.models.store import GiftStore, Store
from app.repositories.base import BaseRepository
from app.repositories.gift_visibility import visible_gift_predicate
from app.repositories.person_binding import recipient_ids_for

Entry = TypeVar("Entry", Brand, Store)

# Use the packaged public suffix list. Catalog lookup never fetches a remote list.
domain_parts = TLDExtract(cache_dir=None, suffix_list_urls=(), include_psl_private_domains=True)


class CatalogRepository(BaseRepository[Entry]):
    async def store_for_host(self, host: str) -> Entry | None:
        domain = domain_parts(host).top_domain_under_public_suffix
        if not domain:
            return None
        return await self.session.scalar(
            select(self.model)
            .where(func.lower(self.model.domain) == domain.lower())
            .order_by(self.model.id)
            .limit(1)
        )

    async def get_by_name(self, name: str) -> Entry | None:
        key = name.strip().casefold()
        entry = await self.session.scalar(select(self.model).where(self.model.name_key == key))
        if entry is not None or self.model is Brand:
            return entry
        # Older stores retain their IDs and names, even when they already overlap.
        legacy = await self.session.scalars(
            select(self.model).where(self.model.name_key.is_(None)).order_by(self.model.id)
        )
        return next((row for row in legacy if row.name.strip().casefold() == key), None)

    async def get_or_create(self, name: str, **fields) -> tuple[Entry, bool]:
        name = name.strip()
        existing = await self.get_by_name(name)
        if existing is not None:
            return existing, False
        try:
            async with self.session.begin_nested():
                entry = await self.create(
                    {"name": name, "name_key": name.casefold(), **fields}, commit=False
                )
        except IntegrityError:
            existing = await self.get_by_name(name)
            if existing is None:
                raise
            return existing, False
        await self.session.commit()
        return entry, True

    async def rename_fields(self, identifier: int, fields: dict) -> Entry | None:
        if "name" in fields:
            existing = await self.get_by_name(fields["name"])
            if existing is not None and existing.id != identifier:
                raise AppException("CONFLICT", "That name already exists", 409)
            fields = {**fields, "name_key": fields["name"].casefold()}
        try:
            return await self.update(identifier, fields)
        except IntegrityError as exc:
            await self.session.rollback()
            raise AppException("CONFLICT", "That name already exists", 409) from exc

    async def directory(
        self, cursor: int | None = None, limit: int = 50, query: str = ""
    ) -> tuple[list[Entry], bool, int | None]:
        name = func.lower(self.model.name)
        stmt = select(self.model).order_by(name, self.model.id)
        if query:
            stmt = stmt.where(self.model.name.icontains(query.strip(), autoescape=True))
        if cursor is not None:
            boundary = select(name).where(self.model.id == cursor).scalar_subquery()
            stmt = stmt.where(or_(name > boundary, and_(name == boundary, self.model.id > cursor)))
        rows = list(await self.session.scalars(stmt.limit(limit + 1)))
        has_more = len(rows) > limit
        return rows[:limit], has_more, rows[limit - 1].id if has_more else None

    async def recents(self, user_id: int, limit: int) -> list[Entry]:
        # Use the shared visibility predicate before grouping or ranking any gift usage.
        gift = aliased(Gift)
        gifts = inspect(gift).selectable
        source = gifts
        if self.model is Store:
            links = GiftStore.__table__
            source = links.join(gifts, links.c.gift_id == gifts.c.id)
            entry_id = links.c.store_id
            used_at = links.c.created_at
        else:
            entry_id = gifts.c.brand_id
            used_at = gifts.c.updated_at
        latest = (
            select(entry_id.label("entry_id"), func.max(used_at).label("last_used"))
            .select_from(source)
            .where(entry_id.is_not(None), visible_gift_predicate(recipient_ids_for(user_id, self.session.info.get("gift_viewer_person_id")), gift))
            .group_by(entry_id)
            .subquery()
        )
        stmt = (
            select(self.model)
            .join(latest, latest.c.entry_id == self.model.id)
            .order_by(latest.c.last_used.desc(), self.model.id.desc())
            .limit(limit)
        )
        return list(await self.session.scalars(stmt))

    async def matching_brands(self, gift_name: str) -> list[Entry]:
        stmt = select(self.model).order_by(
            func.length(self.model.name_key).desc(), self.model.name_key, self.model.id
        )
        return [
            row
            for row in await self.session.scalars(stmt)
            if row.name_key and row.name_key in gift_name
        ]

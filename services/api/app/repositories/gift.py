"""Gift repository with search and relationship loading capabilities."""

from collections import defaultdict
from collections.abc import Collection

from sqlalchemy import asc, delete, desc, distinct, exists, func, or_, select, union
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import settings
from app.core.exceptions import AppException, NotFoundError, ValidationError
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftRecipientHold, GiftReveal
from app.models.list import List
from app.models.list_item import ListItem
from app.models.occasion import Occasion
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.tag import gift_tags
from app.repositories.base import BaseRepository
from app.repositories.creator_wish import projected_field
from app.repositories.gift_catalog import replace_gift_stores, require_brand, require_stores
from app.repositories.gift_visibility import masked_wish_predicate, record_purchase_account
from app.repositories.placement_status import (
    PHASE_BY_STATUS,
    STANDALONE_STATUS,
    STATUS_BY_PHASE,
    catalog_placement_visible,
    catalog_status,
    synced_metadata,
)


class GiftRepository(BaseRepository[Gift]):
    """
    Repository for Gift entity with specialized search and relationship queries.

    Extends BaseRepository with:
    - Name-based search (case-insensitive ILIKE)
    - Tag filtering
    - Eager loading of relationships (tags, list_items)
    - Optimized queries to avoid N+1 problems

    Example:
        ```python
        repo = GiftRepository(session)

        # Search by name
        results = await repo.search_by_name("lego")

        # Filter by tag
        electronics = await repo.get_by_tag(tag_id=5)

        # Eager load relationships
        gift = await repo.get_with_tags(gift_id=123)
        for tag in gift.tags:
            print(tag.name)
        ```
    """

    def __init__(self, session: AsyncSession):
        """
        Initialize repository with async database session.

        Args:
            session: SQLAlchemy async session for database operations
        """
        super().__init__(session, Gift)

    async def status_placements(self, gift_ids: list[int], *, lock: bool = False):
        if not gift_ids:
            return {}
        query = (
            select(OccurrenceGift, Occurrence, Occasion.name)
            .join(Gift, Gift.id == OccurrenceGift.gift_id)
            .join(RecipientEnvelope, RecipientEnvelope.id == OccurrenceGift.envelope_id)
            .join(Occurrence, Occurrence.id == RecipientEnvelope.occurrence_id)
            .join(Occasion, Occasion.id == Occurrence.occasion_id)
            .where(
                OccurrenceGift.gift_id.in_(gift_ids),
                catalog_placement_visible(
                    self.session.info.get("gift_viewer_id"),
                    self.session.info.get("gift_viewer_person_id"),
                ),
            )
            .order_by(Occurrence.date, Occurrence.id, OccurrenceGift.id)
        )
        if lock:
            query = query.with_for_update(of=(OccurrenceGift, Occurrence))
        by_gift = defaultdict(list)
        for item, event, name in (await self.session.execute(query)).all():
            by_gift[item.gift_id].append((item, event, name))
        return by_gift

    async def lock_for_update(self, gift_id: int) -> Gift | None:
        return await self.session.scalar(select(Gift).where(Gift.id == gift_id).with_for_update())

    async def lock_masked_wish(self, gift_id: int) -> Gift | None:
        user_id = self.session.info.get("gift_viewer_id")
        if user_id is None:
            return None
        person_id = self.session.info.get("gift_viewer_person_id")
        return await self.session.scalar(
            select(Gift).where(Gift.id == gift_id, masked_wish_predicate(user_id, person_id))
            .with_for_update()
            .execution_options(gift_write_receipt=True, populate_existing=True)
        )

    async def place_unplaced_wish(self, gift: Gift, occurrence_id: int) -> None:
        await self.holiday_for_placement(occurrence_id)
        placed = await self.session.scalar(
            select(OccurrenceGift.id).where(OccurrenceGift.gift_id == gift.id).limit(1)
            .execution_options(gift_write_receipt=True)
        )
        if placed is None:
            await self.place_new_holiday_gift(gift, occurrence_id, gift.creator_wish["person_ids"])

    async def record_purchase(self, gift_id: int) -> None:
        await record_purchase_account(self.session, gift_id, self.session.info.get("gift_viewer_id"))

    async def require_catalog(self, brand_id: int | None, store_ids: list[int] | None) -> None:
        await require_brand(self.session, brand_id)
        if store_ids:
            await require_stores(self.session, store_ids)

    async def commit(self) -> None:
        await self.session.commit()

    async def require_person(self, person_id: int) -> None:
        if await self.session.get(Person, person_id) is None:
            raise NotFoundError(message="Person not found")

    async def recipient_ids(self, gift_id: int) -> list[int]:
        return list((await self.session.scalars(
            select(GiftPerson.person_id).where(
                GiftPerson.gift_id == gift_id, GiftPerson.role == GiftPersonRole.RECIPIENT
            )
        )).all())

    async def holiday_for_placement(self, occurrence_id: int) -> Occurrence:
        holiday = await self.session.scalar(
            select(Occurrence).where(Occurrence.id == occurrence_id).with_for_update()
        )
        if holiday is None:
            raise NotFoundError(message="Holiday not found")
        if holiday.closed:
            raise AppException("CONFLICT", "Reopen the holiday to add a gift", 409)
        return holiday

    async def holiday_envelope(self, occurrence_id: int, person_id: int) -> RecipientEnvelope:
        envelope = await self.session.scalar(select(RecipientEnvelope).where(
            RecipientEnvelope.occurrence_id == occurrence_id, RecipientEnvelope.person_id == person_id
        ))
        if envelope is None:
            envelope = RecipientEnvelope(occurrence_id=occurrence_id, person_id=person_id)
            self.session.add(envelope)
            await self.session.flush()
        return envelope

    @staticmethod
    def holiday_can_move(placements) -> bool:
        return len({event.id for _, event, _ in placements}) == 1 and all(
            not event.closed and item.source_list_item_id is None and item.phase in {"considering", "bought"}
            for item, event, _ in placements
        )

    async def set_gift_holiday(self, gift: Gift, occurrence_id: int, person_ids: list[int]) -> None:
        placements = (await self.status_placements([gift.id], lock=True)).get(gift.id, [])
        if placements and all(event.id == occurrence_id for _, event, _ in placements):
            return
        if placements and not self.holiday_can_move(placements):
            raise AppException("CONFLICT", "Manage existing placements in their holiday", 409)
        await self.holiday_for_placement(occurrence_id)
        if placements:
            for item, _, _ in placements:
                person_id = await self.session.scalar(
                    select(RecipientEnvelope.person_id).where(RecipientEnvelope.id == item.envelope_id)
                )
                envelope = await self.holiday_envelope(occurrence_id, person_id)
                item.envelope_id = envelope.id
            return

        await self.place_new_holiday_gift(gift, occurrence_id, person_ids)

    async def place_new_holiday_gift(self, gift: Gift, occurrence_id: int, person_ids: list[int]) -> None:
        if not person_ids:
            raise ValidationError(message="Choose a recipient for an event gift")
        if gift.status == GiftStatus.IDEA:
            gift.extra_data = synced_metadata(gift)
        for person_id in dict.fromkeys(person_ids):
            envelope = await self.holiday_envelope(occurrence_id, person_id)
            self.session.add(OccurrenceGift(
                envelope_id=envelope.id, gift_id=gift.id,
                phase=PHASE_BY_STATUS[gift.status],
                quantity=gift.quantity,
                unit_price=gift.sale_price if gift.sale_price is not None else gift.price,
            ))

    async def update(self, id: int, obj_in: dict, *, commit: bool = True) -> Gift | None:
        if "status" not in obj_in:
            return await super().update(id, obj_in, commit=commit)
        gift = await self.session.scalar(
            select(Gift).where(Gift.id == id).with_for_update()
            .execution_options(populate_existing=True)
        )
        if gift is None:
            return None
        status = GiftStatus(obj_in["status"])
        placements = (await self.status_placements([id], lock=True)).get(id, [])
        events = {event.id: event for _, event, _ in placements}
        extra_data = obj_in.get("extra_data", gift.extra_data)
        if len(events) > 1:
            raise AppException("CONFLICT", "Set this in each holiday", 409)
        if placements:
            if next(iter(events.values())).closed:
                raise AppException("CONFLICT", "Reopen the holiday to change its gift status", 409)
            if status not in PHASE_BY_STATUS:
                raise AppException("CONFLICT", "Set the gift phase in its holiday", 409)
            for item, _, _ in placements:
                # Saving an already received gift must not reset Wrapped or Given.
                if status == GiftStatus.IDEA or STATUS_BY_PHASE[item.phase] != status:
                    item.phase = PHASE_BY_STATUS[status]
            metadata = synced_metadata(gift, extra_data)
            if (status in {GiftStatus.IDEA, GiftStatus.SELECTED}
                    and metadata[STANDALONE_STATUS] != GiftStatus.RECEIVED):
                metadata[STANDALONE_STATUS] = status.value
            obj_in = {**obj_in, "extra_data": metadata}
        elif STANDALONE_STATUS in extra_data:
            obj_in = {
                **obj_in,
                "extra_data": {key: value for key, value in extra_data.items()
                               if key != STANDALONE_STATUS},
            }
        return await super().update(id, obj_in, commit=commit)

    async def search_by_name(self, query: str, limit: int = 20) -> list[Gift]:
        """
        Search gifts by name using case-insensitive pattern matching.

        Uses PostgreSQL ILIKE for case-insensitive substring search.
        Results are ordered by name for consistency.

        Args:
            query: Search string to match against gift names
            limit: Maximum number of results to return (default: 20)

        Returns:
            List of Gift instances matching the search query

        Example:
            ```python
            # Find all gifts with "lego" in the name (case-insensitive)
            results = await repo.search_by_name("lego")
            # Returns: ["LEGO Star Wars", "Lego City Set", "lego technic"]
            ```

        Note:
            - Search uses `%query%` pattern (matches anywhere in name)
            - Case-insensitive (LEGO = lego = Lego)
            - Returns empty list if no matches found
        """
        name = projected_field(
            self.session, self.model, self.model.name, self.model.creator_wish["name"].as_string()
        )
        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
            .where(name.ilike(f"%{query}%"))
            .order_by(name)
            .limit(limit)
        )

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_tag(self, tag_id: int) -> list[Gift]:
        """
        Get all gifts that have a specific tag.

        Performs a join through the gift_tags association table to find
        all gifts associated with the given tag ID.

        Args:
            tag_id: Primary key of the tag to filter by

        Returns:
            List of Gift instances that have the specified tag

        Example:
            ```python
            # Get all gifts tagged as "Electronics" (tag_id=5)
            electronics_gifts = await repo.get_by_tag(tag_id=5)

            for gift in electronics_gifts:
                print(f"{gift.name} - ${gift.price}")
            ```

        Note:
            - Returns empty list if tag doesn't exist or has no gifts
            - Results ordered by gift name
            - Does NOT eager load tags relationship (use get_with_tags for that)
        """
        stmt = (
            select(self.model)
            .join(gift_tags, self.model.id == gift_tags.c.gift_id)
            .where(gift_tags.c.tag_id == tag_id)
            .order_by(self.model.name)
        )

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_with_tags(self, gift_id: int) -> Gift | None:
        """
        Get a single gift with tags eagerly loaded.

        Uses selectinload to avoid N+1 query problem when accessing tags.
        Efficient for immediately displaying gift details with all tags.

        Args:
            gift_id: Primary key of the gift to retrieve

        Returns:
            Gift instance with tags relationship loaded, or None if not found

        Example:
            ```python
            gift = await repo.get_with_tags(gift_id=123)
            if gift:
                print(f"{gift.name} - Tags: {[tag.name for tag in gift.tags]}")
            ```

        Note:
            - Uses selectinload for optimal query performance
            - Accessing gift.tags does NOT trigger additional queries
            - Returns None if gift doesn't exist
        """
        stmt = (
            select(self.model)
            .options(selectinload(self.model.tags))
            .where(self.model.id == gift_id)
        )

        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_with_relations(self, gift_id: int, *, write_receipt: bool = False) -> Gift | None:
        """
        Get a gift with all relationships eager loaded.

        Eager loads: people, stores, gift_people_links, list_items, tags, and purchaser.
        Prevents MissingGreenlet errors in async context by loading all relationships upfront.
        """
        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
            .where(self.model.id == gift_id)
        )
        result = await self.session.execute(
            stmt.execution_options(
                gift_write_receipt=write_receipt, populate_existing=write_receipt
            )
        )
        return result.scalar_one_or_none()

    async def get_with_list_items(self, gift_id: int) -> Gift | None:
        """
        Get a single gift with list_items eagerly loaded.

        Uses selectinload to avoid N+1 query problem when checking which
        lists contain this gift. Useful for displaying gift usage across lists.

        Args:
            gift_id: Primary key of the gift to retrieve

        Returns:
            Gift instance with list_items relationship loaded, or None if not found

        Example:
            ```python
            gift = await repo.get_with_list_items(gift_id=123)
            if gift:
                print(f"{gift.name} appears in {len(gift.list_items)} lists")
                for item in gift.list_items:
                    print(f"  - List {item.list_id}: {item.status}")
            ```

        Note:
            - Uses selectinload for optimal query performance
            - Accessing gift.list_items does NOT trigger additional queries
            - Returns None if gift doesn't exist
            - list_items will be empty list if gift not added to any lists
        """
        stmt = (
            select(self.model)
            .options(selectinload(self.model.list_items))
            .where(self.model.id == gift_id)
        )

        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_multi(
        self,
        cursor: int | None = None,
        limit: int = 50,
        order_by: str = "id",
        descending: bool = False,
    ) -> tuple[list[Gift], bool, int | None]:
        """
        Override base get_multi to eager-load all relationships for response shaping.
        """
        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
        )

        if cursor is not None:
            order_column = getattr(self.model, order_by)
            if descending:
                stmt = stmt.where(order_column < cursor)
            else:
                stmt = stmt.where(order_column > cursor)

        order_column = getattr(self.model, order_by)
        stmt = stmt.order_by(desc(order_column) if descending else asc(order_column))
        stmt = stmt.limit(limit + 1)

        result = await self.session.execute(stmt)
        items = list(result.scalars().all())

        has_more = len(items) > limit
        if has_more:
            items = items[:limit]

        next_cursor = getattr(items[-1], order_by) if items and has_more else None

        return items, has_more, next_cursor

    def _matches_linked_people(self, person_ids: list[int], *, recipients_only: bool = False):
        links = GiftPerson.__table__
        matches = select(1).where(
            links.c.gift_id == self.model.id, links.c.person_id.in_(person_ids),
        ).correlate(self.model)
        if recipients_only:
            matches = matches.where(links.c.role == GiftPersonRole.RECIPIENT)
        return projected_field(
            self.session, self.model, exists(matches),
            self.model.creator_wish["person_id"].as_integer().in_(person_ids),
        )

    async def get_filtered(
        self,
        cursor: int | None = None,
        limit: int = 50,
        search: str | None = None,
        person_ids: list[int] | None = None,
        statuses: list[str] | None = None,
        list_ids: list[int] | None = None,
        occasion_ids: list[int] | None = None,
        sort_by: str = "recent",
    ) -> tuple[list[Gift], bool, int | None]:
        """
        Get filtered list of gifts with cursor-based pagination.

        Filters gifts by recipient (person), status, list, and occasion. The person_ids
        filter uses a UNION approach to include gifts from both:
        1. List ownership (Gift → ListItem → List where List.person_id matches)
        2. Direct linking (Gift → GiftPerson where role=RECIPIENT)

        Other filters use the Gift → ListItem → List relationship chain. Uses a subquery
        approach to avoid duplicate gifts when filtering by list relationships while
        preventing PostgreSQL JSON column DISTINCT errors.

        Args:
            cursor: ID of last item from previous page (None for first page)
            limit: Maximum number of items to return (default: 50)
            search: Case-insensitive substring search on gift name
            person_ids: Filter by recipient person IDs via list ownership OR GiftPerson table (OR logic)
            statuses: Filter by list item statuses (OR logic within group)
            list_ids: Filter by list IDs (OR logic within group)
            occasion_ids: Filter by occasion IDs (OR logic within group)
            sort_by: Sort order ('recent', 'price_asc', 'price_desc')

        Returns:
            Tuple of (items, has_more, next_cursor):
            - items: List of Gift instances (up to `limit` items)
            - has_more: True if more items exist after this page
            - next_cursor: ID to use for next page (None if no more items)

        Example:
            ```python
            # Find gifts for person 5, with status 'purchased' or 'selected'
            # Includes gifts via list ownership AND direct GiftPerson links
            gifts, has_more, cursor = await repo.get_filtered(
                person_ids=[5],
                statuses=['purchased', 'selected'],
                limit=20
            )

            # Search gifts containing "lego" sorted by price
            gifts, has_more, cursor = await repo.get_filtered(
                search="lego",
                sort_by="price_asc"
            )
            ```

        Note:
            - Empty list = no filter, None = no filter (both treated the same)
            - AND logic across filter groups (person AND status AND list)
            - OR logic within filter groups (person_id=1 OR person_id=2)
            - person_ids filter includes BOTH list-based AND GiftPerson-based links (UNION)
            - Uses database indexes: ix_list_items_status, ix_lists_person_id,
              ix_lists_occasion_id for optimal query performance
            - Subquery approach prevents duplicate gifts and avoids JSON DISTINCT errors
        """
        # Step 1: Build subquery for distinct gift IDs with all filters
        # Label the column explicitly so we can reference it after subquery()

        # Track if we need to join ListItem and List tables (for non-person filters)
        need_list_item_join = bool(list_ids or occasion_ids)

        # Special handling for person_ids: UNION of list-based and GiftPerson-based gifts
        if person_ids:
            # Subquery 1: Gifts via list ownership (existing behavior)
            list_based_gifts = (
                select(distinct(self.model.id).label("gift_id"))
                .select_from(self.model)
                .join(ListItem, self.model.id == ListItem.gift_id)
                .join(List, ListItem.list_id == List.id)
                .where(List.person_id.in_(person_ids))
            )

            # Subquery 2: Gifts via direct GiftPerson linking
            direct_gifts = select(self.model.id.label("gift_id")).where(
                self._matches_linked_people(person_ids, recipients_only=True)
            )

            # UNION both sources
            person_gift_ids = union(list_based_gifts, direct_gifts).subquery()

            # Start with gifts matching person filter
            id_subquery = (
                select(distinct(self.model.id).label("gift_id"))
                .select_from(self.model)
                .where(self.model.id.in_(select(person_gift_ids.c.gift_id)))
            )

            # Now join ListItem/List if we need other list-based filters
            if need_list_item_join:
                id_subquery = id_subquery.outerjoin(ListItem, self.model.id == ListItem.gift_id)
                id_subquery = id_subquery.outerjoin(List, ListItem.list_id == List.id)
        else:
            # No person filter - start fresh
            id_subquery = select(distinct(self.model.id).label("gift_id")).select_from(self.model)

            # Join through ListItem to List if filtering by list-related fields
            if need_list_item_join:
                id_subquery = id_subquery.outerjoin(ListItem, self.model.id == ListItem.gift_id)
                id_subquery = id_subquery.outerjoin(List, ListItem.list_id == List.id)

        # Apply remaining filters (AND logic across groups)
        filters = []

        # Search by name (case-insensitive)
        if search:
            name = projected_field(
                self.session, self.model, self.model.name, self.model.creator_wish["name"].as_string()
            )
            filters.append(func.lower(name).contains(func.lower(search)))

        if statuses:
            status = catalog_status(
                self.model, self.session.info.get("gift_viewer_id"),
                self.session.info.get("gift_viewer_person_id"),
            )
            filters.append(projected_field(
                self.session, self.model, status, self.model.creator_wish["status"].as_string()
            ).in_(statuses))

        # Filter by list ID - OR logic within group
        # Include orphaned gifts (no ListItem records) along with matching list_ids
        if list_ids:
            filters.append(or_(
                ListItem.list_id.in_(list_ids),
                ListItem.gift_id.is_(None)  # Include gifts without ListItems
            ))

        # Filter by occasion - OR logic within group
        # Include orphaned gifts (no ListItem records) along with matching occasion_ids
        if occasion_ids:
            filters.append(or_(
                List.occasion_id.in_(occasion_ids),
                ListItem.gift_id.is_(None)  # Include gifts without ListItems
            ))

        # Apply all filters to subquery
        if filters:
            id_subquery = id_subquery.where(*filters)

        # Convert to subquery
        id_subquery = id_subquery.subquery()

        # Step 2: Select full Gift models where ID is in the subquery
        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
            .where(self.model.id.in_(select(id_subquery.c.gift_id)))
        )

        # Apply cursor pagination
        if cursor is not None:
            if sort_by == "price_asc":
                # For ascending price, get items where price > cursor_price OR (price = cursor_price AND id > cursor_id)
                # For simplicity with cursor pagination, we use ID-based cursor
                stmt = stmt.where(self.model.id > cursor)
            elif sort_by == "price_desc":
                stmt = stmt.where(self.model.id > cursor)
            else:  # recent (default)
                stmt = stmt.where(self.model.id > cursor)

        price = projected_field(
            self.session, self.model, self.model.price, self.model.creator_wish["price"].as_float()
        )
        if sort_by == "price_asc":
            stmt = stmt.order_by(price.asc().nulls_last(), self.model.id.asc())
        elif sort_by == "price_desc":
            stmt = stmt.order_by(price.desc().nulls_last(), self.model.id.asc())
        else:
            stmt = stmt.order_by(self.model.id.desc())

        # Fetch limit + 1 to determine if there are more results
        stmt = stmt.limit(limit + 1)

        # Execute query
        result = await self.session.execute(stmt)
        gifts = list(result.scalars().all())

        # Check if there are more results
        has_more = len(gifts) > limit
        if has_more:
            gifts = gifts[:limit]  # Trim to requested limit

        # Determine next cursor
        next_cursor = gifts[-1].id if (gifts and has_more) else None

        return gifts, has_more, next_cursor

    async def get_linked_people(self, gift_id: int) -> list[int]:
        """
        Get person IDs linked to a gift.

        Args:
            gift_id: Gift ID to get linked people for

        Returns:
            List of person IDs linked to the gift

        Example:
            ```python
            person_ids = await repo.get_linked_people(gift_id=123)
            print(f"Gift is linked to {len(person_ids)} people")
            ```
        """
        stmt = select(GiftPerson.person_id).where(GiftPerson.gift_id == gift_id)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def attach_people(self, gift_id: int, person_ids: list[int]) -> None:
        """
        Attach multiple people to a gift. Skips duplicates.

        Args:
            gift_id: Gift ID to attach people to
            person_ids: List of person IDs to attach

        Example:
            ```python
            await repo.attach_people(gift_id=123, person_ids=[1, 2, 3])
            ```

        Note:
            - Automatically skips existing links (no duplicates)
            - Commits changes to database
        """
        # Get existing person IDs
        existing = set(await self.get_linked_people(gift_id))

        # Add only new links
        for person_id in person_ids:
            if person_id not in existing:
                link = GiftPerson(gift_id=gift_id, person_id=person_id)
                self.session.add(link)

        await self.session.commit()

    async def detach_person(self, gift_id: int, person_id: int) -> bool:
        """
        Detach a person from a gift.

        Args:
            gift_id: Gift ID to detach person from
            person_id: Person ID to detach

        Returns:
            True if link was removed, False if link didn't exist

        Example:
            ```python
            deleted = await repo.detach_person(gift_id=123, person_id=5)
            if deleted:
                print("Person unlinked from gift")
            else:
                print("Link not found")
            ```
        """
        # Match the gift-first order used by action compensation.
        if await self.lock_for_update(gift_id) is None:
            return False
        removed = await self._delete_people(gift_id, GiftPerson.person_id == person_id)
        await self.session.commit()
        return removed

    async def set_people(self, gift_id: int, person_ids: list[int], *, commit: bool = True) -> None:
        """
        Replace recipient links, preserving other roles.

        Args:
            gift_id: Gift ID to update people for
            person_ids: New list of person IDs to link

        Example:
            ```python
            # Replace all existing links with new ones
            await repo.set_people(gift_id=123, person_ids=[1, 2, 3])
            ```

        Note:
            - Removes existing recipient links first
            - Then adds new links
            - Commits changes to database
        """
        await self._delete_people(
            gift_id, GiftPerson.role == GiftPersonRole.RECIPIENT, retained=person_ids,
        )

        # Add new links
        for person_id in dict.fromkeys(person_ids):
            link = GiftPerson(gift_id=gift_id, person_id=person_id)
            self.session.add(link)

        if commit:
            await self.session.commit()

    async def _delete_people(
        self, gift_id: int, *conditions: ColumnElement[bool], retained: Collection[int] = (),
    ) -> bool:
        """Remove links under the caller's gift lock (or in the gift's creation transaction)."""
        match = (GiftPerson.gift_id == gift_id, *conditions)
        owner_id = settings.HOUSEHOLD_OWNER_USER_ID
        if owner_id is None or self.session.info.get("gift_viewer_id") != owner_id:
            # An unrevealed legacy recipient stays protected after their direct link is removed.
            # A private hold participates in the shared visibility and owner review predicates.
            links = GiftPerson.__table__
            gifts = Gift.__table__
            reveals = GiftReveal.__table__
            pairs = select(links.c.gift_id, links.c.person_id).join(gifts).where(
                *match,
                gifts.c.legacy_reveal_candidate.is_(True),
                links.c.role == GiftPersonRole.RECIPIENT,
                links.c.person_id.not_in(retained),
                ~exists().where(
                    reveals.c.gift_id == links.c.gift_id, reveals.c.person_id == links.c.person_id,
                ),
            )
            insert = sqlite_insert if self.session.get_bind().dialect.name == "sqlite" else pg_insert
            await self.session.execute(
                insert(GiftRecipientHold.__table__).from_select(["gift_id", "person_id"], pairs)
                .on_conflict_do_nothing()
            )
        result = await self.session.execute(delete(GiftPerson).where(*match))
        return result.rowcount > 0

    async def set_stores(self, gift_id: int, store_ids: list[int]) -> None:
        await replace_gift_stores(self.session, gift_id, store_ids)

    async def get_by_linked_person(self, person_id: int) -> list[Gift]:
        """
        Get all gifts directly linked to a specific person via gift_people table.

        This is different from get_filtered(person_ids=[...]) which filters by
        list ownership. This method returns gifts that are directly associated
        with a person in the gift_people junction table.

        Args:
            person_id: Person ID to get linked gifts for

        Returns:
            List of Gift instances directly linked to the person

        Example:
            ```python
            # Get all gifts linked to person ID 5
            gifts = await repo.get_by_linked_person(person_id=5)
            for gift in gifts:
                print(f"{gift.name} - ${gift.price}")
            ```

        Note:
            - Returns gifts directly linked via gift_people table
            - Does NOT filter by list ownership
            - Returns empty list if person has no linked gifts
            - Results ordered by gift ID (most recent first)
        """
        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
            .where(self._matches_linked_people([person_id]))
            .order_by(self.model.id.desc())
        )

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_linked_persons(self, person_ids: list[int]) -> list[Gift]:
        """
        Get all gifts directly linked to any of the specified persons via gift_people table.

        This is different from get_filtered(person_ids=[...]) which filters by
        list ownership. This method returns gifts that are directly associated
        with any of the specified persons in the gift_people junction table.

        Args:
            person_ids: List of person IDs to get linked gifts for

        Returns:
            List of Gift instances directly linked to any of the persons

        Example:
            ```python
            # Get all gifts linked to persons 1, 2, or 3
            gifts = await repo.get_by_linked_persons(person_ids=[1, 2, 3])
            for gift in gifts:
                print(f"{gift.name} - ${gift.price}")
            ```

        Note:
            - Returns gifts linked to ANY of the specified persons (OR logic)
            - Uses DISTINCT to avoid duplicate gifts
            - Returns empty list if no person_ids provided or no gifts found
            - Results ordered by gift ID (most recent first)
        """
        if not person_ids:
            return []

        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
            .where(self._matches_linked_people(person_ids))
            .order_by(self.model.id.desc())
        )

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_multi_with_linked_person_filter(
        self,
        cursor: int | None = None,
        limit: int = 50,
        linked_person_ids: list[int] | None = None,
    ) -> tuple[list[Gift], bool, int | None]:
        """
        Get gifts with cursor-based pagination and optional filtering by directly linked persons.

        This method provides paginated access to gifts that are directly linked to
        specific persons via the gift_people table. This is useful for viewing gifts
        associated with specific recipients.

        Args:
            cursor: ID of last item from previous page (None for first page)
            limit: Maximum number of items to return (default: 50)
            linked_person_ids: Filter by directly linked person IDs (OR logic)

        Returns:
            Tuple of (items, has_more, next_cursor):
            - items: List of Gift instances (up to `limit` items)
            - has_more: True if more items exist after this page
            - next_cursor: ID to use for next page (None if no more items)

        Example:
            ```python
            # First page - gifts linked to person 5
            gifts, has_more, cursor = await repo.get_multi_with_linked_person_filter(
                linked_person_ids=[5],
                limit=20
            )

            # Next page
            if has_more:
                gifts, has_more, cursor = await repo.get_multi_with_linked_person_filter(
                    cursor=cursor,
                    linked_person_ids=[5],
                    limit=20
                )
            ```

        Note:
            - If no linked_person_ids provided, returns all gifts
            - Uses DISTINCT to avoid duplicate gifts when joining
            - Cursor-based pagination for performance
            - Results ordered by gift ID (most recent first)
        """
        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
        )

        # Apply linked person filter if provided
        if linked_person_ids:
            stmt = (
                stmt
                .join(GiftPerson, self.model.id == GiftPerson.gift_id)
                .where(GiftPerson.person_id.in_(linked_person_ids))
                .distinct()
            )

        # Apply cursor pagination
        if cursor is not None:
            stmt = stmt.where(self.model.id < cursor)

        # Order by ID descending (most recent first) and limit
        stmt = stmt.order_by(self.model.id.desc()).limit(limit + 1)

        # Execute query
        result = await self.session.execute(stmt)
        gifts = list(result.scalars().all())

        # Check if there are more results
        has_more = len(gifts) > limit
        if has_more:
            gifts = gifts[:limit]  # Trim to requested limit

        # Determine next cursor
        next_cursor = gifts[-1].id if (gifts and has_more) else None

        return gifts, has_more, next_cursor

    async def get_by_purchaser_id(
        self,
        purchaser_id: int,
        cursor: int | None = None,
        limit: int = 50,
    ) -> tuple[list[Gift], bool, int | None]:
        """
        Get all gifts where this person is the purchaser.

        Args:
            purchaser_id: Person ID to filter by (Gift.purchaser_id)
            cursor: Optional cursor for pagination
            limit: Max items to return (default: 50)

        Returns:
            Tuple of (gifts, has_more, next_cursor):
            - gifts: List of Gift instances (up to `limit` items)
            - has_more: True if more items exist after this page
            - next_cursor: ID to use for next page (None if no more items)

        Example:
            ```python
            # Get gifts purchased by person 5
            gifts, has_more, cursor = await repo.get_by_purchaser_id(
                purchaser_id=5,
                limit=20
            )

            # Next page
            if has_more:
                gifts, has_more, cursor = await repo.get_by_purchaser_id(
                    purchaser_id=5,
                    cursor=cursor,
                    limit=20
                )
            ```

        Note:
            - Filters by Gift.purchaser_id column
            - Results ordered by gift ID descending (most recent first)
            - Uses cursor-based pagination for performance
            - Eager loads people and stores relationships
        """
        stmt = (
            select(self.model)
            .options(
                selectinload(self.model.people),
                selectinload(self.model.stores),
                selectinload(self.model.gift_people_links),
                selectinload(self.model.list_items).selectinload(ListItem.list),
                selectinload(self.model.tags),
                selectinload(self.model.purchaser),
            )
            .where(self.model.purchaser_id == purchaser_id)
        )

        # Apply cursor pagination
        if cursor is not None:
            stmt = stmt.where(self.model.id < cursor)

        # Order by ID descending (most recent first) and limit
        stmt = stmt.order_by(self.model.id.desc()).limit(limit + 1)

        # Execute query
        result = await self.session.execute(stmt)
        gifts = list(result.scalars().all())

        # Check if there are more results
        has_more = len(gifts) > limit
        if has_more:
            gifts = gifts[:limit]  # Trim to requested limit

        # Determine next cursor
        next_cursor = gifts[-1].id if (gifts and has_more) else None

        return gifts, has_more, next_cursor

    async def update_purchaser(
        self,
        gift_id: int,
        purchaser_id: int | None,
    ) -> Gift | None:
        """
        Update the purchaser of a gift.

        Args:
            gift_id: Gift to update
            purchaser_id: New purchaser ID (or None to clear)

        Returns:
            Updated Gift with relationships loaded, or None if not found

        Example:
            ```python
            # Set purchaser
            gift = await repo.update_purchaser(gift_id=123, purchaser_id=5)
            if gift:
                print(f"Purchaser updated for {gift.name}")

            # Clear purchaser
            gift = await repo.update_purchaser(gift_id=123, purchaser_id=None)
            ```

        Note:
            - Returns None if gift not found
            - Commits changes to database
            - Eager loads people and stores relationships
            - Can set to None to clear the purchaser
        """
        # Get gift
        gift = await self.get(gift_id)
        if gift is None:
            return None

        # Update purchaser_id field
        gift.purchaser_id = purchaser_id

        # Commit changes
        await self.session.commit()

        # Re-fetch with explicit eager loading to avoid lazy load in async context
        stmt = select(Gift).where(Gift.id == gift_id).execution_options(
            gift_write_receipt=True
        ).options(
            selectinload(Gift.people),
            selectinload(Gift.stores)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

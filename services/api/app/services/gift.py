"""Gift service for gift catalog management."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.repositories.creator_wish import (
    WISH_STATUSES,
    promote_stale_wish,
    remember_wish,
    revise_wish,
    save_wish_fields,
    validate_wish_changes,
    viewer_person_id,
)
from app.repositories.gift import GiftRepository
from app.repositories.gift_visibility import masked_wish_ids, with_creator_wishes
from app.repositories.media import owns_upload, upload_key
from app.repositories.placement_status import PHASE_ORDER, STANDALONE_STATUS, status_for_placement
from app.schemas.gift import (
    AdditionalUrl,
    GiftCreate,
    GiftListItemInfo,
    GiftPersonLink,
    GiftResponse,
    GiftStatus,
    GiftStatusHoliday,
    GiftUpdate,
    MarkPurchasedRequest,
    StoreMinimal,
)
from app.services.catalog import catalog_entry
from app.services.shop_page import ShopRefusedError
from app.services.shop_preview import read_product

if TYPE_CHECKING:
    from app.models.gift import Gift


class GiftService:
    """
    Gift service handling CRUD operations, search, and URL metadata parsing.

    Converts ORM models to DTOs. Includes best-effort URL parsing for creating
    gifts from product URLs.

    Example:
        ```python
        async with async_session() as session:
            service = GiftService(session)

            # Create gift manually
            gift = await service.create(GiftCreate(
                name="LEGO Star Wars",
                url="https://amazon.com/...",
                price=Decimal("79.99")
            ))

            # Create gift from URL (auto-extract metadata)
            gift = await service.create_from_url("https://amazon.com/product/...")

            # Search gifts
            results = await service.search("lego")
        ```
    """

    def __init__(self, session: AsyncSession) -> None:
        """
        Initialize gift service with database session.

        Args:
            session: SQLAlchemy async session for database operations
        """
        self.session = session
        self.repo = GiftRepository(session)

    async def create(self, data: GiftCreate) -> GiftResponse:
        """
        Create a new gift from provided data.

        Args:
            data: Gift creation data (name, url, price, etc.)

        Returns:
            GiftResponse DTO with created gift details

        Example:
            ```python
            gift = await service.create(GiftCreate(
                name="Coffee Maker",
                url="https://example.com/product",
                price=Decimal("49.99"),
                image_url="https://example.com/image.jpg",
                source="Amazon wishlist"
            ))
            print(f"Created gift: {gift.name}")
            ```

        Note:
            All fields except name are optional in GiftCreate.
        """
        additional_urls = [url.model_dump() for url in data.additional_urls]

        await self.repo.require_catalog(data.brand_id, data.store_ids)
        holiday = None
        if data.occurrence_id is not None:
            if not data.person_ids:
                raise ValidationError(message="Choose a recipient for an event gift")
            holiday = await self.repo.holiday_for_placement(data.occurrence_id)
        gift = await self.repo.create(
            {
                "name": data.name,
                "creator_user_id": self.session.info.get("gift_viewer_id"),
                "brand_id": data.brand_id,
                "url": data.url,
                "price": data.price,
                "image_url": data.image_url,
                "source": data.source,
                "description": data.description,
                "notes": data.notes,
                "priority": data.priority,
                "status": data.status,
                "quantity": data.quantity,
                "sale_price": data.sale_price,
                "purchase_date": data.purchase_date,
                "additional_urls": additional_urls,
            },
            commit=False,
        )

        # Handle relationships
        if data.person_ids:
            await self.repo.set_people(gift.id, data.person_ids, commit=False)
        if data.store_ids:
            await self.repo.set_stores(gift.id, data.store_ids)
        if holiday is not None:
            await self.repo.place_new_holiday_gift(gift, holiday.id, data.person_ids)
        await remember_wish(self.session, gift, data.person_ids, data.store_ids)
        await self.repo.commit()

        gift_with_relations = (
            await self.repo.get_with_relations(gift.id, write_receipt=True) or gift
        )
        return (await self._responses([gift_with_relations]))[0]

    async def create_from_url(self, url: str) -> GiftResponse:
        """
        Create a gift by parsing URL metadata (best-effort).

        Attempts to extract title, price, and image from product page HTML.
        If parsing fails, creates gift with just the URL as the name.

        Args:
            url: Product URL to parse and create gift from

        Returns:
            GiftResponse DTO with extracted or minimal gift data

        Example:
            ```python
            # Parse Amazon product page
            gift = await service.create_from_url(
                "https://www.amazon.com/dp/B08H93ZRK9"
            )
            print(f"Extracted: {gift.name} - ${gift.price}")

            # If parsing fails, falls back to URL as name
            # gift.name = "https://www.amazon.com/dp/B08H93ZRK9"
            ```

        Note:
            - Best-effort parsing (not guaranteed to work for all sites)
            - Timeout: 8 seconds
            - Falls back gracefully on failure
            - Uses the same reader as the link preview
        """
        # Parse URL for metadata
        metadata = await self._parse_url_metadata(url)

        # Create gift with extracted data
        gift_data = GiftCreate(
            name=metadata.get("name", url),
            url=url,
            price=metadata.get("price"),
            image_url=metadata.get("image_url"),
            source="URL import",
        )

        return await self.create(gift_data)

    @with_creator_wishes
    async def get(self, gift_id: int) -> GiftResponse | None:
        """
        Get gift by ID.

        Args:
            gift_id: Gift ID to retrieve

        Returns:
            GiftResponse DTO if found, None otherwise

        Example:
            ```python
            gift = await service.get(gift_id=42)
            if gift:
                print(f"Found gift: {gift.name}")
            else:
                print("Gift not found")
            ```
        """
        gift = await self.repo.get_with_relations(gift_id) or await self.repo.get(gift_id)
        if gift is None:
            return None

        return (await self._responses([gift]))[0]

    @with_creator_wishes
    async def list(
        self,
        cursor: int | None = None,
        limit: int = 50,
        search: str | None = None,
        person_ids: list[int] | None = None,
        statuses: list[str] | None = None,
        list_ids: list[int] | None = None,
        occasion_ids: list[int] | None = None,
        sort_by: str = "recent",
    ) -> tuple[list[GiftResponse], bool, int | None]:
        """
        Get paginated and filtered list of gifts using cursor-based pagination.

        Supports filtering by recipient (person), status, list, occasion, and search.
        Can be used for both general listing and filtered queries.

        The person_ids filter uses a UNION approach to include gifts from both:
        1. List ownership (gifts added to lists owned by the person)
        2. Direct linking (gifts linked via GiftPerson table with role=RECIPIENT)

        Args:
            cursor: ID of last item from previous page (None for first page)
            limit: Maximum number of items to return (default: 50)
            search: Case-insensitive substring search on gift name
            person_ids: Filter by recipient person IDs (list-based OR GiftPerson-based, OR within group)
            statuses: Filter by list item statuses (OR within group)
            list_ids: Filter by list IDs (OR within group)
            occasion_ids: Filter by occasion IDs (OR within group)
            sort_by: Sort order ('recent', 'price_asc', 'price_desc')

        Returns:
            Tuple of (items, has_more, next_cursor):
            - items: List of GiftResponse DTOs (up to `limit` items)
            - has_more: True if more items exist after this page
            - next_cursor: ID to use for next page (None if no more items)

        Example:
            ```python
            # First page - all gifts
            gifts, has_more, next_cursor = await service.list(limit=20)

            # Filter by person and status
            gifts, has_more, next_cursor = await service.list(
                person_ids=[5],
                statuses=['purchased', 'selected'],
                limit=20
            )

            # Search and sort by price
            gifts, has_more, next_cursor = await service.list(
                search="lego",
                sort_by="price_asc",
                limit=20
            )
            ```

        Note:
            - If no filters are provided, returns all gifts
            - Empty list and None are treated the same (no filter)
            - AND logic across filter groups, OR within groups
            - Cursor-based pagination for performance
        """
        # Determine if we should use filtered query or simple listing
        has_filters = any(
            [search, person_ids, statuses, list_ids, occasion_ids, sort_by != "recent"]
        )

        if has_filters:
            # Use filtered query
            gifts, has_more, next_cursor = await self.repo.get_filtered(
                cursor=cursor,
                limit=limit,
                search=search,
                person_ids=person_ids,
                statuses=statuses,
                list_ids=list_ids,
                occasion_ids=occasion_ids,
                sort_by=sort_by,
            )
        else:
            # Use simple pagination (no filters)
            gifts, has_more, next_cursor = await self.repo.get_multi(
                cursor=cursor, limit=limit, descending=True
            )

        gift_dtos = await self._responses(gifts)

        return gift_dtos, has_more, next_cursor

    @with_creator_wishes
    async def search(self, query: str, limit: int = 20) -> list[GiftResponse]:
        """
        Search gifts by name using case-insensitive pattern matching.

        Args:
            query: Search string to match against gift names
            limit: Maximum number of results to return (default: 20)

        Returns:
            List of GiftResponse DTOs matching the search query

        Example:
            ```python
            # Find all gifts with "lego" in the name
            results = await service.search("lego")
            for gift in results:
                print(f"{gift.name} - ${gift.price}")

            # Case-insensitive: "LEGO" = "lego" = "Lego"
            results = await service.search("LEGO")
            ```

        Note:
            - Search uses substring matching (finds "lego" anywhere in name)
            - Case-insensitive matching
            - Returns empty list if no matches found
            - Results ordered by name
        """
        # Search using repository
        gifts = await self.repo.search_by_name(query, limit=limit)

        return await self._responses(gifts)

    async def update(self, gift_id: int, data: GiftUpdate) -> GiftResponse | None:
        """
        Update an existing gift.

        Args:
            gift_id: Gift ID to update
            data: Update data (all fields optional)

        Returns:
            Updated GiftResponse DTO if gift found, None otherwise

        Example:
            ```python
            gift = await service.update(
                gift_id=42,
                data=GiftUpdate(
                    price=Decimal("59.99"),
                    image_url="https://example.com/new-image.jpg"
                )
            )
            if gift:
                print(f"Updated price: ${gift.price}")
            ```

        Note:
            Only updates provided fields (partial update).
            Returns None if gift not found.
        """
        changes = data.model_dump(exclude_unset=True)
        for field in ("name", "priority", "quantity", "additional_urls", "status"):
            if changes.get(field) is None:
                changes.pop(field, None)
        changes.pop("add_only", None)
        wish = await self.repo.lock_masked_wish(gift_id)
        if wish is not None and not await promote_stale_wish(self.session, wish):
            unbound = await viewer_person_id(self.session) is None
            return await self._update_wish(wish, changes, unbound=unbound)

        # Serialize purchase attribution and creator draft edits with other changes.
        records_purchase = data.status == GiftStatus.PURCHASED or data.purchase_date is not None
        existing_gift = await self.repo.lock_for_update(gift_id)
        if existing_gift is None:
            return None
        if data.add_only and data.occurrence_id is not None:
            await self.repo.require_unplaced(existing_gift)
        is_creator_draft = (
            existing_gift.creator_user_id == self.session.info.get("gift_viewer_id")
            and existing_gift.creator_wish is not None
            and existing_gift.creator_wish["person_id"] is None
        )

        await self.repo.require_catalog(data.brand_id, data.store_ids)
        if data.purchaser_id is not None:
            await self.repo.require_person(data.purchaser_id)
        update_data = {
            field: value for field, value in changes.items()
            if field not in {"person_ids", "store_ids", "occurrence_id", "from_santa"}
        }
        if records_purchase:
            await self.repo.record_purchase(gift_id)

        # Update gift if there are changes
        if update_data:
            updated_gift = await self.repo.update(gift_id, update_data, commit=False)
            if updated_gift is None:
                # Should not happen since we checked existence, but handle gracefully
                return None
            gift = updated_gift
        else:
            gift = existing_gift

        # Refresh linked people and stores when provided
        if data.person_ids is not None:
            await self.repo.set_people(gift_id, data.person_ids, commit=False)
        if data.store_ids is not None:
            await self.repo.set_stores(gift_id, data.store_ids)

        if data.occurrence_id is not None:
            recipients = data.person_ids
            if recipients is None:
                recipients = await self.repo.recipient_ids(gift_id)
            await self.repo.set_gift_holiday(gift, data.occurrence_id, recipients)
        if is_creator_draft:
            if changes.get("status") not in WISH_STATUSES:
                changes.pop("status", None)
            await revise_wish(self.session, gift, changes)
        await self.repo.commit()
        refreshed = await self.repo.get_with_relations(gift_id, write_receipt=True)
        return (await self._responses([refreshed or gift]))[0]

    @with_creator_wishes
    async def _update_wish(self, gift: Gift, changes: dict, *, unbound: bool = False) -> GiftResponse:
        occurrence_id = changes.pop("occurrence_id", None) if unbound else None
        validate_wish_changes(gift, changes)
        image = changes.get("image_url")
        if image and image != gift.creator_wish["image_url"]:
            key = upload_key(image)
            if key and not await owns_upload(self.session, key, self.session.info["gift_viewer_id"]):
                raise ValidationError(message="Choose an image uploaded by your account")
        if occurrence_id is not None:
            await self.repo.holiday_for_placement(occurrence_id)
            await self.repo.require_unplaced(gift)
            await self.repo.place_new_holiday_gift(gift, occurrence_id, gift.creator_wish["person_ids"])
        # Only propagate an explicit creator rename while the shared name still
        # matches the snapshot. Preserve any private changes made by a giver.
        if unbound and "name" in changes and gift.name == gift.creator_wish["name"]:
            gift.name = changes["name"]
        await revise_wish(self.session, gift, changes)
        refreshed = await self.repo.get_with_relations(gift.id)
        response = self._wish_response(refreshed)
        await self.repo.commit()
        return response

    async def delete(self, gift_id: int) -> bool:
        """
        Delete a gift by ID.

        Args:
            gift_id: Gift ID to delete

        Returns:
            True if gift was deleted, False if not found

        Example:
            ```python
            deleted = await service.delete(gift_id=42)
            if deleted:
                print("Gift deleted successfully")
            else:
                print("Gift not found")
            ```
        """
        wish = await self.repo.lock_masked_wish(gift_id)
        if wish is None:
            return await self.repo.delete(gift_id)
        # Keep the recipient anchor and shared gift while removing the creator's projection.
        await save_wish_fields(self.session, wish, {"deleted": True})
        await self.repo.commit()
        return True

    async def _require_visible(self, gift_id: int) -> None:
        scoped = self.session.info.get("gift_viewer_id") is not None
        if scoped and await self.repo.get(gift_id) is None:
            from app.core.exceptions import NotFoundError

            raise NotFoundError(message=f"Gift with ID {gift_id} not found")

    async def get_linked_people(self, gift_id: int) -> list[int]:
        """
        Get person IDs linked to a gift.

        Args:
            gift_id: Gift ID to get linked people for

        Returns:
            List of person IDs linked to the gift

        Example:
            ```python
            person_ids = await service.get_linked_people(gift_id=42)
            print(f"Gift is for {len(person_ids)} people")
            ```
        """
        await self._require_visible(gift_id)
        return await self.repo.get_linked_people(gift_id)

    async def attach_people(self, gift_id: int, person_ids: list[int]) -> None:
        """
        Attach people to a gift (batch operation).

        Args:
            gift_id: Gift ID to attach people to
            person_ids: List of person IDs to attach

        Example:
            ```python
            await service.attach_people(gift_id=42, person_ids=[1, 2, 3])
            ```

        Note:
            Automatically skips duplicate links.
        """
        await self._require_visible(gift_id)
        await self.repo.attach_people(gift_id, person_ids)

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
            deleted = await service.detach_person(gift_id=42, person_id=5)
            if deleted:
                print("Person unlinked")
            ```
        """
        await self._require_visible(gift_id)
        return await self.repo.detach_person(gift_id, person_id)

    @with_creator_wishes
    async def list_by_linked_person(self, person_id: int) -> list[GiftResponse]:
        """
        Get all gifts directly linked to a specific person via gift_people table.

        This is different from filtering by list ownership. This method returns
        gifts that are directly associated with a person as a recipient.

        Args:
            person_id: Person ID to get linked gifts for

        Returns:
            List of GiftResponse DTOs for gifts linked to the person

        Example:
            ```python
            # Get all gifts for person 5
            gifts = await service.list_by_linked_person(person_id=5)
            for gift in gifts:
                print(f"{gift.name} - ${gift.price}")
            ```

        Note:
            - Returns gifts directly linked via gift_people table
            - Does NOT filter by list ownership
            - Returns empty list if person has no linked gifts
        """
        gifts = await self.repo.get_by_linked_person(person_id)
        return await self._responses(gifts)

    @with_creator_wishes
    async def list_by_linked_persons(self, person_ids: list[int]) -> list[GiftResponse]:
        """
        Get all gifts directly linked to any of the specified persons via gift_people table.

        Args:
            person_ids: List of person IDs to get linked gifts for

        Returns:
            List of GiftResponse DTOs for gifts linked to any of the persons

        Example:
            ```python
            # Get all gifts for persons 1, 2, or 3
            gifts = await service.list_by_linked_persons(person_ids=[1, 2, 3])
            ```

        Note:
            - Returns gifts linked to ANY of the specified persons (OR logic)
            - Returns empty list if no person_ids provided or no gifts found
        """
        gifts = await self.repo.get_by_linked_persons(person_ids)
        return await self._responses(gifts)

    async def mark_as_purchased(self, gift_id: int, data: MarkPurchasedRequest) -> GiftResponse | None:
        """
        Mark a gift as purchased/partial purchased, stamping purchase date and quantity purchased metadata.
        """
        gift = await self.repo.lock_for_update(gift_id)
        if gift is None:
            return None

        derived_status = (
            data.status
            if data.status
            else ("purchased" if data.quantity_purchased >= (gift.quantity or 1) else "partial")
        )
        purchase_date = data.purchase_date or date.today()

        extra_data = dict(gift.extra_data or {})
        extra_data["status"] = derived_status
        extra_data["quantity_purchased"] = data.quantity_purchased

        update_payload = {
            "purchase_date": purchase_date,
            "extra_data": extra_data,
            "status": GiftStatus.PURCHASED,
        }
        if data.sale_price is not None:
            update_payload["sale_price"] = data.sale_price

        await self.repo.record_purchase(gift_id)
        updated = await self.repo.update(gift_id, update_payload)
        refreshed = await self.repo.get_with_relations(gift_id)
        return (await self._responses([refreshed or updated or gift]))[0]

    async def list_by_purchaser(
        self,
        purchaser_id: int,
        cursor: int | None = None,
        limit: int = 50,
    ) -> tuple[list[GiftResponse], bool, int | None]:
        """
        Get all gifts purchased by a specific person.

        Returns gifts where the person is assigned as the purchaser via
        the Gift.purchaser_id field. Uses cursor-based pagination for
        efficient querying of large result sets.

        Args:
            purchaser_id: Person ID who is the purchaser
            cursor: Optional cursor for pagination (ID of last item from previous page)
            limit: Maximum number of items to return (default: 50)

        Returns:
            Tuple of (GiftResponse DTOs, has_more, next_cursor):
            - List of GiftResponse DTOs (up to `limit` items)
            - has_more: True if more items exist after this page
            - next_cursor: ID to use for next page (None if no more items)

        Example:
            ```python
            # Get first page of gifts purchased by person 5
            gifts, has_more, cursor = await service.list_by_purchaser(
                purchaser_id=5,
                limit=20
            )

            # Get next page
            if has_more:
                gifts, has_more, cursor = await service.list_by_purchaser(
                    purchaser_id=5,
                    cursor=cursor,
                    limit=20
                )
            ```

        Note:
            - Returns gifts where Gift.purchaser_id matches the provided person ID
            - Results ordered by gift ID descending (most recent first)
            - Returns empty list if person has no purchased gifts
        """
        gifts, has_more, next_cursor = await self.repo.get_by_purchaser_id(
            purchaser_id=purchaser_id,
            cursor=cursor,
            limit=limit,
        )
        return await self._responses(gifts), has_more, next_cursor

    async def assign_purchaser(
        self,
        gift_id: int,
        purchaser_id: int | None,
    ) -> GiftResponse | None:
        """
        Assign or clear the purchaser on a gift.

        Sets or clears the Gift.purchaser_id field to track who is responsible
        for purchasing this gift. This is separate from the actual purchase_date
        which is set when the gift is marked as purchased.

        Args:
            gift_id: Gift to update
            purchaser_id: Person ID to assign as purchaser (or None to clear)

        Returns:
            Updated GiftResponse DTO if gift found, None if gift not found

        Raises:
            ValueError: If purchaser_id is provided but person doesn't exist

        Example:
            ```python
            # Assign person 5 as purchaser
            gift = await service.assign_purchaser(gift_id=123, purchaser_id=5)
            if gift:
                print(f"Purchaser assigned to {gift.name}")

            # Clear purchaser assignment
            gift = await service.assign_purchaser(gift_id=123, purchaser_id=None)
            ```

        Note:
            - Validates that the person exists before assignment (if not None)
            - Returns None if gift not found
            - Clears purchaser if purchaser_id is None
        """
        # Import PersonRepository here to avoid circular imports
        from app.repositories.person import PersonRepository

        # Validate person exists if purchaser_id is provided
        if purchaser_id is not None:
            person_repo = PersonRepository(self.session)
            person = await person_repo.get(purchaser_id)
            if person is None:
                raise ValueError(f"Person with ID {purchaser_id} not found")

        # Update purchaser via repository
        updated_gift = await self.repo.update_purchaser(
            gift_id=gift_id,
            purchaser_id=purchaser_id,
        )

        # Return None if gift not found
        if updated_gift is None:
            return None

        # Convert to DTO and return
        return (await self._responses([updated_gift]))[0]

    async def bulk_action(
        self,
        gift_ids: list[int],
        action: str,
        person_id: int | None = None,
    ) -> dict:
        """
        Perform bulk action on multiple gifts.

        Processes multiple gifts with a single action, continuing even if some
        gifts fail. This is useful for batch operations in the UI where partial
        success is acceptable.

        Args:
            gift_ids: List of gift IDs to process
            action: One of 'assign_recipient', 'assign_purchaser', 'mark_purchased', 'delete'
            person_id: Required for assign actions, ignored otherwise

        Returns:
            Dict with success_count, failed_ids, errors:
            - success_count: Number of successfully processed gifts
            - failed_ids: List of gift IDs that failed
            - errors: List of error messages for failed gifts

        Example:
            ```python
            # Assign recipient to multiple gifts
            result = await service.bulk_action(
                gift_ids=[1, 2, 3],
                action="assign_recipient",
                person_id=5
            )
            print(f"Success: {result['success_count']}, Failed: {len(result['failed_ids'])}")

            # Mark multiple gifts as purchased
            result = await service.bulk_action(
                gift_ids=[1, 2, 3],
                action="mark_purchased"
            )
            ```

        Note:
            - Continues processing even if some gifts fail
            - Returns partial success results
            - Validates person_id for assign actions
            - Each gift is processed independently
        """
        success_count = 0
        failed_ids = []
        errors = []

        for gift_id in gift_ids:
            try:
                if action == "assign_recipient":
                    if person_id is None:
                        raise ValueError("person_id required for assign_recipient")
                    await self.attach_people(gift_id, [person_id])
                elif action == "assign_purchaser":
                    if person_id is None:
                        raise ValueError("person_id required for assign_purchaser")
                    await self.assign_purchaser(gift_id, person_id)
                elif action == "mark_purchased":
                    gift = await self.repo.lock_for_update(gift_id)
                    if gift:
                        await self.repo.record_purchase(gift_id)
                        await self.repo.update(gift_id, {"purchase_date": date.today()})
                    else:
                        raise ValueError(f"Gift {gift_id} not found")
                elif action == "delete":
                    deleted = await self.repo.delete(gift_id)
                    if not deleted:
                        raise ValueError(f"Gift {gift_id} not found")
                success_count += 1
            except Exception as e:
                failed_ids.append(gift_id)
                errors.append(f"Gift {gift_id}: {str(e)}")

        return {
            "success_count": success_count,
            "failed_ids": failed_ids,
            "errors": errors,
        }

    async def _responses(self, gifts: list["Gift"]) -> list[GiftResponse]:
        masked = await masked_wish_ids(self.session, [gift.id for gift in gifts])
        by_gift = await self.repo.status_placements([gift.id for gift in gifts if gift.id not in masked])
        return [
            self._wish_response(gift) if gift.id in masked
            else self._to_response(gift, by_gift.get(gift.id, []))
            for gift in gifts
        ]

    def _wish_response(self, gift: "Gift") -> GiftResponse:
        wish = gift.creator_wish
        return GiftResponse(
            **wish,
            id=gift.id,
            gift_people=[
                GiftPersonLink(person_id=person_id, role="recipient")
                for person_id in wish["person_ids"]
            ],
            list_items=[
                GiftListItemInfo(
                    id=item.id, list_id=item.list_id, list_name=item.list.name,
                    status=item.creator_wish["status"],
                )
                for item in gift.list_items
                if item.creator_wish and item.creator_wish["user_id"] == gift.creator_user_id
                and item.list is not None
            ],
            created_at=gift.created_at,
        )

    def _to_response(self, gift: "Gift", placements=()) -> GiftResponse:
        """
        Convert ORM Gift model to GiftResponse DTO.

        Args:
            gift: Gift ORM model instance

        Returns:
            GiftResponse DTO

        Note:
            This is a helper method to centralize ORM → DTO conversion.
        """
        raw_urls = gift.additional_urls or []
        normalized_urls: list[AdditionalUrl] = []
        for entry in raw_urls:
            try:
                if isinstance(entry, dict):
                    normalized_urls.append(AdditionalUrl(**entry))
                else:
                    normalized_urls.append(
                        AdditionalUrl(label="Link", url=str(entry))
                    )
            except Exception:
                # Skip invalid entries but keep response generation resilient
                continue

        stores = getattr(gift, "stores", []) or []
        people = getattr(gift, "people", []) or []
        gift_people_links = getattr(gift, "gift_people_links", []) or []
        list_items_raw = getattr(gift, "list_items", []) or []

        extra_data = dict(gift.extra_data or {})
        status = extra_data.pop(STANDALONE_STATUS, gift.status)
        holidays = {
            event.id: GiftStatusHoliday(id=event.id, name=name, date=event.date, closed=event.closed)
            for _, event, name in placements
        }
        if placements:
            phase = max((item.phase for item, _, _ in placements), key=PHASE_ORDER.index)
            status = status_for_placement(gift, phase)

        return GiftResponse(
            id=gift.id,
            name=gift.name,
            purchaser_id=gift.purchaser_id,
            url=gift.url,
            price=gift.price,
            image_url=gift.image_url,
            source=gift.source,
            description=getattr(gift, "description", None),
            notes=getattr(gift, "notes", None),
            priority=getattr(gift, "priority", None),
            status=GiftStatus(status),
            status_holidays=list(holidays.values()),
            holiday_placement_ids=[item.id for item, _, _ in placements],
            holiday_can_move=self.repo.holiday_can_move(placements),
            quantity=getattr(gift, "quantity", 1),
            sale_price=getattr(gift, "sale_price", None),
            purchase_date=getattr(gift, "purchase_date", None),
            additional_urls=normalized_urls,
            extra_data=extra_data,
            brand_id=gift.brand_id,
            brand=catalog_entry(gift.brand) if gift.brand is not None else None,
            stores=[
                StoreMinimal(id=store.id, name=store.name, url=store.url)
                for store in stores
            ],
            person_ids=[person.id for person in people],
            gift_people=[
                GiftPersonLink(person_id=link.person_id, role=link.role.value)
                for link in gift_people_links
            ],
            list_items=[
                GiftListItemInfo(
                    id=li.id,
                    list_id=li.list_id,
                    list_name=li.list.name if li.list else f"List {li.list_id}",
                    status=li.status.value if hasattr(li.status, 'value') else str(li.status)
                )
                for li in list_items_raw
            ],
            created_at=gift.created_at,
            updated_at=gift.updated_at,
        )

    async def _parse_url_metadata(self, url: str) -> dict:
        """Adapt the shop reader for legacy URL imports."""
        try:
            product = await read_product(url)
        except ShopRefusedError:
            return {"name": url}

        priced_in_dollars = not product.price_unsure and product.currency == "USD"
        return {
            "name": product.title or url,
            "image_url": product.image_url,
            "price": product.price if priced_in_dollars else None,
        }

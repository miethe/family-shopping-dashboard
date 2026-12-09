"""Dashboard service for aggregated dashboard data."""

import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.gift import Gift
from app.models.list_item import ListItem, ListItemStatus
from app.models.occasion import Occasion
from app.models.person import Person
from app.models.list import List
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope

BOUGHT_PHASES = ("bought", "in_hand", "wrapped", "given")
from app.schemas.dashboard import (
    DashboardOccasionSummary,
    DashboardResponse,
    PersonSummary,
)


class DashboardService:
    """
    Dashboard service providing aggregated data for the dashboard view.

    Aggregates data from multiple entities to provide a single response
    with all dashboard data points. Optimized for efficient queries.

    Example:
        ```python
        async with async_session() as session:
            service = DashboardService(session)
            dashboard = await service.get_dashboard(user_id=42)
        ```

    Attributes:
        session: SQLAlchemy async session for database operations.
    """

    def __init__(self, session: AsyncSession) -> None:
        """
        Initialize dashboard service with async database session.

        Args:
            session: SQLAlchemy async session for database operations.
        """
        self.session = session

    async def get_dashboard(self, user_id: int) -> DashboardResponse:
        """
        Get aggregated dashboard data for a user.

        Fetches all dashboard data points in efficient queries:
        - Primary (next) occasion with item counts
        - People needing gifts (with pending item counts)
        - Total ideas count
        - Total purchased count
        - User's assignment count

        Args:
            user_id: ID of the current user.

        Returns:
            DashboardResponse with all aggregated data.

        Example:
            ```python
            dashboard = await service.get_dashboard(user_id=42)
            if dashboard.primary_occasion:
                print(f"Next: {dashboard.primary_occasion.name}")
                print(f"Days until: {dashboard.primary_occasion.days_until}")
            ```
        """
        # Run all queries concurrently for better performance
        primary_occasion = await self._get_primary_occasion()
        people_needing_gifts = await self._get_people_needing_gifts()
        total_ideas = await self._count_by_status(ListItemStatus.idea)
        total_purchased = await self._count_by_status(ListItemStatus.purchased)
        my_assignments = await self._count_user_assignments(user_id)

        return DashboardResponse(
            primary_occasion=primary_occasion,
            people_needing_gifts=people_needing_gifts,
            total_ideas=total_ideas,
            total_purchased=total_purchased,
            my_assignments=my_assignments,
        )

    async def _get_primary_occasion(self) -> DashboardOccasionSummary | None:
        """
        Get the next upcoming occasion within 90 days with item statistics.

        Finds the occasion with the earliest next_occurrence within 90 days
        and calculates total and purchased item counts across all lists for
        that occasion.

        Returns:
            DashboardOccasionSummary for the next occasion within 90 days,
            or None if no upcoming occasions exist in that timeframe.

        Note:
            Uses 90-day window to avoid showing occasions too far in the future.
            Filters by next_occurrence field for recurring occasions.
        """
        from app.services.occasion import OccasionService
        from app.repositories.occasion import OccasionRepository

        today = datetime.date.today()

        # Get upcoming occasions within 90 days using OccasionService
        occasion_service = OccasionService(self.session)
        upcoming_occasions = await occasion_service.get_upcoming(within_days=90, limit=1)

        if not upcoming_occasions:
            return None

        # Get the first (soonest) occasion
        occasion_dto = upcoming_occasions[0]

        # Count each gift once across occasion lists and the next event plan.
        # Joining Gift applies the viewer's recipient protection to both sources.
        purchased_list = ListItem.status.in_([ListItemStatus.purchased, ListItemStatus.received])
        list_rows = (
            select(ListItem.gift_id.label("gift_id"), purchased_list.label("bought"))
            .join(List, ListItem.list_id == List.id)
            .join(Gift, Gift.id == ListItem.gift_id)
            .where(List.occasion_id == occasion_dto.id)
        )
        next_event = (
            select(Occurrence.id)
            .where(Occurrence.occasion_id == occasion_dto.id, Occurrence.date >= today)
            .order_by(Occurrence.date)
            .limit(1)
            .scalar_subquery()
        )
        placement_rows = (
            select(
                OccurrenceGift.gift_id.label("gift_id"),
                OccurrenceGift.phase.in_(BOUGHT_PHASES).label("bought"),
            )
            .join(RecipientEnvelope, RecipientEnvelope.id == OccurrenceGift.envelope_id)
            .join(Gift, Gift.id == OccurrenceGift.gift_id)
            .where(RecipientEnvelope.occurrence_id == next_event)
        )
        rows = (await self.session.execute(list_rows)).all()
        rows += (await self.session.execute(placement_rows)).all()
        bought_by_gift: dict[int, bool] = {}
        for gift_id, bought in rows:
            bought_by_gift[gift_id] = bought_by_gift.get(gift_id, False) or bool(bought)
        total_items = len(bought_by_gift)
        purchased_items = sum(bought_by_gift.values())

        # Calculate days until using next_occurrence if available, else use date
        target_date = occasion_dto.next_occurrence or occasion_dto.date
        days_until = (target_date - today).days

        return DashboardOccasionSummary(
            id=occasion_dto.id,
            name=occasion_dto.name,
            date=occasion_dto.date,
            days_until=days_until,
            total_items=total_items,
            purchased_items=purchased_items,
        )

    async def _get_people_needing_gifts(self) -> list[PersonSummary]:
        """
        Get people who have pending gifts (not yet purchased).

        Returns people who have lists with items in IDEA or SELECTED status,
        sorted by number of pending gifts descending. Includes photo URLs,
        next occasion dates, and gift counts by status.

        Returns:
            List of PersonSummary with all enriched fields.
        """
        from app.models.occasion import Occasion

        # Subquery for pending items count per person
        pending_statuses = [ListItemStatus.idea, ListItemStatus.selected]
        today = datetime.date.today()

        # Main query with all needed fields
        stmt = (
            select(
                Person.id,
                Person.display_name,
                Person.photo_url,
                func.count(ListItem.id).label("pending_gifts"),
            )
            .join(List, List.person_id == Person.id)
            .join(ListItem, ListItem.list_id == List.id)
            .where(ListItem.status.in_(pending_statuses))
            .group_by(Person.id, Person.display_name, Person.photo_url)
            .having(func.count(ListItem.id) > 0)
            .order_by(func.count(ListItem.id).desc())
        )

        result = await self.session.execute(stmt)
        rows = result.all()

        # Build PersonSummary objects with additional data
        people_summaries = []
        for row in rows:
            # Query next occasion for this person
            next_occasion_stmt = (
                select(Occasion.date)
                .join(List, List.occasion_id == Occasion.id)
                .where(List.person_id == row.id)
                .where(Occasion.date >= today)
                .order_by(Occasion.date.asc())
                .limit(1)
            )
            next_occasion_result = await self.session.execute(next_occasion_stmt)
            next_occasion_date = next_occasion_result.scalar_one_or_none()

            # Query gift counts by status for this person
            gift_counts_stmt = (
                select(
                    ListItem.status,
                    func.count(ListItem.id).label("count"),
                )
                .join(List, ListItem.list_id == List.id)
                .where(List.person_id == row.id)
                .group_by(ListItem.status)
            )
            gift_counts_result = await self.session.execute(gift_counts_stmt)
            gift_counts_rows = gift_counts_result.all()

            # Map status to counts
            gift_counts = {
                "idea": 0,
                "needed": 0,  # "selected" status
                "purchased": 0,
            }
            for status_row in gift_counts_rows:
                # status_row is a Row with (status, count)
                status = status_row[0]
                count_val = status_row[1]
                if status == ListItemStatus.idea:
                    gift_counts["idea"] = count_val
                elif status == ListItemStatus.selected:
                    gift_counts["needed"] = count_val
                elif status == ListItemStatus.purchased:
                    gift_counts["purchased"] = count_val

            people_summaries.append(
                PersonSummary(
                    id=row.id,
                    display_name=row.display_name,
                    pending_gifts=row.pending_gifts,
                    photo_url=row.photo_url,
                    next_occasion=next_occasion_date.isoformat() if next_occasion_date else None,
                    gift_counts=gift_counts,
                )
            )

        return people_summaries

    async def _count_by_status(self, status: ListItemStatus) -> int:
        """
        Count list items with a specific status.

        Args:
            status: The ListItemStatus to count.

        Returns:
            Total count of items with the given status.
        """
        stmt = select(func.count(ListItem.id)).where(ListItem.status == status)
        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def _count_user_assignments(self, user_id: int) -> int:
        """
        Count list items assigned to a specific user.

        Counts items where assigned_to matches the user_id and status
        is not yet RECEIVED (still pending action from the user).

        Args:
            user_id: ID of the user to count assignments for.

        Returns:
            Number of items assigned to the user.
        """
        stmt = (
            select(func.count(ListItem.id))
            .where(ListItem.assigned_to == user_id)
            .where(ListItem.status != ListItemStatus.received)
        )
        result = await self.session.execute(stmt)
        return result.scalar() or 0

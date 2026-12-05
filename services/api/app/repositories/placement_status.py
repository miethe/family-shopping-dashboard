"""Catalog status mappings and shared placement scope."""

from sqlalchemy import String, and_, case, cast, func, select

from app.models.gift import GiftStatus
from app.models.list import List, ListVisibility
from app.models.list_item import ListItem
from app.models.occurrence import OccurrenceGift, RecipientEnvelope
from app.repositories.person_binding import recipient_ids_for

# Preserve the standalone catalog status when the legacy column mirrors a
# holiday phase. Slice 1 must never treat In hand or Wrapped as a disclosure.
STANDALONE_STATUS = "_status_before_holiday_sync"
STATUS_BY_PHASE = {
    "considering": GiftStatus.SELECTED,
    "bought": GiftStatus.PURCHASED,
    "in_hand": GiftStatus.RECEIVED,
    "wrapped": GiftStatus.RECEIVED,
    "given": GiftStatus.RECEIVED,
}
PHASE_BY_STATUS = {
    GiftStatus.IDEA: "considering",
    GiftStatus.SELECTED: "considering",
    GiftStatus.PURCHASED: "bought",
    GiftStatus.RECEIVED: "in_hand",
}
PHASE_ORDER = tuple(STATUS_BY_PHASE)
items = ListItem.__table__
lists = List.__table__


def status_for_placement(gift, phase: str) -> GiftStatus:
    if (
        phase == "considering" and gift.status == GiftStatus.IDEA
        and STANDALONE_STATUS in (gift.extra_data or {})
    ):
        return GiftStatus.IDEA
    return STATUS_BY_PHASE[phase]


def standalone_status(gift):
    return func.coalesce(gift.extra_data[STANDALONE_STATUS].as_string(), cast(gift.status, String))


def placement_source_visible(user_id):
    private_source = select(1).select_from(items.join(lists)).where(
        items.c.id == OccurrenceGift.source_list_item_id,
        lists.c.visibility == ListVisibility.private,
    )
    if user_id is None:
        return True
    return ~private_source.where(lists.c.user_id != user_id).correlate(OccurrenceGift).exists()


def catalog_placement_visible(user_id: int | None, person_id: int | None = None):
    if user_id is None:
        return True
    envelopes = RecipientEnvelope.__table__
    surprise = (
        select(1)
        .where(
            envelopes.c.id == OccurrenceGift.envelope_id,
            envelopes.c.person_id.in_(recipient_ids_for(user_id, person_id)),
        )
        .correlate(OccurrenceGift)
        .exists()
    )
    return and_(placement_source_visible(user_id), ~surprise)


def catalog_status(gift, user_id, person_id=None):
    phase = (
        select(
            case(
                (
                    and_(
                        OccurrenceGift.phase == "considering",
                        gift.status == GiftStatus.IDEA,
                        gift.extra_data[STANDALONE_STATUS].as_string().is_not(None),
                    ),
                    GiftStatus.IDEA.value,
                ),
                else_=case(
                    {phase: status.value for phase, status in STATUS_BY_PHASE.items()},
                    value=OccurrenceGift.phase,
                ),
            )
        )
        .where(OccurrenceGift.gift_id == gift.id, catalog_placement_visible(user_id, person_id))
        .order_by(
            case({phase: rank for rank, phase in enumerate(PHASE_ORDER)}, value=OccurrenceGift.phase)
            .desc()
        )
        .limit(1)
        .correlate(gift)
        .scalar_subquery()
    )
    return func.coalesce(phase, standalone_status(gift))


def synced_metadata(gift, extra_data=None):
    metadata = dict(gift.extra_data or {}) if extra_data is None else dict(extra_data)
    metadata[STANDALONE_STATUS] = (gift.extra_data or {}).get(STANDALONE_STATUS, gift.status.value)
    return metadata

"""SQL predicate for excluding unrevealed gifts for a viewer's recipients.

Callers must apply this before pagination, aggregation and relationship loading.
The caller is responsible for resolving the recipient IDs from the authenticated
viewer; an unbound viewer must supply all currently unbound person IDs.
"""

from collections.abc import Collection

from sqlalchemy import exists, or_, select
from sqlalchemy.sql.elements import ColumnElement

from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.list import List
from app.models.list_item import ListItem


def visible_gift_predicate(recipient_ids: Collection[int]) -> ColumnElement[bool]:
    """Select received gifts or gifts unrelated to any protected recipient."""
    recipients = tuple(recipient_ids)
    direct = exists(select(1).where(
        GiftPerson.gift_id == Gift.id,
        GiftPerson.person_id.in_(recipients),
        GiftPerson.role == GiftPersonRole.RECIPIENT,
    )).correlate(Gift)
    list_owned = exists(select(1).select_from(ListItem).join(
        List, List.id == ListItem.list_id
    ).where(
        ListItem.gift_id == Gift.id,
        List.person_id.in_(recipients),
    )).correlate(Gift)
    return or_(Gift.status == GiftStatus.RECEIVED, ~(direct | list_owned))

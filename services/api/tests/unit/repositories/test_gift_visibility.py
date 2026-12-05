"""Tests for the SQL visibility building block; integration coverage is still required."""

import pytest
from sqlalchemy import select

from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftReveal
from app.models.list import List, ListType, ListVisibility
from app.models.list_item import ListItem
from app.models.person import Person
from app.repositories.gift_visibility import visible_gift_predicate


@pytest.mark.asyncio
async def test_visibility_recipient_multi_list_and_reveal(async_session, test_user, test_person):
    other = Person(display_name="Synthetic other")
    async_session.add(other)
    await async_session.flush()
    direct = Gift(name="direct")
    multi = Gift(name="multi")
    owned = Gift(name="owned")
    revealed = Gift(name="received", status=GiftStatus.RECEIVED)
    buyer_only = Gift(name="buyer role")
    unrelated = Gift(name="unrelated")
    async_session.add_all([direct, multi, owned, revealed, buyer_only, unrelated])
    await async_session.flush()
    async_session.add_all([
        GiftPerson(gift_id=direct.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT),
        GiftPerson(gift_id=multi.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT),
        GiftPerson(gift_id=multi.id, person_id=other.id, role=GiftPersonRole.RECIPIENT),
        GiftReveal(gift_id=revealed.id, person_id=test_person.id),
        GiftPerson(gift_id=revealed.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT),
        GiftPerson(gift_id=buyer_only.id, person_id=test_person.id, role=GiftPersonRole.PURCHASER),
    ])
    gift_list = List(name="Synthetic list", type=ListType.ideas, visibility=ListVisibility.family,
                     user_id=test_user.id, person_id=test_person.id)
    async_session.add(gift_list)
    await async_session.flush()
    async_session.add(ListItem(gift_id=owned.id, list_id=gift_list.id))
    await async_session.flush()

    async def visible(ids):
        return set((await async_session.scalars(select(Gift.name).where(
            visible_gift_predicate(ids)
        ))).all())

    assert await visible([test_person.id]) == {"received", "buyer role", "unrelated"}
    assert await visible([other.id]) == {"direct", "owned", "received", "buyer role", "unrelated"}
    assert await visible([]) == {"direct", "multi", "owned", "received", "buyer role", "unrelated"}

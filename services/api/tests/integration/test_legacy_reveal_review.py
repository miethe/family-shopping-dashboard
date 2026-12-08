"""Owner review of legacy reveal candidates (invented household data only)."""

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.core.config import settings
from app.models.activity import ActivityLog
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftReveal, GiftRevealKeep
from tests.integration.test_recipient_visibility import BASE, bind_wish_household, get_json

LIST = "/gifts/legacy-reveal-candidates"


def decide_path(gift_id, person_id):
    return f"{BASE}{LIST}/{gift_id}/{person_id}"


async def legacy_gift(async_session, name, person_id):
    gift = Gift(name=name, status=GiftStatus.RECEIVED, legacy_reveal_candidate=True)
    async_session.add(gift)
    await async_session.flush()
    async_session.add(GiftPerson(gift_id=gift.id, person_id=person_id, role=GiftPersonRole.RECIPIENT))
    await async_session.commit()
    return gift


def without_trace(response):
    body = response.json()
    body.get("error", {}).pop("trace_id", None)
    return response.status_code, body


async def count(async_session, model, *where):
    return await async_session.scalar(select(func.count()).select_from(model).where(*where))


@pytest_asyncio.fixture
async def household(async_session, auth_service, test_user, test_person, monkeypatch):
    owner, owner_person, owner_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person
    )
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", owner.id)
    return owner, owner_person, owner_headers


@pytest.mark.asyncio
async def test_owner_reveals_and_keeps_hidden(client, async_session, auth_headers, test_person, household):
    _, _, owner_headers = household
    kite = await legacy_gift(async_session, "Invented kite", test_person.id)
    lamp = await legacy_gift(async_session, "Invented lamp", test_person.id)
    name = test_person.display_name
    assert await get_json(client, LIST, owner_headers) == [
        {"gift_id": kite.id, "person_id": test_person.id, "gift_name": "Invented kite", "person_name": name},
        {"gift_id": lamp.id, "person_id": test_person.id, "gift_name": "Invented lamp", "person_name": name},
    ]

    for _ in range(2):  # idempotent
        kept = await client.post(decide_path(lamp.id, test_person.id), headers=owner_headers,
                                 json={"decision": "keep_hidden"})
        assert kept.status_code == 204, kept.text
    assert [c["gift_id"] for c in await get_json(client, LIST, owner_headers)] == [kite.id]
    assert await count(async_session, GiftRevealKeep) == 1
    assert await count(async_session, GiftReveal) == 0
    assert await count(async_session, ActivityLog, ActivityLog.action == "GIFT_KEPT_HIDDEN") == 1
    # Keep hidden changes nothing for the recipient.
    assert (await client.get(f"{BASE}/gifts/{lamp.id}", headers=auth_headers)).status_code == 404
    assert (await client.get(f"{BASE}/gifts/{kite.id}", headers=auth_headers)).status_code == 404

    for _ in range(2):
        revealed = await client.post(decide_path(kite.id, test_person.id), headers=owner_headers,
                                     json={"decision": "reveal"})
        assert revealed.status_code == 204, revealed.text
    assert await get_json(client, LIST, owner_headers) == []
    assert await count(async_session, GiftReveal) == 1
    assert await count(async_session, ActivityLog, ActivityLog.action == "GIFT_REVEALED") == 1
    assert (await get_json(client, f"/gifts/{kite.id}", auth_headers))["name"] == "Invented kite"
    assert (await client.get(f"{BASE}/gifts/{lamp.id}", headers=auth_headers)).status_code == 404

    # A reveal cannot be taken back; a keep can later become a reveal.
    undo = await client.post(decide_path(kite.id, test_person.id), headers=owner_headers,
                             json={"decision": "keep_hidden"})
    assert undo.status_code == 409
    assert undo.json()["error"]["code"] == "ALREADY_REVEALED"
    later = await client.post(decide_path(lamp.id, test_person.id), headers=owner_headers,
                              json={"decision": "reveal"})
    assert later.status_code == 204
    assert await count(async_session, GiftRevealKeep) == 0
    assert (await get_json(client, f"/gifts/{lamp.id}", auth_headers))["name"] == "Invented lamp"


@pytest.mark.asyncio
async def test_non_owner_learns_nothing(client, async_session, auth_headers, test_person, household):
    kite = await legacy_gift(async_session, "Invented kite", test_person.id)
    responses = [
        await client.get(f"{BASE}{LIST}", headers=auth_headers),
        await client.post(decide_path(kite.id, test_person.id), headers=auth_headers,
                          json={"decision": "reveal"}),
        await client.post(decide_path(kite.id, test_person.id), headers=auth_headers,
                          json={"decision": "keep_hidden"}),
        await client.post(decide_path(987654, test_person.id), headers=auth_headers,
                          json={"decision": "reveal"}),
        await client.post(decide_path(kite.id, 987654), headers=auth_headers, json={"decision": "bogus"}),
    ]
    assert {r.status_code for r in responses} == {403}
    assert len({r.content for r in responses}) == 1
    assert await count(async_session, GiftReveal) == 0
    assert await count(async_session, GiftRevealKeep) == 0
    assert (await client.get(f"{BASE}/gifts/{kite.id}", headers=auth_headers)).status_code == 404


@pytest.mark.asyncio
async def test_owner_cannot_see_or_decide_own_concealed_gift(client, async_session, household):
    _, owner_person, owner_headers = household
    surprise = await legacy_gift(async_session, "Invented surprise", owner_person.id)
    assert await get_json(client, LIST, owner_headers) == []
    hidden = await client.post(decide_path(surprise.id, owner_person.id), headers=owner_headers,
                               json={"decision": "reveal"})
    missing = await client.post(decide_path(987654, owner_person.id), headers=owner_headers,
                                json={"decision": "reveal"})
    assert hidden.status_code == 404
    assert without_trace(hidden) == without_trace(missing)
    assert await count(async_session, GiftReveal) == 0


@pytest.mark.asyncio
async def test_non_candidate_pairs_are_not_decidable(client, async_session, test_person, household):
    _, _, owner_headers = household
    plain = Gift(name="Invented plain gift", status=GiftStatus.RECEIVED)
    async_session.add(plain)
    await async_session.flush()
    async_session.add(GiftPerson(gift_id=plain.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT))
    await async_session.commit()
    response = await client.post(decide_path(plain.id, test_person.id), headers=owner_headers,
                                 json={"decision": "reveal"})
    assert response.status_code == 404
    assert await count(async_session, GiftReveal) == 0

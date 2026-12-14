"""B2: a creator can place their own idea for someone else in an event."""

from datetime import date

import pytest
from sqlalchemy import select

from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User

BASE = "/api/v1"


async def household(async_session, auth_service, test_user, test_person):
    partner = User(email="b2-partner@example.test", password_hash="unused")
    partner_person = Person(display_name="Synthetic partner")
    kid = Person(display_name="Synthetic kid")
    kid_user = User(email="b2-kid@example.test", password_hash="unused")
    async_session.add_all([partner, partner_person, kid, kid_user])
    await async_session.flush()
    async_session.add_all([
        PersonBinding(user_id=partner.id, person_id=partner_person.id, verified=True),
        PersonBinding(user_id=kid_user.id, person_id=kid.id, verified=True),
    ])
    await async_session.commit()

    def headers(user):
        return {"Authorization": f"Bearer {auth_service.create_access_token(user.id)}"}

    return kid, headers(partner), headers(kid_user)


async def christmas(async_session, test_occasion):
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add(event)
    await async_session.commit()
    return event


async def placed_for(async_session, gift_id):
    return list(await async_session.scalars(
        select(RecipientEnvelope.person_id)
        .join(OccurrenceGift, OccurrenceGift.envelope_id == RecipientEnvelope.id)
        .where(OccurrenceGift.gift_id == gift_id)
    ))


@pytest.mark.asyncio
@pytest.mark.parametrize("bound_later", [True, False], ids=["bound-after-capture", "still-unbound"])
async def test_creator_adds_own_idea_for_someone_else_to_an_event(
    client, async_session, auth_service, auth_headers, test_user, test_person, test_occasion,
    bound_later,
):
    kid, partner_headers, kid_headers = await household(
        async_session, auth_service, test_user, test_person
    )
    event = await christmas(async_session, test_occasion)
    # Captured before the creator's account was bound (the first-use path).
    created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
        "name": "Synthetic dinosaur puzzle", "person_ids": [kid.id], "price": 25,
    })
    assert created.status_code == 201, created.text
    gift_id = created.json()["id"]
    if bound_later:
        async_session.add(PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True))
        await async_session.commit()

    result = await client.patch(f"{BASE}/gifts/{gift_id}", headers=auth_headers, json={
        "occurrence_id": event.id, "add_only": True,
    })
    assert result.status_code == 200, result.text
    assert await placed_for(async_session, gift_id) == [kid.id]

    # The recipient still cannot see the gift.
    assert (await client.get(f"{BASE}/gifts/{gift_id}", headers=kid_headers)).status_code == 404
    # The partner sees it.
    assert (await client.get(f"{BASE}/gifts/{gift_id}", headers=partner_headers)).status_code == 200
    if bound_later:
        # A bound creator who is not the recipient now sees the shared gift itself.
        mine = await client.get(f"{BASE}/gifts/{gift_id}", headers=auth_headers)
        assert mine.status_code == 200, mine.text
        assert mine.json()["name"] == "Synthetic dinosaur puzzle"


@pytest.mark.asyncio
async def test_own_wish_still_rejects_event_placement(
    client, async_session, auth_service, auth_headers, test_user, test_person, test_occasion,
):
    """A wish for the creator themselves stays a wish: no planning fields."""
    await household(async_session, auth_service, test_user, test_person)
    async_session.add(PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True))
    await async_session.commit()
    event = await christmas(async_session, test_occasion)
    created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
        "name": "My own wish", "person_ids": [test_person.id],
    })
    assert created.status_code == 201, created.text
    result = await client.patch(f"{BASE}/gifts/{created.json()['id']}", headers=auth_headers, json={
        "occurrence_id": event.id,
    })
    assert result.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["gift", "list-item"])
async def test_plan_to_buy_writes_the_status_both_partners_see(
    client, async_session, auth_service, auth_headers, test_user, test_person, route,
):
    """B5: after binding, the creator's "Plan to buy" changes the shared status."""
    kid, partner_headers, kid_headers = await household(
        async_session, auth_service, test_user, test_person
    )
    created = await client.post(f"{BASE}/gifting/ideas", headers=auth_headers, json={
        "name": "Synthetic glow stickers", "person_id": kid.id, "kind": "ideas",
    })
    assert created.status_code == 201, created.text
    gift_id = created.json()["id"]
    async_session.add(PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True))
    await async_session.commit()

    if route == "gift":
        result = await client.patch(f"{BASE}/gifts/{gift_id}", headers=auth_headers, json={
            "status": "selected",
        })
        assert result.status_code == 200, result.text
        expected = "selected"
        def status_of(body):
            return body["status"]
    else:
        items = (await client.get(f"{BASE}/gifts/{gift_id}", headers=auth_headers)).json()["list_items"]
        assert items, "capture should create a list item"
        result = await client.put(
            f"{BASE}/list-items/{items[0]['id']}/status", headers=auth_headers,
            json={"status": "selected"},
        )
        assert result.status_code == 200, result.text
        expected = "selected"
        def status_of(body):
            return body["list_items"][0]["status"]

    mine = await client.get(f"{BASE}/gifts/{gift_id}", headers=auth_headers)
    theirs = await client.get(f"{BASE}/gifts/{gift_id}", headers=partner_headers)
    assert mine.status_code == theirs.status_code == 200, (mine.text, theirs.text)
    assert status_of(mine.json()) == status_of(theirs.json()) == expected
    assert (await client.get(f"{BASE}/gifts/{gift_id}", headers=kid_headers)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", [False, True])
async def test_add_cannot_move_an_existing_gift(
    client, async_session, auth_service, auth_headers, test_user, test_person, test_occasion, bound,
):
    kid, _, _ = await household(async_session, auth_service, test_user, test_person)
    first = await christmas(async_session, test_occasion)
    second = Occurrence(occasion_id=test_occasion.id, date=date(2027, 12, 25))
    async_session.add(second)
    if bound:
        async_session.add(PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True))
    await async_session.commit()
    created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
        "name": "Puzzle", "person_ids": [kid.id], "occurrence_id": first.id,
    })
    assert created.status_code == 201, created.text
    gift_id = created.json()["id"]
    patch = {"occurrence_id": second.id}
    if bound:
        patch["add_only"] = True
    result = await client.patch(f"{BASE}/gifts/{gift_id}", headers=auth_headers, json=patch)
    assert result.status_code == 409, result.text
    assert (await async_session.scalars(
        select(RecipientEnvelope.occurrence_id)
        .join(OccurrenceGift, OccurrenceGift.envelope_id == RecipientEnvelope.id)
        .where(OccurrenceGift.gift_id == gift_id)
    )).all() == [first.id]


@pytest.mark.asyncio
async def test_unbound_rename_reaches_partner_without_exposing_gift(
    client, async_session, auth_service, auth_headers, test_user, test_person,
):
    kid, partner, recipient = await household(async_session, auth_service, test_user, test_person)
    created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
        "name": "Puzzle", "person_ids": [kid.id],
    })
    url = f"{BASE}/gifts/{created.json()['id']}"
    result = await client.patch(url, headers=auth_headers, json={"name": "Dinosaurs"})
    assert result.status_code == 200, result.text
    assert result.json()["name"] == "Dinosaurs"
    assert (await client.get(url, headers=partner)).json()["name"] == "Dinosaurs"
    assert (await client.get(url, headers=recipient)).status_code == 404

    # A subsequent private rename by a giver must not be overwritten or disclosed.
    private = await client.patch(url, headers=partner, json={"name": "Surprise"})
    assert private.status_code == 200, private.text
    again = await client.patch(url, headers=auth_headers, json={"name": "Dinosaur puzzle"})
    assert again.json()["name"] == "Dinosaur puzzle"
    assert (await client.get(url, headers=partner)).json()["name"] == "Surprise"

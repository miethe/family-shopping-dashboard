from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person, PersonOccasion
from app.models.person_binding import PersonBinding
from app.models.user import User

BASE = "/api/v1/gifting"


@pytest.fixture
def target_date():
    return date(2026, 12, 25)


async def event_with_people(session, occasion_id, event_date, people):
    event = Occurrence(occasion_id=occasion_id, date=event_date)
    session.add_all([event, *(person for person, _ in people)])
    await session.flush()
    envelopes = [
        RecipientEnvelope(occurrence_id=event.id, person_id=person.id, count_allowance=target)
        for person, target in people
    ]
    session.add_all(envelopes)
    await session.commit()
    return event, envelopes


async def plan_gift(session, envelope, *, phase="considering", quantity=1, received=False):
    gift = Gift(
        name="Synthetic craft kit",
        price=Decimal("12.00"),
        status=GiftStatus.RECEIVED if received else GiftStatus.IDEA,
    )
    session.add(gift)
    await session.flush()
    placement = OccurrenceGift(
        envelope_id=envelope.id,
        gift_id=gift.id,
        phase=phase,
        quantity=quantity,
        unit_price=gift.price,
    )
    session.add(placement)
    await session.commit()
    return gift


async def read(client, path, headers):
    response = await client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_start_planning_populates_empty_roll_call_without_replacing_allowances(
    client, buyer_headers, async_session, test_occasion, target_date
):
    child = Person(display_name="Cedar Hartwell")
    adult = Person(display_name="Avery Hartwell")
    event, envelopes = await event_with_people(
        async_session, test_occasion.id, target_date, [(child, None), (adult, None)]
    )
    envelopes[1].money_allowance = Decimal("35")
    await async_session.commit()
    path = f"{BASE}/occurrences/{event.id}"

    before = await read(client, f"{path}/roll-call", buyer_headers)
    assert [person["person_id"] for person in before["people"]] == [adult.id]

    for person in (child, adult, child):
        response = await client.put(
            f"{path}/people/{person.id}",
            headers=buyer_headers,
            json={"start_planning": True, "count_allowance": 1},
        )
        assert response.status_code == 200, response.text

    after = await read(client, f"{path}/roll-call", buyer_headers)
    assert {p["person_id"]: p["remaining"] for p in after["people"]} == {child.id: 1, adult.id: 1}
    targets = {e["person_id"]: e for e in response.json()["envelopes"]}
    assert targets[child.id]["count_allowance"] == 1
    assert targets[adult.id]["count_allowance"] is None
    assert Decimal(targets[adult.id]["money_allowance"]) == Decimal("35")

    await client.patch(path, headers=buyer_headers, json={"closed": True})
    response = await client.put(
        f"{path}/people/{child.id}", headers=buyer_headers, json={"start_planning": True}
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_coverage_uses_count_target_or_one_bought(
    client, buyer_headers, async_session, test_occasion, target_date
):
    child = Person(display_name="Synthetic child", birthdate=date(2017, 5, 1))
    adult = Person(display_name="Synthetic adult")
    fallback = Person(display_name="Synthetic cousin")
    zero = Person(display_name="Synthetic neighbor")
    event, envelopes = await event_with_people(
        async_session,
        test_occasion.id,
        target_date,
        [(child, 3), (adult, 3), (fallback, None), (zero, 0)],
    )
    await plan_gift(async_session, envelopes[0], phase="wrapped")
    await plan_gift(async_session, envelopes[0], quantity=6)
    await plan_gift(async_session, envelopes[1], phase="in_hand", quantity=3)
    await plan_gift(async_session, envelopes[2])
    path = f"{BASE}/occurrences/{event.id}/roll-call"

    data = await read(client, path, buyer_headers)
    assert [person["person_id"] for person in data["people"]] == [
        child.id,
        fallback.id,
        zero.id,
        adult.id,
    ]
    assert [(p["bought"], p["ideas"], p["target"], p["remaining"]) for p in data["people"]] == [
        (1, 6, 3, 2),
        (0, 1, 1, 1),
        (0, 0, 0, 0),
        (3, 0, 3, 0),
    ]
    await plan_gift(async_session, envelopes[2], phase="given")
    data = await read(client, path, buyer_headers)
    row = next(person for person in data["people"] if person["person_id"] == fallback.id)
    assert (row["bought"], row["remaining"]) == (1, 0)


@pytest.mark.asyncio
async def test_matching_and_undo_are_scoped_to_the_event_idea_and_actor(
    client, buyer_headers, async_session, test_occasion, test_user, auth_service, target_date
):
    friend = Person(display_name="Synthetic friend")
    peer = Person(display_name="Synthetic second planner")
    own_id = await async_session.scalar(
        select(PersonBinding.person_id).where(PersonBinding.user_id == test_user.id)
    )
    own = await async_session.get(Person, own_id)
    event, envelopes = await event_with_people(
        async_session, test_occasion.id, target_date, [(friend, 2), (peer, 0), (own, 3)]
    )
    other = User(email="roll-call-peer@example.test", password_hash="unused")
    idea = Gift(name="Synthetic lantern", price=Decimal("19.00"), sale_price=Decimal("15.00"))
    hidden = Gift(name="Synthetic surprise")
    async_session.add_all([other, idea, hidden])
    await async_session.flush()
    async_session.add_all(
        [
            PersonBinding(user_id=other.id, person_id=peer.id, verified=True),
            GiftPerson(gift_id=hidden.id, person_id=own.id, role=GiftPersonRole.RECIPIENT),
        ]
    )
    await async_session.commit()
    peer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(user_id=other.id)}"}
    path = f"{BASE}/occurrences/{event.id}/roll-call"
    before = await read(client, path, buyer_headers)
    assert [item["id"] for item in before["ideas"]] == [idea.id]

    async def match(gift_id, person_id):
        return await client.post(
            f"{path}/matches",
            headers=buyer_headers,
            json={"gift_id": gift_id, "person_id": person_id},
        )

    assert (await match(hidden.id, friend.id)).status_code == 404
    assert (await match(idea.id, own.id)).status_code == 404
    assert (await match(idea.id, peer.id)).status_code == 404
    assert (await client.get(path)).status_code in (401, 403)

    response = await match(idea.id, friend.id)
    assert response.status_code == 201, response.text
    receipt = response.json()
    undo_path = f"{path}/matches/{receipt['placement_id']}/undo"
    undo = {"undo_token": receipt["undo_token"]}
    assert (await match(idea.id, friend.id)).status_code == 404
    placed = (await read(client, path.removesuffix("/roll-call"), buyer_headers))["envelopes"]
    gift = next(row for row in placed if row["id"] == envelopes[0].public_id)["gifts"][0]
    assert (gift["id"], gift["phase"], gift["price"]) == (idea.id, "considering", "15.00")
    data = await read(client, path, buyer_headers)
    assert data["ideas"] == []
    assert data["people"][0]["ideas"] == 1
    assert (await client.post(undo_path, headers=peer_headers, json=undo)).status_code == 404
    assert (
        await client.post(undo_path, headers=buyer_headers, json={"undo_token": "0" * 64})
    ).status_code == 404
    for phase in ("bought", "considering"):
        result = await client.patch(
            f"{BASE}/gifts/{receipt['placement_id']}", headers=buyer_headers, json={"phase": phase}
        )
        assert result.status_code == 200, result.text
    assert (await client.post(undo_path, headers=buyer_headers, json=undo)).status_code == 200
    assert await read(client, path, buyer_headers) == before

    response = await match(idea.id, friend.id)
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert (
        await client.patch(
            f"{BASE}/gifts/{receipt['placement_id']}",
            headers=buyer_headers,
            json={"phase": "bought"},
        )
    ).status_code == 200
    assert (
        await client.post(
            f"{path}/matches/{receipt['placement_id']}/undo",
            headers=buyer_headers,
            json={"undo_token": receipt["undo_token"]},
        )
    ).status_code == 409


@pytest.mark.asyncio
async def test_roll_call_is_invariant_and_own_budget_fields_are_blank(
    client, buyer_headers, async_session, test_occasion, test_user, target_date
):
    own_id = await async_session.scalar(
        select(PersonBinding.person_id).where(PersonBinding.user_id == test_user.id)
    )
    own = await async_session.get(Person, own_id)
    friend = Person(display_name="Synthetic friend")
    event, envelopes = await event_with_people(
        async_session, test_occasion.id, target_date, [(own, 3), (friend, 2)]
    )
    envelopes[0].money_allowance = Decimal("20.00")
    await plan_gift(async_session, envelopes[0], phase="given", received=True)

    path = f"{BASE}/occurrences/{event.id}/roll-call"
    implicit_person = Person(display_name="Synthetic bystander")
    async_session.add(implicit_person)
    await async_session.commit()
    before = await read(client, path, buyer_headers)
    assert [person["person_id"] for person in before["people"]] == [friend.id]
    assert before["ideas"] == []
    surprise = await plan_gift(async_session, envelopes[0], phase="bought")
    implicit = RecipientEnvelope(occurrence_id=event.id, person_id=implicit_person.id)
    async_session.add(implicit)
    await async_session.flush()
    async_session.add(OccurrenceGift(envelope_id=implicit.id, gift_id=surprise.id, phase="wrapped"))
    await async_session.commit()

    assert await read(client, path, buyer_headers) == before
    budget = await read(client, f"{BASE}/budgets?year=2026", buyer_headers)
    view = budget["events"][0]["occurrences"][0]
    own_row = next(envelope for envelope in view["envelopes"] if envelope["person_id"] == own.id)
    assert own_row["is_own"] is True
    assert all(
        own_row[key] is None
        for key in (
            "spent",
            "planned",
            "purchased_count",
            "phases",
            "unknown_prices",
            "money_allowance",
            "count_allowance",
            "remaining_money",
            "remaining_count",
        )
    )
    assert budget["spent"] == budget["allocated"] == "0"
    assert budget["purchased_count"] == 0


@pytest.mark.asyncio
async def test_unplanned_roll_call_suggests_household_and_enrols_one_match(
    client, buyer_headers, async_session, test_occasion, test_user, target_date
):
    own = await async_session.scalar(
        select(PersonBinding.person_id).where(PersonBinding.user_id == test_user.id)
    )
    wren = Person(display_name="Wren Hartwell", birthdate=date(2018, 6, 5))
    milo = Person(display_name="Milo Hartwell", birthdate=date(2016, 8, 12))
    idea = Gift(name="Hartwell craft kit")
    event, _ = await event_with_people(async_session, test_occasion.id, target_date, [])
    async_session.add_all([wren, milo, idea])
    await async_session.commit()
    path = f"{BASE}/occurrences/{event.id}/roll-call"
    before = await read(client, path, buyer_headers)
    assert before["roster"] == "suggested"
    assert before["people"] == []
    rows = {person["person_id"]: person for person in before["suggested_people"]}
    household = set(await async_session.scalars(select(Person.id)))
    assert rows.keys() == household - {own}
    assert rows[wren.id]["group"] == "Kids"
    assert {(p["bought"], p["ideas"], p["remaining"], p["target"]) for p in rows.values()} == {
        (0, 0, 1, 1)
    }
    assert not await async_session.scalar(select(RecipientEnvelope.id))

    for person_id, expected in ((own, 404), (wren.id, 201)):
        result = await client.post(
            f"{path}/matches", headers=buyer_headers,
            json={"gift_id": idea.id, "person_id": person_id},
        )
        assert result.status_code == expected, result.text

    after = await read(client, path, buyer_headers)
    assert after["roster"] == "planned"
    assert [(p["person_id"], p["ideas"]) for p in after["people"]] == [(wren.id, 1)]
    assert {p["person_id"] for p in after["suggested_people"]} == household - {own, wren.id}

    second_idea = Gift(name="Hartwell paper kite")
    async_session.add(second_idea)
    await async_session.commit()
    match = await client.post(
        f"{path}/matches", headers=buyer_headers,
        json={"gift_id": second_idea.id, "person_id": milo.id},
    )
    assert match.status_code == 201, match.text
    mixed = await read(client, path, buyer_headers)
    assert {p["person_id"] for p in mixed["people"]} == {wren.id, milo.id}
    assert {p["person_id"] for p in mixed["suggested_people"]} == household - {own, wren.id, milo.id}


@pytest.mark.asyncio
async def test_plan_everyone_adds_the_rest_and_own_person_once(
    client, buyer_headers, async_session, test_occasion, target_date, auth_service
):
    own = await async_session.scalar(select(PersonBinding).where(PersonBinding.verified))
    planned = Person(display_name="Juno Hartwell")
    unplanned = Person(display_name="Sam Hartwell")
    observer = User(email="observer@example.test", password_hash="unused")
    event, _ = await event_with_people(async_session, test_occasion.id, target_date, [(planned, 3)])
    async_session.add_all([unplanned, observer])
    await async_session.flush()
    async_session.add(PersonBinding(user_id=observer.id, person_id=unplanned.id, verified=True))
    await async_session.commit()
    path = f"{BASE}/occurrences/{event.id}/roll-call"
    before = await read(client, path, buyer_headers)
    assert before["roster"] == "planned"
    assert {p["person_id"] for p in before["suggested_people"]} == {unplanned.id}
    for _ in range(2):
        response = await client.post(f"{path}/plan-everyone", headers=buyer_headers)
        assert response.status_code == 200, response.text
        assert response.json()["suggested_people"] == []
        assert {p["person_id"]: p["target"] for p in response.json()["people"]} == {
            planned.id: 3, unplanned.id: 1,
        }
    envelopes = (await async_session.scalars(select(RecipientEnvelope))).all()
    assert {e.person_id: e.count_allowance for e in envelopes} == {
        own.person_id: 1, planned.id: 3, unplanned.id: 1,
    }
    assert all(e.planned for e in envelopes if e.person_id != planned.id)

    observer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(observer.id)}"}
    observed = await read(client, path, observer_headers)
    assert {p["person_id"] for p in observed["people"]} == {own.person_id, planned.id}
    event.closed = True
    await async_session.commit()
    assert (await client.post(f"{path}/plan-everyone", headers=buyer_headers)).status_code == 409


@pytest.mark.asyncio
async def test_linked_unplanned_people_lead_suggestions_and_can_be_added(
    client, buyer_headers, async_session, test_occasion, target_date
):
    own = await async_session.scalar(select(PersonBinding).where(PersonBinding.verified))
    birthday_person = Person(display_name="Cedar Hartwell")
    guest = Person(display_name="Avery Hartwell")
    event, _ = await event_with_people(async_session, test_occasion.id, target_date, [])
    async_session.add_all([birthday_person, guest])
    await async_session.flush()
    async_session.add_all(
        PersonOccasion(occasion_id=test_occasion.id, person_id=person_id)
        for person_id in (birthday_person.id, own.person_id)
    )
    await async_session.commit()

    path = f"{BASE}/occurrences/{event.id}"
    rows = await read(client, f"{path}/roll-call", buyer_headers)
    assert rows["roster"] == "suggested"
    assert rows["people"] == []
    assert [(row["person_id"], row["linked"]) for row in rows["suggested_people"]] == [
        (birthday_person.id, True), (guest.id, False),
    ]
    linked = rows["suggested_people"][0]
    assert (linked["bought"], linked["ideas"], linked["target"]) == (0, 0, 1)
    assert (await async_session.scalars(select(RecipientEnvelope))).all() == []

    response = await client.put(
        f"{path}/people/{birthday_person.id}", headers=buyer_headers, json={"start_planning": True},
    )
    assert response.status_code == 200, response.text
    rows = await read(client, f"{path}/roll-call", buyer_headers)
    assert rows["roster"] == "planned"
    assert [row["person_id"] for row in rows["people"]] == [birthday_person.id]
    assert [row["person_id"] for row in rows["suggested_people"]] == [guest.id]

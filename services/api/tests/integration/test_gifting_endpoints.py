"""Event history, count/money math, phase corrections and privacy contracts."""

import pytest

from app.models.list import ListVisibility

BASE = "/api/v1/gifting"


async def occurrence(client, headers, occasion_id, date="2026-12-25"):
    response = await client.post(
        f"{BASE}/occurrences",
        headers=headers,
        json={"occasion_id": occasion_id, "date": date, "budget_total": "100.00"},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_allowances_phases_history_and_rollups(
    client, buyer_headers, test_occasion, test_person, test_gift
):
    current = await occurrence(client, buyer_headers, test_occasion.id)
    following = await occurrence(client, buyer_headers, test_occasion.id, "2027-12-25")
    path = f"{BASE}/occurrences/{current['id']}"
    response = await client.put(
        f"{path}/people/{test_person.id}",
        headers=buyer_headers,
        json={"money_allowance": "50.00", "count_allowance": 2},
    )
    envelope = response.json()["envelopes"][0]
    assert envelope["remaining_count"] == 2
    response = await client.post(
        f"{BASE}/envelopes/{envelope['id']}/gifts",
        headers=buyer_headers,
        json={"gift_id": test_gift.id, "quantity": 3, "unit_price": "20.00"},
    )
    assert response.status_code == 201, response.text
    placement = response.json()["placement_id"]
    for phase in ["bought", "in_hand", "wrapped", "given", "considering", "given"]:
        assert (
            await client.patch(
                f"{BASE}/gifts/{placement}", headers=buyer_headers, json={"phase": phase}
            )
        ).status_code == 200
    data = (await client.get(path, headers=buyer_headers)).json()
    assert data["spent"] == "60.00"
    assert data["envelopes"][0]["remaining_money"] == "-10.00"
    assert data["envelopes"][0]["remaining_count"] == -1
    assert data["phases"]["given"] == 3
    assert (
        await client.get(f"{BASE}/occurrences/{following['id']}", headers=buyer_headers)
    ).json()["spent"] == "0"
    rollup = (await client.get(f"{BASE}/budgets?year=2026", headers=buyer_headers)).json()
    assert rollup["spent"] == "60.00"
    assert len(rollup["events"][0]["occurrences"]) == 1
    assert rollup["allocated"] == "50.00"
    person = (await client.get(f"{BASE}/people/{test_person.id}", headers=buyer_headers)).json()
    assert person["past_gifts"][0]["phase"] == "given"
    assert (await client.patch(path, headers=buyer_headers, json={"closed": True})).json()[
        "closed"
    ] is True


@pytest.mark.asyncio
async def test_validation_duplicates_missing_and_auth(
    client, buyer_headers, test_occasion, test_person, test_gift
):
    person_id, gift_id, occasion_id = test_person.id, test_gift.id, test_occasion.id
    assert (await client.get(f"{BASE}/occurrences")).status_code in (401, 403)
    current = await occurrence(client, buyer_headers, occasion_id)
    assert (
        await client.post(
            f"{BASE}/occurrences",
            headers=buyer_headers,
            json={"occasion_id": occasion_id, "date": "2026-12-25"},
        )
    ).status_code == 409
    path = f"{BASE}/occurrences/{current['id']}/people/{person_id}"
    assert (
        await client.put(path, headers=buyer_headers, json={"count_allowance": -1})
    ).status_code == 422
    assert (
        await client.put(path, headers=buyer_headers, json={"money_allowance": -1})
    ).status_code == 422
    assert (
        await client.put(
            f"{BASE}/occurrences/99999/people/{person_id}", headers=buyer_headers, json={}
        )
    ).status_code == 404
    response = await client.put(
        path, headers=buyer_headers, json={"money_allowance": 0, "count_allowance": 0}
    )
    envelope = response.json()["envelopes"][0]
    assert envelope["remaining_money"] == "0.00"
    assert envelope["remaining_count"] == 0
    assert (await client.put(path, headers=buyer_headers, json={})).json()["envelopes"][0][
        "remaining_count"
    ] is None
    gift_path = f"{BASE}/envelopes/{envelope['id']}/gifts"
    assert (
        await client.post(gift_path, headers=buyer_headers, json={"gift_id": gift_id})
    ).status_code == 201
    assert (
        await client.post(gift_path, headers=buyer_headers, json={"gift_id": gift_id})
    ).status_code == 409
    assert (
        await client.patch(f"{BASE}/gifts/99999", headers=buyer_headers, json={"phase": "given"})
    ).status_code == 404
    assert (
        await client.patch(f"{BASE}/gifts/1", headers=buyer_headers, json={"phase": "received"})
    ).status_code == 422


@pytest.mark.asyncio
async def test_capture_person_and_unknown_prices(client, buyer_headers, test_person, test_occasion):
    current = await occurrence(client, buyer_headers, test_occasion.id)
    payload = {
        "name": "Demo telescope",
        "url": "https://example.com/telescope",
        "person_id": test_person.id,
        "occurrence_id": current["id"],
    }
    response = await client.post(f"{BASE}/ideas", headers=buyer_headers, json=payload)
    assert response.status_code == 201, response.text
    person = (await client.get(f"{BASE}/people/{test_person.id}", headers=buyer_headers)).json()
    assert person["ideas"][0]["url"] == payload["url"]
    wish = await client.post(
        f"{BASE}/ideas",
        headers=buyer_headers,
        json={"name": "Demo wishlist book", "person_id": test_person.id, "kind": "wishlist"},
    )
    assert wish.status_code == 201
    saved = (await client.get(f"{BASE}/ideas", headers=buyer_headers)).json()
    assert any(g["id"] == wish.json()["id"] for g in saved)

    data = (await client.get(f"{BASE}/occurrences/{current['id']}", headers=buyer_headers)).json()
    assert data["unknown_prices"] == 1
    assert data["spent"] == "0"
    assert data["envelopes"][0]["remaining_money"] is None
    assert (
        await client.post(f"{BASE}/ideas", headers=buyer_headers, json={"name": "   "})
    ).status_code == 400
    assert (
        await client.post(
            f"{BASE}/ideas",
            headers=buyer_headers,
            json={"name": "Demo", "url": "javascript:alert(1)"},
        )
    ).status_code == 422
    assert (
        await client.post(
            f"{BASE}/ideas",
            headers=buyer_headers,
            json={"name": "Demo", "occurrence_id": current["id"]},
        )
    ).status_code == 400
    assert (
        await client.post(f"{BASE}/ideas", headers=buyer_headers, json={"name": "Floating demo"})
    ).status_code == 201
    assert (await client.get(f"{BASE}/ideas", headers=buyer_headers)).json()[0][
        "name"
    ] == "Floating demo"


@pytest.mark.asyncio
async def test_synthetic_intake_purchase_roll_call_and_undo(
    client, buyer_headers, test_person, test_occasion
):
    """Exercise the same signed-in endpoints used by the local intake UI."""
    event = await occurrence(client, buyer_headers, test_occasion.id, "2026-12-26")
    payload = {
        "name": "Synthetic puzzle",
        "price": "18.00",
        "person_id": test_person.id,
        "occurrence_id": event["id"],
        "kind": "ideas",
    }
    captured = await client.post(f"{BASE}/ideas", headers=buyer_headers, json=payload)
    assert captured.status_code == 201, captured.text
    gift_id = captured.json()["id"]

    planned = (await client.get(
        f"{BASE}/occurrences/{event['id']}", headers=buyer_headers
    )).json()
    placement = next(
        gift["placement_id"]
        for envelope in planned["envelopes"]
        for gift in envelope["gifts"]
        if gift["id"] == gift_id
    )
    before = (await client.get(
        f"{BASE}/occurrences/{event['id']}/roll-call", headers=buyer_headers
    )).json()
    recipient = next(person for person in before["people"] if person["person_id"] == test_person.id)
    assert (recipient["bought"], recipient["ideas"]) == (0, 1)

    changed = await client.patch(
        f"{BASE}/gifts/{placement}", headers=buyer_headers, json={"phase": "bought"}
    )
    assert changed.status_code == 200, changed.text
    after = (await client.get(
        f"{BASE}/occurrences/{event['id']}/roll-call", headers=buyer_headers
    )).json()
    recipient = next(person for person in after["people"] if person["person_id"] == test_person.id)
    assert (recipient["bought"], recipient["ideas"]) == (1, 0)

    undone = await client.delete(f"/api/v1/gifts/{gift_id}", headers=buyer_headers)
    assert undone.status_code == 204, undone.text
    restored = (await client.get(
        f"{BASE}/occurrences/{event['id']}/roll-call", headers=buyer_headers
    )).json()
    assert all(person["person_id"] != test_person.id for person in restored["people"])
    event_after_undo = (await client.get(
        f"{BASE}/occurrences/{event['id']}", headers=buyer_headers
    )).json()
    assert all(gift["id"] != gift_id for row in event_after_undo["envelopes"] for gift in row["gifts"])


@pytest.mark.asyncio
async def test_private_wishlist_hidden_from_other_user(
    client, buyer_headers, test_list, test_list_item, test_person, async_session
):
    test_list.visibility = ListVisibility.private
    test_list.user_id = 99999
    await async_session.commit()
    person = (await client.get(f"{BASE}/people/{test_person.id}", headers=buyer_headers)).json()
    assert person["wishlist"] == []


@pytest.mark.asyncio
async def test_catalog_status_uses_visible_phases_and_writes_through(
    client, buyer_headers, test_occasion, test_person, test_gift, async_session
):
    gift_path = f"/api/v1/gifts/{test_gift.id}"

    async def place(event):
        response = await client.put(
            f"{BASE}/occurrences/{event['id']}/people/{test_person.id}",
            headers=buyer_headers, json={},
        )
        envelope = response.json()["envelopes"][0]
        response = await client.post(
            f"{BASE}/envelopes/{envelope['id']}/gifts",
            headers=buyer_headers, json={"gift_id": test_gift.id},
        )
        assert response.status_code == 201, response.text
        return response.json()["placement_id"]

    assert (await client.get(gift_path, headers=buyer_headers)).json()["status"] == "idea"
    current = await occurrence(client, buyer_headers, test_occasion.id)
    placement = await place(current)
    result = (await client.get(gift_path, headers=buyer_headers)).json()
    assert result["status"] == "selected"
    assert [event["id"] for event in result["status_holidays"]] == [current["id"]]
    await async_session.refresh(test_gift)
    assert test_gift.status.value == "idea"  # The initial disagreement heals on read.

    for status, expected_phase in [("purchased", "bought"), ("received", "in_hand"), ("selected", "considering")]:
        result = await client.patch(gift_path, headers=buyer_headers, json={"status": status})
        assert result.status_code == 200, result.text
        plan = (await client.get(f"{BASE}/occurrences/{current['id']}", headers=buyer_headers)).json()
        assert plan["envelopes"][0]["gifts"][0]["phase"] == expected_phase

    for phase, expected in [("wrapped", "received"), ("given", "received"), ("bought", "purchased")]:
        changed = await client.patch(f"{BASE}/gifts/{placement}", headers=buyer_headers, json={"phase": phase})
        assert changed.status_code == 200, changed.text
        await async_session.refresh(test_gift)
        assert test_gift.status.value == expected
        assert (await client.get(gift_path, headers=buyer_headers)).json()["status"] == expected

    following = await occurrence(client, buyer_headers, test_occasion.id, "2027-12-25")
    await place(following)
    result = (await client.get(gift_path, headers=buyer_headers)).json()
    assert result["status"] == "purchased"
    assert [event["id"] for event in result["status_holidays"]] == [current["id"], following["id"]]
    refused = await client.patch(gift_path, headers=buyer_headers, json={"status": "received"})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["message"] == "Set this in each holiday"
    assert (await client.get(gift_path, headers=buyer_headers)).json() == result
    selected = await client.get("/api/v1/gifts?statuses=selected", headers=buyer_headers)
    purchased = await client.get("/api/v1/gifts?statuses=purchased", headers=buyer_headers)
    assert selected.status_code == purchased.status_code == 200
    assert test_gift.id not in {gift["id"] for gift in selected.json()["items"]}
    assert test_gift.id in {gift["id"] for gift in purchased.json()["items"]}


@pytest.mark.asyncio
async def test_event_warnings_count_only_visible_envelopes_and_gifts(
    client, buyer_headers, test_occasion, test_person, test_gift, async_session
):
    from sqlalchemy import select

    from app.models.person import Person
    from app.models.person_binding import PersonBinding

    own = await async_session.scalar(select(PersonBinding.person_id))
    second = Person(display_name="Synthetic second recipient")
    async_session.add(second)
    await async_session.commit()
    current = await occurrence(client, buyer_headers, test_occasion.id)
    path = f"{BASE}/occurrences/{current['id']}"
    for person, allowance in [(own, "999.00"), (test_person.id, "90.00"), (second.id, "80.00")]:
        result = await client.put(
            f"{path}/people/{person}", headers=buyer_headers, json={"money_allowance": allowance}
        )
        assert result.status_code == 200, result.text
    plan = result.json()
    assert plan["allocated"] == "170.00"
    assert plan["allowance_over_budget"] == "70.00"
    assert plan["people_without_bought_gifts"] == 2
    envelope = next(e for e in plan["envelopes"] if e["person_id"] == test_person.id)
    placement = await client.post(
        f"{BASE}/envelopes/{envelope['id']}/gifts", headers=buyer_headers,
        json={"gift_id": test_gift.id, "quantity": 3},
    )
    assert placement.status_code == 201, placement.text
    plan = (await client.get(path, headers=buyer_headers)).json()
    assert (plan["gifts_not_given"], plan["people_without_bought_gifts"]) == (3, 2)
    await client.patch(
        f"{BASE}/gifts/{placement.json()['placement_id']}", headers=buyer_headers,
        json={"phase": "wrapped"},
    )
    closed = (await client.patch(path, headers=buyer_headers, json={"closed": True})).json()
    assert closed["closed"]
    assert (closed["gifts_not_given"], closed["people_without_bought_gifts"]) == (3, 1)


@pytest.mark.asyncio
async def test_gift_sheet_places_gift_and_hides_it_from_recipient(
    client, async_session, buyer_headers, auth_service, test_person, test_occasion
):
    from app.models.person_binding import PersonBinding
    from app.models.user import User

    viewer = User(email="synthetic-recipient@example.test", password_hash="unused")
    async_session.add(viewer)
    await async_session.flush()
    async_session.add(PersonBinding(user_id=viewer.id, person_id=test_person.id, verified=True))
    await async_session.commit()
    viewer_token = auth_service.create_access_token(user_id=viewer.id)
    recipient_headers = {"Authorization": f"Bearer {viewer_token}"}

    event = await occurrence(client, buyer_headers, test_occasion.id)
    created = await client.post("/api/v1/gifts", headers=buyer_headers, json={
        "name": "Crayola light-up tracing pad",
        "url": "https://example.test/tracing-pad",
        "person_ids": [test_person.id],
        "occurrence_id": event["id"],
        "price": "24.99",
        "status": "purchased",
    })
    assert created.status_code == 201, created.text
    gift = created.json()
    assert gift["status"] == "purchased"
    assert gift["status_holidays"][0]["id"] == event["id"]
    path = f"{BASE}/occurrences/{event['id']}/closet"
    buyer_shelves = (await client.get(path, headers=buyer_headers)).json()["shelves"]
    buyer_shelf = next(shelf for shelf in buyer_shelves if shelf["person_id"] == test_person.id)
    assert buyer_shelf["gifts"][0]["id"] in gift["holiday_placement_ids"]
    assert buyer_shelf["gifts"][0]["state"] == "bought"
    recipient_shelves = (await client.get(path, headers=recipient_headers)).json()["shelves"]
    recipient_shelf = next(shelf for shelf in recipient_shelves if shelf["person_id"] == test_person.id)
    assert recipient_shelf["is_own"]
    assert recipient_shelf["gifts"] == []
    assert (await client.get(f"/api/v1/gifts/{gift['id']}", headers=recipient_headers)).status_code == 404
    assert (await client.patch(
        f"/api/v1/gifts/{gift['id']}", headers=recipient_headers, json={"notes": "Example"}
    )).status_code == 404


@pytest.mark.asyncio
async def test_gift_sheet_moves_an_open_holiday_idea_and_saves_details(
    client, buyer_headers, test_person, test_occasion
):
    first = await occurrence(client, buyer_headers, test_occasion.id)
    second = await occurrence(client, buyer_headers, test_occasion.id, "2027-12-25")
    created = await client.post("/api/v1/gifts", headers=buyer_headers, json={
        "name": "Wooden jigsaw",
        "person_ids": [test_person.id],
        "occurrence_id": first["id"],
        "status": "idea",
    })
    assert created.status_code == 201, created.text
    gift = created.json()
    assert gift["status"] == "idea"
    assert gift["holiday_can_move"]
    filtered = await client.get("/api/v1/gifts?statuses=idea", headers=buyer_headers)
    assert gift["id"] in [item["id"] for item in filtered.json()["items"]]
    path = f"/api/v1/gifts/{gift['id']}"
    moved = await client.patch(path, headers=buyer_headers, json={
        "occurrence_id": second["id"], "status": "selected",
        "notes": "Top shelf", "purchaser_id": test_person.id,
    })
    assert moved.status_code == 200, moved.text
    data = moved.json()
    assert [holiday["id"] for holiday in data["status_holidays"]] == [second["id"]]
    assert data["holiday_placement_ids"] == gift["holiday_placement_ids"]
    assert data["status"] == "selected"
    closet = (await client.get(f"{BASE}/occurrences/{second['id']}/closet", headers=buyer_headers)).json()
    shelf = next(shelf for shelf in closet["shelves"] if shelf["person_id"] == test_person.id)
    assert shelf["gifts"][0]["state"] == "to_buy"
    assert data["notes"] == "Top shelf"
    assert data["purchaser_id"] == test_person.id
    cleared = await client.patch(path, headers=buyer_headers, json={"notes": None, "purchaser_id": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["purchaser_id"] is None
    assert cleared.json()["notes"] is None


@pytest.mark.asyncio
async def test_gift_sheet_does_not_create_a_gift_when_holiday_is_closed(
    client, buyer_headers, test_person, test_occasion
):
    event = await occurrence(client, buyer_headers, test_occasion.id)
    await client.patch(f"{BASE}/occurrences/{event['id']}", headers=buyer_headers, json={"closed": True})
    name = "Invented closed-holiday gift"
    response = await client.post("/api/v1/gifts", headers=buyer_headers, json={
        "name": name, "person_ids": [test_person.id], "occurrence_id": event["id"],
    })
    assert response.status_code == 409, response.text
    catalog = await client.get("/api/v1/gifts", headers=buyer_headers)
    assert name not in [row["name"] for row in catalog.json()["items"]]

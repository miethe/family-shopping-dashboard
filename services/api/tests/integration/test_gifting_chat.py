from datetime import date

import pytest
from sqlalchemy import select

from app.models.group import Group, PersonGroup
from app.models.occurrence import Occurrence, OccurrenceGift
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User
from tests.integration.test_roll_call import BASE, event_with_people, plan_gift, read

CHAT = f"{BASE}/chat"
ACTIONS = f"{BASE}/actions"
EVENT_DATE = date(2026, 12, 25)


async def talk(client, headers, message="", **fields):
    response = await client.post(
        f"{CHAT}/message", headers=headers, json={"message": message, **fields}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def choose(client, headers, turn, **selection):
    return await talk(
        client, headers, continuation=turn["followup"]["continuation"], selection=selection
    )


async def confirm(client, headers, preview):
    body = {key: preview[key] for key in ("request_id", "action", "preview_token")}
    response = await client.post(f"{ACTIONS}/confirm", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_chat_matches_overlapping_groups_without_offering_to_create_a_person(
    client, buyer_headers, async_session, test_occasion, test_user
):
    own_id = await async_session.scalar(
        select(PersonBinding.person_id).where(PersonBinding.user_id == test_user.id)
    )
    alder = Person(display_name="Synthetic Alder")
    birch = Person(display_name="Synthetic Birch")
    candidate = Person(display_name="Second Team Fan")
    alias_candidate = Person(display_name="Synthetic Cedar")
    distractor = Person(display_name="Legacy Team Fan")
    event, _ = await event_with_people(
        async_session, test_occasion.id, EVENT_DATE, [(alder, 3), (birch, None)]
    )
    legacy = Group(name="Legacy Team")
    legacy_alias = Group(name="The Studio Teams")
    async_session.add_all([legacy, candidate, legacy_alias, alias_candidate, distractor])
    await async_session.flush()
    async_session.add_all(
        [
            PersonGroup(group_id=legacy.id, person_id=candidate.id),
            PersonGroup(group_id=legacy_alias.id, person_id=alias_candidate.id),
        ]
    )
    await async_session.commit()
    for name, members in (
        ("First Team", [alder.id, birch.id]),
        ("Second Team", [alder.id, birch.id, own_id]),
        ("Studio Team", [alder.id]),
        ("Studio Teams", [birch.id]),
        ("Viewer Only", [own_id]),
        ("Empty Team", []),
    ):
        result = await client.post(
            f"{BASE}/occurrences/{event.id}/groups",
            headers=buyer_headers,
            json={"name": name, "shape": "per_person", "member_ids": members},
        )
        assert result.status_code == 201, result.text

    for name in ("First Team", "Second Team"):
        turn = await talk(client, buyer_headers, f"Plan 4 gifts for {name}", occurrence_id=event.id)
        assert turn["preview"] is None
        assert turn["followup"]["kind"] == "recipient"
        assert {option["selection"]["person_id"] for option in turn["followup"]["options"]} == {
            alder.id,
            birch.id,
        }
        review = await choose(client, buyer_headers, turn, person_id=birch.id)
        assert review["preview"]["action"] == {
            "type": "plan_recipient",
            "person_id": birch.id,
            "occurrence_id": event.id,
            "target": 4,
        }

    for name in ("Viewer Only", "Empty Team"):
        turn = await talk(client, buyer_headers, f"Plan 2 gifts for {name}", occurrence_id=event.id)
        assert turn["preview"] is None
        assert turn["followup"] is None
        assert "no eligible recipients" in turn["reply"].lower()

    legacy_turn = await talk(
        client, buyer_headers, "Plan 4 gifts for Legacy Team", occurrence_id=event.id
    )
    assert legacy_turn["preview"] is None
    assert legacy_turn["followup"]["kind"] == "recipient"
    assert [option["selection"] for option in legacy_turn["followup"]["options"]] == [
        {"person_id": candidate.id, "occurrence_id": None, "target": None, "create": None}
    ]

    for name, expected in (
        ("Studio Team", {alder.id}),
        ("Studio Teams", {birch.id}),
        ("The Studio Teams", {alias_candidate.id}),
        ("The Studio Team", {alder.id, birch.id, alias_candidate.id}),
    ):
        turn = await talk(client, buyer_headers, f"Plan 4 gifts for {name}", occurrence_id=event.id)
        assert turn["preview"] is None
        assert turn["followup"]["kind"] == "recipient"
        assert {
            option["selection"]["person_id"] for option in turn["followup"]["options"]
        } == expected


@pytest.mark.asyncio
async def test_chat_reviews_explicit_target_then_purchase_of_same_saved_idea(
    client, buyer_headers, async_session, test_occasion
):
    person = Person(display_name="Synthetic Alder")
    event, (envelope,) = await event_with_people(
        async_session, test_occasion.id, EVENT_DATE, [(person, None)]
    )
    assert envelope.planned is False
    gift = await plan_gift(async_session, envelope)
    placement = await async_session.scalar(
        select(OccurrenceGift).where(OccurrenceGift.gift_id == gift.id)
    )
    purchase = f"Bought {gift.name} for {person.display_name} for $18"
    for name in ("Alder", person.display_name):
        match = await talk(
            client,
            buyer_headers,
            purchase.replace(person.display_name, name),
            occurrence_id=event.id,
        )
        assert match["preview"] is None and match["followup"]["kind"] == "recipient"
        assert [option["selection"]["person_id"] for option in match["followup"]["options"]] == [
            person.id
        ]
    target = await choose(client, buyer_headers, match, person_id=person.id)
    assert target["preview"] is None
    assert target["followup"]["kind"] == "target"

    invalid = await talk(
        client, buyer_headers, "-1", continuation=target["followup"]["continuation"]
    )
    assert invalid["preview"] is None and invalid["followup"]["kind"] == "target"
    # An explicit zero is a real target. Previewing it changes neither the plan nor the idea.
    plan = await talk(client, buyer_headers, "0", continuation=target["followup"]["continuation"])
    assert plan["followup"] is None
    assert plan["preview"]["action"]["type"] == "plan_recipient"
    assert plan["preview"]["action"]["target"] == 0
    assert plan["preview"]["coverage"]["target_before"] is None
    assert "Continue with gift" in plan["reply"]
    continuation = dict(continuation=plan["gift_continuation"], occurrence_id=event.id)
    assert (await talk(client, buyer_headers, **continuation))["preview"] is None
    await async_session.refresh(envelope)
    await async_session.refresh(placement)
    assert envelope.count_allowance is None and placement.phase == "considering"

    assert (await confirm(client, buyer_headers, plan["preview"]))["type"] == "plan_recipient"
    review = await talk(client, buyer_headers, **continuation)
    assert review["followup"] is None
    assert review["preview"]["action"] == {
        "type": "mark_bought",
        "person_id": person.id,
        "occurrence_id": event.id,
        "placement_id": placement.id,
        "unit_price": "18.00",
    }
    resumed = await talk(
        client, buyer_headers, "0", continuation=target["followup"]["continuation"]
    )
    assert resumed["preview"]["action"]["type"] == "plan_recipient"
    await async_session.refresh(placement)
    assert placement.phase == "considering"
    assert (await confirm(client, buyer_headers, review["preview"]))["gift_id"] == gift.id
    await async_session.refresh(placement)
    assert placement.phase == "bought"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "verb, action_type", [("I bought", "record_purchase"), ("Save idea", "save_idea")]
)
async def test_chat_continues_gift_after_creating_recipient_in_empty_event(
    client, buyer_headers, async_session, test_occasion, auth_service, verb, action_type
):
    event = Occurrence(occasion_id=test_occasion.id, date=EVENT_DATE)
    other_event = Occurrence(occasion_id=test_occasion.id, date=date(2027, 12, 25))
    peer = User(email="other-chat-viewer@example.test", password_hash="unused")
    peer_person = Person(display_name="Synthetic Peer")
    async_session.add_all([event, other_event, peer, peer_person])
    await async_session.flush()
    async_session.add(PersonBinding(user_id=peer.id, person_id=peer_person.id, verified=True))
    await async_session.commit()
    peer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(peer.id)}"}

    empty = await talk(client, buyer_headers, "Who still needs gifts?", occurrence_id=event.id)
    assert "No gift targets are set" in empty["reply"]
    assert "Plan gifts for [name]" in empty["reply"]
    price = " for $18" if action_type == "record_purchase" else ""
    turn = await talk(
        client, buyer_headers, f"{verb} a puzzle for Synthetic Robin{price}", occurrence_id=event.id
    )
    assert turn["followup"]["kind"] == "create_recipient" and turn["preview"] is None
    target = await choose(client, buyer_headers, turn, create=True)
    assert target["followup"]["kind"] == "target" and target["preview"] is None
    plan = await choose(client, buyer_headers, target, target=2)
    assert plan["preview"]["action"]["type"] == "create_recipient"
    assert plan["preview"]["action"]["target"] == 2
    token = plan["gift_continuation"]

    assert (await talk(client, buyer_headers, continuation=token, occurrence_id=event.id))[
        "preview"
    ] is None
    receipt = await confirm(client, buyer_headers, plan["preview"])
    assert await async_session.scalar(select(OccurrenceGift.id)) is None
    assert (await talk(client, peer_headers, continuation=token, occurrence_id=event.id))[
        "preview"
    ] is None
    assert (await talk(client, buyer_headers, continuation=token, occurrence_id=other_event.id))[
        "preview"
    ] is None
    review = (await talk(client, buyer_headers, continuation=token, occurrence_id=event.id))[
        "preview"
    ]
    assert review["action"]["type"] == action_type
    assert review["action"]["person_id"] == receipt["person_id"]
    assert review["action"]["name"] == "a puzzle"
    assert review["action"]["unit_price"] == ("18.00" if price else None)
    assert await async_session.scalar(select(OccurrenceGift.id)) is None
    if action_type == "save_idea":
        undo = await client.post(
            f"{ACTIONS}/receipts/{receipt['receipt_id']}/undo", headers=buyer_headers
        )
        assert undo.status_code == 200, undo.text
        assert undo.json()["status"] == "undone"
        assert (await talk(client, buyer_headers, continuation=token, occurrence_id=event.id))[
            "preview"
        ] is None
        stale_confirm = await client.post(
            f"{ACTIONS}/confirm",
            headers=buyer_headers,
            json={key: review[key] for key in ("request_id", "action", "preview_token")},
        )
        assert stale_confirm.status_code in (404, 409), stale_confirm.text
        assert await async_session.scalar(select(OccurrenceGift.id)) is None
    else:
        gift_receipt = await confirm(client, buyer_headers, review)
        assert gift_receipt["type"] == action_type and gift_receipt["gift_id"] is not None


@pytest.mark.asyncio
async def test_chat_resolves_event_and_recipient_and_reviews_before_saving(
    client, buyer_headers, async_session, test_occasion, auth_service
):
    alder = Person(display_name="Synthetic Alder")
    other_alder = Person(display_name="Synthetic Alder")
    event, _ = await event_with_people(
        async_session, test_occasion.id, EVENT_DATE, [(alder, 3), (other_alder, 2)]
    )
    async_session.add(Occurrence(occasion_id=test_occasion.id, date=date(2027, 12, 25)))
    peer = User(email="chat-recipient@example.test", password_hash="unused")
    async_session.add(peer)
    await async_session.flush()
    async_session.add(PersonBinding(user_id=peer.id, person_id=alder.id, verified=True))
    await async_session.commit()
    peer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(peer.id)}"}

    gaps = await talk(client, buyer_headers, "Who still needs gifts?")
    assert gaps["followup"]["kind"] == "occurrence"
    assert (
        "Synthetic Alder"
        in (await choose(client, buyer_headers, gaps, occurrence_id=event.id))["reply"]
    )

    prompt = "Save idea Synthetic notebook for Synthetic Alder"
    turn = await talk(client, buyer_headers, prompt, occurrence_id=event.id)
    assert turn["followup"]["kind"] == "recipient"
    assert len({option["label"] for option in turn["followup"]["options"]}) == 2
    rejected = await choose(client, peer_headers, turn, person_id=alder.id)
    assert rejected["preview"] is None and rejected["followup"] is None
    assert (await choose(client, buyer_headers, turn, person_id=9999))["preview"] is None
    review = (await choose(client, buyer_headers, turn, person_id=alder.id))["preview"]
    assert review["action"]["type"] == "save_idea"

    context = f"{CHAT}/context?occurrence_id={event.id}"
    before = await read(client, context, peer_headers)
    assert await async_session.scalar(select(OccurrenceGift.id)) is None
    receipt = await confirm(client, buyer_headers, review)
    assert await confirm(client, buyer_headers, review) == receipt
    assert await read(client, context, peer_headers) == before
    undo = await client.post(
        f"{ACTIONS}/receipts/{receipt['receipt_id']}/undo", headers=buyer_headers
    )
    assert undo.status_code == 200, undo.text
    assert undo.json()["status"] == "undone"
    assert await async_session.scalar(select(OccurrenceGift.id)) is None


@pytest.mark.asyncio
async def test_chat_reviews_recipient_creation_and_budget(
    client, buyer_headers, async_session, test_occasion
):
    event = Occurrence(occasion_id=test_occasion.id, date=EVENT_DATE)
    async_session.add(event)
    await async_session.commit()
    turn = await talk(
        client, buyer_headers, "Add recipient Synthetic Birch", occurrence_id=event.id
    )
    assert turn["followup"]["kind"] == "create_recipient" and turn["preview"] is None
    target = await choose(client, buyer_headers, turn, create=True)
    assert target["followup"]["kind"] == "target" and target["preview"] is None
    creation = await choose(client, buyer_headers, target, target=2)
    assert creation["preview"]["action"]["type"] == "create_recipient"
    assert creation["preview"]["action"]["target"] == 2
    assert (
        await async_session.scalar(
            select(Person.id).where(Person.display_name == "Synthetic Birch")
        )
        is None
    )
    created = await confirm(client, buyer_headers, creation["preview"])

    budget = await talk(
        client, buyer_headers, "Set budget for Synthetic Birch to $25", occurrence_id=event.id
    )
    assert budget["preview"]["action"] == {
        "type": "set_budget",
        "occurrence_id": event.id,
        "person_id": created["person_id"],
        "amount": "25.00",
    }
    assert budget["preview"]["budget_before"] is None
    await confirm(client, buyer_headers, budget["preview"])
    context = await read(client, f"{CHAT}/context?occurrence_id={event.id}", buyer_headers)
    assert context["people"][0]["explicit_target"] == 2
    assert float(context["people"][0]["budget"]) == 25

"""Reviewed event, group and interests operations, using only synthetic records."""

from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from app.core.config import settings
from app.models.gifting_action import GiftingActionReceipt
from app.models.occasion import Occasion
from app.models.occurrence import (
    Occurrence,
    OccurrenceGroup,
    OccurrenceGroupMember,
    RecipientEnvelope,
)
from app.models.person import Person
from tests.integration import test_gifting_actions
from tests.integration.test_gifting_actions import (
    BASE,
    confirm,
    confirmation,
    preview,
    undo,
)

scene = test_gifting_actions.scene

pytestmark = pytest.mark.asyncio


def intake(scene, kind):
    if kind == "create_event":
        action = {"type": kind, "name": "Synthetic solstice", "date": "2027-12-21"}
    else:
        action = {
            "type": kind,
            "occurrence_id": scene["occurrence_id"],
            "person_id": scene["person_id"],
        }
        action.update(
            {"group_name": "Synthetic teachers"}
            if kind == "add_to_group"
            else {"interests": [" puzzles ", "PUZZLES", "tea"]}
        )
    return {"request_id": str(uuid4()), "action": action}


async def intake_counts(session):
    return tuple(
        [
            await session.scalar(select(func.count()).select_from(model))
            for model in (
                Occurrence,
                Occasion,
                OccurrenceGroup,
                OccurrenceGroupMember,
                GiftingActionReceipt,
            )
        ]
    )


@pytest.mark.parametrize("kind", ["create_event", "add_to_group", "add_interests"])
async def test_intake_preview_confirm_replay_changed_body_undo(client, scene, async_session, kind):
    payload = intake(scene, kind)
    before = await intake_counts(async_session)
    review = await preview(client, scene, payload)
    assert await intake_counts(async_session) == before
    assert (await async_session.get(Person, scene["person_id"])).interests is None
    if kind == "create_event":
        assert (review["occurrence_name"], review["occurrence_date"]) == (
            "Synthetic solstice",
            "2027-12-21",
        )
    elif kind == "add_to_group":
        assert review["group_is_new"] is True
    else:
        assert review["interests_added"] == ["puzzles", "tea"]
    body = confirmation(review)
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert (await confirm(client, scene, body)).json() == receipt
    changed = {**body, "action": {**body["action"]}}
    field = {"create_event": "name", "add_to_group": "group_name", "add_interests": "interests"}[
        kind
    ]
    changed["action"][field] = ["chess"] if kind == "add_interests" else "Synthetic changed"
    assert (await confirm(client, scene, changed)).status_code == 409
    assert (await undo(client, scene, receipt)).status_code == 200
    assert (await undo(client, scene, receipt)).json()["status"] == "undone"
    assert (await confirm(client, scene, body)).json()["status"] == "undone"
    after = await intake_counts(async_session)
    assert after[:-1] == before[:-1]
    await async_session.refresh(await async_session.get(Person, scene["person_id"]))
    assert (await async_session.get(Person, scene["person_id"])).interests is None


@pytest.mark.parametrize("kind", ["create_event", "add_to_group", "add_interests"])
async def test_intake_requires_binding_and_signed_fresh_preview(client, scene, async_session, kind):
    payload = intake(scene, kind)
    assert (
        await client.post(f"{BASE}/preview", headers=scene["unbound"], json=payload)
    ).status_code == 404
    review = await preview(client, scene, payload)
    body = confirmation(review)
    body["preview_token"] = "1." + "0" * 64
    assert (await confirm(client, scene, body)).status_code == 409
    body = confirmation(review)
    assert (
        await client.post(f"{BASE}/confirm", headers=scene["peer"], json=body)
    ).status_code == 409
    if kind == "create_event":
        assert (await confirm(client, scene, confirmation(review))).status_code == 200
    else:
        await async_session.execute(
            update(Occurrence).where(Occurrence.id == scene["occurrence_id"]).values(closed=True)
        )
        await async_session.commit()
        assert (await confirm(client, scene, confirmation(review))).status_code == 409
        assert (
            await client.post(f"{BASE}/preview", headers=scene["buyer"], json=payload)
        ).status_code == 409


async def test_event_duplicate_is_case_insensitive_and_undo_refuses_edits(
    client, scene, async_session
):
    body = confirmation(await preview(client, scene, intake(scene, "create_event")))
    receipt = (await confirm(client, scene, body)).json()
    again = intake(scene, "create_event")
    again["action"]["name"] = "  SYNTHETIC SOLSTICE "
    result = await client.post(f"{BASE}/preview", headers=scene["buyer"], json=again)
    assert result.status_code == 409 and "name and date" in result.text
    await async_session.execute(
        update(Occurrence)
        .where(Occurrence.id == receipt["occurrence_id"])
        .values(date=date(2028, 12, 21))
    )
    await async_session.commit()
    assert (await undo(client, scene, receipt)).status_code == 409


@pytest.mark.parametrize("dependent", ["envelope", "group"])
async def test_event_undo_refuses_dependents_without_details(
    client, scene, async_session, dependent
):
    receipt = (
        await confirm(
            client, scene, confirmation(await preview(client, scene, intake(scene, "create_event")))
        )
    ).json()
    event_id = receipt["occurrence_id"]
    if dependent == "envelope":
        async_session.add(
            RecipientEnvelope(occurrence_id=event_id, person_id=scene["buyer_person_id"])
        )
    else:
        async_session.add(
            OccurrenceGroup(
                occurrence_id=event_id,
                name="Synthetic concealed label",
                name_key="synthetic concealed label",
                shape="per_person",
            )
        )
    await async_session.commit()
    result = await undo(client, scene, receipt)
    assert result.status_code == 409
    assert "concealed" not in result.text and "envelope" not in result.text


async def test_group_existing_duplicate_and_edited_group_survives_undo(
    client, scene, async_session
):
    payload = intake(scene, "add_to_group")
    body = confirmation(await preview(client, scene, payload))
    receipt = (await confirm(client, scene, body)).json()
    duplicate = await client.post(
        f"{BASE}/preview", headers=scene["buyer"], json=intake(scene, "add_to_group")
    )
    assert duplicate.status_code == 409 and "already in" in duplicate.text
    group = await async_session.scalar(select(OccurrenceGroup))
    await async_session.execute(
        update(OccurrenceGroup).where(OccurrenceGroup.id == group.id).values(shape="exchange")
    )
    await async_session.commit()
    assert (await undo(client, scene, receipt)).status_code == 200
    assert await async_session.scalar(select(func.count()).select_from(OccurrenceGroup)) == 1
    payload["request_id"] = str(uuid4())
    payload["action"]["group_name"] = "SYNTHETIC TEACHERS"
    review = await preview(client, scene, payload)
    assert review["group_is_new"] is False
    receipt = (await confirm(client, scene, confirmation(review))).json()
    assert (await undo(client, scene, receipt)).status_code == 200
    assert await async_session.scalar(select(func.count()).select_from(OccurrenceGroup)) == 1


async def test_group_member_edit_refuses_undo(client, scene, async_session):
    receipt = (
        await confirm(
            client, scene, confirmation(await preview(client, scene, intake(scene, "add_to_group")))
        )
    ).json()
    await async_session.execute(update(OccurrenceGroupMember).values(updated_at=date(2040, 1, 1)))
    await async_session.commit()
    assert (await undo(client, scene, receipt)).status_code == 409


async def test_interests_append_preserves_existing_and_refuses_stale_or_edited_undo(
    client, scene, async_session
):
    person = await async_session.get(Person, scene["person_id"])
    person.interests = ["  Reading ", "TEA"]
    await async_session.commit()
    review = await preview(client, scene, intake(scene, "add_interests"))
    assert review["interests_added"] == ["puzzles"]
    person.interests = ["  Reading ", "TEA", "chess"]
    await async_session.commit()
    assert (await confirm(client, scene, confirmation(review))).status_code == 409
    review = await preview(client, scene, intake(scene, "add_interests"))
    receipt = (await confirm(client, scene, confirmation(review))).json()
    await async_session.refresh(person)
    assert person.interests == ["  Reading ", "TEA", "chess", "puzzles"]
    person.interests = [*person.interests, "trains"]
    await async_session.commit()
    assert (await undo(client, scene, receipt)).status_code == 409


async def test_interests_family_record_mode_refuses_before_write(
    client, scene, async_session, monkeypatch
):
    payload = intake(scene, "add_interests")
    review = await preview(client, scene, payload)
    monkeypatch.setattr(settings, "FAMILY_RECORD_INTERESTS_ENABLED", True)
    for route, body in (("preview", payload), ("confirm", confirmation(review))):
        result = await client.post(f"{BASE}/{route}", headers=scene["buyer"], json=body)
        assert result.status_code == 409 and "profile" in result.text
    assert (await async_session.get(Person, scene["person_id"])).interests is None


@pytest.mark.parametrize("kind", ["add_to_group", "add_interests"])
async def test_intake_own_recipient_does_not_expose_hidden_gifts(client, scene, kind):
    payload = intake(scene, kind)
    before = await client.post(f"{BASE}/preview", headers=scene["recipient"], json=payload)
    assert before.status_code == 404 and "Recipient not found" in before.text
    # A visible operation on another recipient never reports gift counts.
    review = await preview(client, scene, payload)
    assert all(
        value == 0
        for key, value in review["coverage"].items()
        if key not in {"target", "target_before"}
    )


async def test_chat_event_without_selection_and_ambiguous_recipient(client, scene, async_session):
    async def talk(text, **fields):
        response = await client.post(
            "/api/v1/gifting/chat/message", headers=scene["buyer"], json={"message": text, **fields}
        )
        assert response.status_code == 200, response.text
        return response.json()

    review = await talk("Add event Synthetic Santa on December 20")
    assert review["preview"]["action"]["type"] == "create_event"
    assert review["preview"]["occurrence_date"].endswith("-12-20")
    for phrase, kind in (
        ("Put Synthetic recipient in Teachers", "add_to_group"),
        ("Synthetic recipient likes puzzles and tea", "add_interests"),
    ):
        response = await talk(phrase, occurrence_id=scene["occurrence_id"])
        assert response["preview"]["action"]["type"] == kind
    async_session.add(Person(display_name="Synthetic recipient"))
    await async_session.commit()
    ambiguous = await talk(
        "Put Synthetic recipient in Teachers", occurrence_id=scene["occurrence_id"]
    )
    assert ambiguous["preview"] is None and ambiguous["followup"]["kind"] == "recipient"


@pytest.mark.parametrize("mode", ["included", "byo", "off"])
async def test_assistant_setting_keeps_signed_in_actions_available(
    client, scene, monkeypatch, mode
):
    import secrets

    from app.services.gifting_agent import credential_digest

    token = "cfa_" + secrets.token_urlsafe(32)
    challenge = await client.post(
        "/api/v1/gifting/chat/pair/start", json={"credential_digest": credential_digest(token)}
    )
    assert challenge.status_code == 201
    approval = await client.post(
        "/api/v1/gifting/chat/pair/approve",
        headers=scene["buyer"],
        json={"code": challenge.json()["code"]},
    )
    assert approval.status_code == 204
    monkeypatch.setattr(settings, "GIFTING_ASSISTANT", mode)
    chat = await client.post(
        "/api/v1/gifting/chat/message",
        headers=scene["buyer"],
        json={"message": "Who still needs gifts?"},
    )
    assert chat.status_code == (200 if mode == "included" else 403)
    payload = intake(scene, "create_event")
    await preview(client, scene, payload)  # Ordinary signed-in app actions always work.
    connector = {"Authorization": f"Bearer {token}"}
    for method, route, fields in (
        (client.get, "/api/v1/gifting/chat/context", {}),
        (client.post, f"{BASE}/preview", {"json": payload}),
    ):
        result = await method(route, headers=connector, **fields)
        assert result.status_code == (403 if mode == "off" else 200), result.text
    pairing = await client.post(
        "/api/v1/gifting/chat/pair/start",
        json={"credential_digest": credential_digest("cfa_" + secrets.token_urlsafe(32))},
    )
    assert pairing.status_code == (403 if mode == "off" else 201)
    assert (
        await client.get(
            f"/api/v1/gifting/occurrences/{scene['occurrence_id']}/roll-call",
            headers=scene["buyer"],
        )
    ).status_code == 200


async def test_group_keeps_legacy_members_and_refuses_existing_members(
    client, scene, async_session
):
    from app.models.group import Group, PersonGroup

    legacy = Group(name="Synthetic teachers")
    async_session.add(legacy)
    await async_session.flush()
    async_session.add(PersonGroup(group_id=legacy.id, person_id=scene["person_id"]))
    await async_session.commit()
    payload = intake(scene, "add_to_group")
    response = await client.post(f"{BASE}/preview", headers=scene["buyer"], json=payload)
    assert response.status_code == 409 and "already in" in response.text
    payload["action"]["person_id"] = scene["candidate_id"]
    receipt = (
        await confirm(client, scene, confirmation(await preview(client, scene, payload)))
    ).json()
    members = set(await async_session.scalars(select(OccurrenceGroupMember.person_id)))
    assert members == {scene["person_id"], scene["candidate_id"]}
    assert (await undo(client, scene, receipt)).status_code == 200
    assert set(await async_session.scalars(select(OccurrenceGroupMember.person_id))) == {
        scene["person_id"]
    }


async def test_interest_undo_preserves_prior_recipient_undo(client, scene):
    payload = {
        "request_id": str(uuid4()),
        "action": {
            "type": "create_recipient",
            "occurrence_id": scene["occurrence_id"],
            "name": "Synthetic sequence person",
            "target": 2,
        },
    }
    parent = (
        await confirm(client, scene, confirmation(await preview(client, scene, payload)))
    ).json()
    interests = intake(scene, "add_interests")
    interests["action"]["person_id"] = parent["person_id"]
    child = (
        await confirm(client, scene, confirmation(await preview(client, scene, interests)))
    ).json()
    assert (await undo(client, scene, parent)).status_code == 409
    assert (await undo(client, scene, child)).status_code == 200
    assert (await undo(client, scene, parent)).status_code == 200

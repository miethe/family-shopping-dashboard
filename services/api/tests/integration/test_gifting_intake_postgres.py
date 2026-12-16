"""The intake contract and name-creation races on migrated disposable PostgreSQL."""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models.occurrence import Occurrence, OccurrenceGroup
from tests.integration import test_gifting_actions
from tests.integration.test_gifting_actions import (  # noqa: F401
    confirm,
    confirmation,
    preview,
    undo,
)
from tests.integration.test_gifting_actions_postgres import (  # noqa: F401
    TRIAL_URL,
    async_engine,
    trial_database,
)
from tests.integration.test_gifting_intake import (  # noqa: F401
    intake,
    test_event_duplicate_is_case_insensitive_and_undo_refuses_edits,
    test_event_undo_refuses_dependents_without_details,
    test_group_existing_duplicate_and_edited_group_survives_undo,
    test_group_member_edit_refuses_undo,
    test_intake_preview_confirm_replay_changed_body_undo,
    test_intake_requires_binding_and_signed_fresh_preview,
    test_interests_append_preserves_existing_and_refuses_stale_or_edited_undo,
    test_interests_family_record_mode_refuses_before_write,
)

scene = test_gifting_actions.scene

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not TRIAL_URL, reason="Requires empty disposable PostgreSQL"),
]


@pytest.mark.parametrize("kind", ["create_event", "add_to_group"])
async def test_two_confirms_never_duplicate_event_or_group(client, scene, async_session, kind):
    first = confirmation(await preview(client, scene, intake(scene, kind)))
    second_payload = intake(scene, kind)
    second = confirmation(await preview(client, scene, second_payload))
    # Different request IDs and accounts exercise the name lock, not just the request lock.
    response = await client.post(
        "/api/v1/gifting/actions/preview", headers=scene["peer"], json=second_payload
    )
    assert response.status_code == 200, response.text
    second = confirmation(response.json())
    before = await async_session.scalar(select(func.count()).select_from(Occurrence))
    await async_session.rollback()
    async with asyncio.timeout(15):
        results = await asyncio.gather(
            confirm(client, scene, first),
            client.post("/api/v1/gifting/actions/confirm", headers=scene["peer"], json=second),
        )
    assert sorted(result.status_code for result in results) == [200, 409], [r.text for r in results]
    if kind == "create_event":
        assert (
            await async_session.scalar(select(func.count()).select_from(Occurrence)) == before + 1
        )
    else:
        assert await async_session.scalar(select(func.count()).select_from(OccurrenceGroup)) == 1


# SQLite versions rows by a one-second timestamp, so only PostgreSQL can prove this.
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

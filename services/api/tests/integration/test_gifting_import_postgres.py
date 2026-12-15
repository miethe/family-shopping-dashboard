"""Run the bulk import contract against a real migrated PostgreSQL database.

Opt in with TEST_GIFTING_ACTION_POSTGRES_URL (an empty scratch database, as for the action
tests). Each test gets a fresh database upgraded to head with Alembic, so locks, revisions
and constraints are the production ones. All names are synthetic.
"""

import asyncio

import pytest
from sqlalchemy import func, select

from app.models.gift import Gift
from app.models.person import Person
from tests.integration.test_gifting_actions_postgres import (  # noqa: F401  (fixtures)
    TRIAL_URL,
    async_engine,
    trial_database,
)
from tests.integration.test_gifting_import import (  # noqa: F401
    batch,
    body,
    counts,
    existing,
    gift,
    new,
    post,
    scene,
    test_a_closed_event_refuses_the_batch,
    test_a_failure_part_way_leaves_nothing_behind,
    test_a_legacy_group_name_keeps_its_current_members,
    test_a_user_without_a_verified_person_cannot_import,
    test_assigning_to_an_existing_event_group_only_adds_missing_members,
    test_confirm_writes_people_groups_plans_and_gifts,
    test_double_submit_replays_the_receipt_without_new_rows,
    test_imported_gifts_stay_hidden_from_the_recipient,
    test_input_limits,
    test_an_import_receipt_cannot_be_undone_through_the_action_api,
    test_preview_reports_the_batch_and_writes_nothing,
    test_problems_are_reported_in_preview_and_block_commit,
    test_reimport_skips_known_gifts_and_refuses_silent_duplicate_people,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not TRIAL_URL, reason="Requires an empty disposable PostgreSQL database"),
]


async def test_the_same_request_sent_twice_at_once_writes_one_batch(client, scene):
    payload = body(scene, batch(scene))
    first, second = await asyncio.gather(
        post(client, scene, "confirm", payload), post(client, scene, "confirm", payload)
    )
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert sorted([first.json()["replayed"], second.json()["replayed"]]) == [False, True]
    assert first.json()["receipt_id"] == second.json()["receipt_id"]
    async with scene["sessions"]() as session:
        assert await session.scalar(
            select(func.count()).select_from(Person).where(Person.display_name == "Synthetic Casey")
        ) == 1
        assert await session.scalar(select(func.count()).select_from(Gift)) == 6
    receipts = (await counts(scene["sessions"]))[-1]
    assert receipts == 1


async def test_two_different_batches_at_once_never_duplicate_a_person_or_gift(client, scene):
    rows = [new("a", "Synthetic Casey", [gift("frother", "bought")])]
    results = await asyncio.gather(
        post(client, scene, "confirm", body(scene, rows)),
        post(client, scene, "confirm", body(scene, rows)),
    )
    codes = sorted(result.status_code for result in results)
    assert codes[0] == 200 and codes[1] in (409, 422), [r.text for r in results]
    async with scene["sessions"]() as session:
        assert await session.scalar(
            select(func.count()).select_from(Person).where(Person.display_name == "Synthetic Casey")
        ) == 1
        assert await session.scalar(select(func.count()).select_from(Gift)) == 1

    # The loser can retry the same request and is told plainly what is now true.
    again = await post(client, scene, "confirm", body(scene, rows))
    assert again.status_code == 422 and "already exists" in again.json()["error"]["message"]

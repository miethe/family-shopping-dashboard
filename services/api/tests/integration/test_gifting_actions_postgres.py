"""Opt-in action concurrency checks using a fresh migrated database per test.

Point TEST_GIFTING_ACTION_POSTGRES_URL at an empty scratch database with a
test role allowed to create and drop its own temporary databases.
"""

import asyncio
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.gift_person import GiftPerson
from app.models import occurrence as occurrence_model
from app.models.occurrence import RecipientEnvelope
from app.models.person_binding import PersonBinding
from app.repositories.gift import GiftRepository
from app.repositories.gifting_action import GiftingActionRepository
from tests.integration import test_gifting_actions
from tests.integration.handle_checks import HANDLE, assert_uniform_handles
from tests.integration.test_gifting_actions import (
    GIFTING,
    confirm,
    confirmation,
    counts,
    preview,
    request,
    table_counts,
    undo,
)

scene = test_gifting_actions.scene

TRIAL_URL = os.environ.get("TEST_GIFTING_ACTION_POSTGRES_URL")
CF13 = "cf14_legacy_reveal_keeps"  # parent of the envelope migration
CF14 = "cf14_envelope_public_ids"
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not TRIAL_URL, reason="Requires an empty disposable PostgreSQL database"),
]


@pytest_asyncio.fixture
async def trial_database():
    assert TRIAL_URL and TRIAL_URL.startswith("postgresql+psycopg://")
    parent_url = make_url(TRIAL_URL)
    assert parent_url.database and "dbname" not in parent_url.query, (
        "Specify the scratch database in the URL path"
    )
    parent = create_async_engine(parent_url, hide_parameters=True, isolation_level="AUTOCOMMIT")
    # Generated locally and composed only of safe identifier characters.
    database = f"confetti_action_{uuid4().hex}"
    # Preserve the runner's DSN spelling, including unescaped Unix socket paths.
    location, separator, query = TRIAL_URL.partition("?")
    authority, _, _ = location.rpartition("/")
    trial_url = f"{authority}/{database}{separator}{query}"
    trial = create_async_engine(trial_url, hide_parameters=True)
    created = False
    try:
        async with parent.connect() as conn:
            assert not await conn.scalar(
                text("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
                    AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                    AND n.nspname NOT LIKE 'pg_%'
                )
            """)
            ), "Refusing to use a populated database"
            await conn.execute(text(f'CREATE DATABASE "{database}" TEMPLATE template0'))
            created = True
        async with trial.connect() as conn:
            assert await conn.scalar(text("SELECT current_database()")) == database
        yield trial, trial_url
    finally:
        try:
            await trial.dispose()
            if created:
                async with parent.connect() as conn:
                    await conn.execute(text(f'DROP DATABASE "{database}"'))
        finally:
            await parent.dispose()


def upgrade(database_url, revision, *, timeout=120):
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=Path(__file__).parents[2],
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        timeout=timeout,
    )


@pytest_asyncio.fixture
async def async_engine(trial_database):
    engine, database_url = trial_database
    result = upgrade(database_url, "head")
    assert result.returncode == 0, result.stderr
    yield engine


async def test_envelope_migration_times_out_and_can_be_retried(trial_database):
    engine, database_url = trial_database
    result = upgrade(database_url, CF13)
    assert result.returncode == 0, result.stderr

    async with engine.begin() as holder:
        await holder.execute(text("LOCK TABLE recipient_envelopes IN ACCESS SHARE MODE"))
        result = upgrade(database_url, CF14, timeout=10)
        assert result.returncode != 0
        assert "lock timeout" in result.stderr
        assert await holder.scalar(text("SELECT version_num FROM alembic_version")) == CF13
        assert not await holder.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_attribute
                WHERE attrelid = 'recipient_envelopes'::regclass AND attname = 'public_id'
            )
        """))

    result = upgrade(database_url, CF14)
    assert result.returncode == 0, result.stderr
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT version_num FROM alembic_version")) == CF14


async def test_envelope_migration_backfills_existing_rows_and_sets_default(trial_database):
    engine, database_url = trial_database
    result = upgrade(database_url, CF13)
    assert result.returncode == 0, result.stderr
    async with engine.begin() as conn:
        occasion_id = await conn.scalar(text("""
            INSERT INTO occasions (name, type, date)
            VALUES ('Synthetic occasion', 'holiday', '2026-12-24') RETURNING id
        """))
        occurrence_id = await conn.scalar(
            text("""
                INSERT INTO occurrences (occasion_id, date)
                VALUES (:id, '2026-12-24') RETURNING id
            """),
            {"id": occasion_id},
        )
        people = (await conn.scalars(text("""
            INSERT INTO persons (display_name)
            SELECT 'Synthetic legacy recipient ' || n FROM generate_series(1, 4) AS n
            RETURNING id
        """))).all()
        seeded = (await conn.execute(text("""
            INSERT INTO recipient_envelopes (occurrence_id, person_id, planned, count_allowance)
            SELECT :occurrence, id, true, id FROM persons WHERE id != :new_recipient
            RETURNING id, occurrence_id, person_id, planned, count_allowance
        """), {"occurrence": occurrence_id, "new_recipient": people[-1]})).all()
        assert len(seeded) == 3

    result = upgrade(database_url, CF14)
    assert result.returncode == 0, result.stderr
    async with engine.begin() as conn:
        rows = (await conn.execute(text("""
            SELECT id, occurrence_id, person_id, planned, count_allowance, public_id
            FROM recipient_envelopes
        """))).all()
        assert {row[:-1] for row in rows} == set(seeded)
        new_handle = await conn.scalar(text("""
            INSERT INTO recipient_envelopes (occurrence_id, person_id)
            VALUES (:occurrence, :person) RETURNING public_id
        """), {"occurrence": occurrence_id, "person": people[-1]})
    handles = [row.public_id for row in rows] + [new_handle]
    assert all(handle and HANDLE.fullmatch(handle) and handle[-1] in "AQgw" for handle in handles)
    assert len(set(handles)) == 4


async def wait_for_blocked_session(holder, waiting_backend):
    holder_pid = await holder.scalar(select(func.pg_backend_pid()))
    async with asyncio.timeout(10):
        waiting_pid = await waiting_backend
        assert waiting_pid != holder_pid
        while True:
            blockers = await holder.scalar(select(func.pg_blocking_pids(waiting_pid)))
            if holder_pid in blockers:
                return
            await asyncio.sleep(0.01)


async def test_concurrent_confirmations_and_revision_checked_undo(client, scene, async_session):
    purchase = request(scene, unit_price="8.00", quantity=2)
    body = confirmation(await preview(client, scene, purchase))
    first, retry = await asyncio.gather(confirm(client, scene, body), confirm(client, scene, body))
    assert first.status_code == retry.status_code == 200, (first.text, retry.text)
    receipt = first.json()
    assert receipt == retry.json()
    assert await table_counts(async_session) == (1, 1, 1, 1)

    action_url = f"{GIFTING}/gifts/{receipt['placement_id']}"
    for phase in ("wrapped", "bought"):
        edit = await client.patch(action_url, headers=scene["buyer"], json={"phase": phase})
        assert edit.status_code == 200, edit.text
    assert (await undo(client, scene, receipt)).status_code == 409

    new_action = request(scene, name="Synthetic framed print")
    body = confirmation(await preview(client, scene, new_action))
    other = confirmation(await preview(client, scene, {**new_action, "request_id": str(uuid4())}))
    attempts = await asyncio.gather(confirm(client, scene, body), confirm(client, scene, other))
    assert sorted(response.status_code for response in attempts) == [200, 409]
    second = next(response.json() for response in attempts if response.status_code == 200)
    one, two = await asyncio.gather(undo(client, scene, second), undo(client, scene, second))
    assert one.status_code == two.status_code == 200, (one.text, two.text)
    assert one.json() == two.json() == {**second, "status": "undone"}
    assert await table_counts(async_session) == (1, 1, 2, 1)


async def test_receipt_replay_and_undo_after_transient_lock_conflict(client, scene, async_session):
    body = confirmation(await preview(client, scene, request(scene)))
    committed = await confirm(client, scene, body)
    assert committed.status_code == 200, committed.text
    receipt = committed.json()

    # Hold the exact row that replay and Undo acquire with NOWAIT.
    await async_session.execute(
        select(RecipientEnvelope.id)
        .where(RecipientEnvelope.id == scene["envelope_id"])
        .with_for_update()
    )
    async with asyncio.timeout(10):
        for response in (await confirm(client, scene, body), await undo(client, scene, receipt)):
            assert response.status_code == 409, response.text
            assert response.json()["error"]["code"] == "GIFTING_ACTION_RETRYABLE"
    await async_session.rollback()

    replay = await confirm(client, scene, body)
    assert replay.status_code == 200, replay.text
    assert replay.json() == receipt
    assert await table_counts(async_session) == (1, 1, 1, 1)
    undone = await undo(client, scene, receipt)
    assert undone.status_code == 200, undone.text
    assert undone.json() == {**receipt, "status": "undone"}
    assert await table_counts(async_session) == (0, 0, 1, 0)


async def test_recipient_detach_commits_before_waiting_undo(
    client, scene, async_session, monkeypatch
):
    body = confirmation(await preview(client, scene, request(scene, quantity=2)))
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    receipt = result.json()
    detach_before_commit = asyncio.Event()
    undo_backend = asyncio.get_running_loop().create_future()
    gift_locked = asyncio.Event()
    normal_detach = GiftRepository.detach_person
    normal_lock = GiftingActionRepository.lock_gift

    async def observe_undo_gift_lock(repo, gift_id):
        undo_backend.set_result(await repo.session.scalar(select(func.pg_backend_pid())))
        gift = await normal_lock(repo, gift_id)
        gift_locked.set()
        return gift

    async def pause_detach_before_commit(repo, gift_id, person_id):
        commit = repo.session.commit

        async def commit_after_undo_waits():
            detach_before_commit.set()
            await wait_for_blocked_session(repo.session, undo_backend)
            # Undo must wait on the gift before inspecting the relationship's revision.
            assert not gift_locked.is_set()
            await commit()

        with monkeypatch.context() as patch:
            patch.setattr(repo.session, "commit", commit_after_undo_waits)
            return await normal_detach(repo, gift_id, person_id)

    monkeypatch.setattr(GiftRepository, "detach_person", pause_detach_before_commit)
    monkeypatch.setattr(GiftingActionRepository, "lock_gift", observe_undo_gift_lock)

    async def undo_after_detach():
        await asyncio.wait_for(detach_before_commit.wait(), timeout=10)
        return await undo(client, scene, receipt)

    async with asyncio.timeout(15):
        async with asyncio.TaskGroup() as requests:
            detach_request = requests.create_task(
                client.delete(
                    f"/api/v1/gifts/{receipt['gift_id']}/people/{scene['person_id']}",
                    headers=scene["buyer"],
                )
            )
            undo_request = requests.create_task(undo_after_detach())

    detach_response = detach_request.result()
    undo_response = undo_request.result()
    assert detach_response.status_code == 200, detach_response.text
    assert detach_response.json() == []
    assert undo_response.status_code == 409, undo_response.text
    assert await async_session.scalar(select(func.count()).select_from(GiftPerson)) == 0
    assert await table_counts(async_session) == (1, 1, 1, 1)
    assert await counts(client, scene) == (2, 0, 0)


async def test_binding_downgrade_commits_before_waiting_confirm(
    client, scene, async_session, monkeypatch
):
    body = confirmation(await preview(client, scene, request(scene)))
    waiting_backend = asyncio.get_running_loop().create_future()
    require_binding = GiftingActionRepository.require_verified_binding

    async def observe_binding_lock(repo, actor_id, *, lock):
        if lock:
            waiting_backend.set_result(await repo.session.scalar(select(func.pg_backend_pid())))
        return await require_binding(repo, actor_id, lock=lock)

    monkeypatch.setattr(GiftingActionRepository, "require_verified_binding", observe_binding_lock)
    await async_session.execute(
        update(PersonBinding)
        .where(PersonBinding.user_id == scene["buyer_id"])
        .values(verified=False)
    )
    async with asyncio.timeout(15):
        async with asyncio.TaskGroup() as requests:
            confirmation_request = requests.create_task(confirm(client, scene, body))
            try:
                await wait_for_blocked_session(async_session, waiting_backend)
                await async_session.commit()
            finally:
                await async_session.rollback()

    response = confirmation_request.result()
    assert response.status_code == 404, response.text
    assert await table_counts(async_session) == (0, 0, 0, 0)


def migration_module():
    path = Path(__file__).parents[2] / "alembic" / "versions" / "cf14_envelope_public_ids.py"
    spec = importlib.util.spec_from_file_location("cf14_envelope_public_ids", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_database_default_backfill_and_orm_handles_share_one_distribution(async_engine):
    async with async_engine.connect() as conn:
        installed_default = await conn.scalar(text("""
            SELECT pg_get_expr(d.adbin, d.adrelid)
            FROM pg_attrdef d
            JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
            WHERE d.adrelid = 'recipient_envelopes'::regclass AND a.attname = 'public_id'
        """))
        assert installed_default and "gen_random_uuid" in installed_default
        sample = "SELECT {} FROM generate_series(1, 3000)"
        database_default = (await conn.scalars(text(sample.format(installed_default)))).all()
        backfill = (await conn.scalars(text(sample.format(migration_module().PG_PUBLIC_ID)))).all()
    orm = [occurrence_model.envelope_public_id_factory(None) for _ in range(3000)]
    for source, handles in (("database default", database_default), ("backfill", backfill), ("orm", orm)):
        assert_uniform_handles(handles, source)

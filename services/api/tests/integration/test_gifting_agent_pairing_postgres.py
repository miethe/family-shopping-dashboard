"""Pairing races against the same migrated PostgreSQL schema used by the API."""

import asyncio

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.person_binding import PersonBinding
from app.repositories.gifting_agent import GiftingAgentRepository
from app.services.gifting_agent import GiftingAgentService
from tests.integration import test_gifting_actions_postgres
from tests.integration.test_gifting_actions_postgres import TRIAL_URL, wait_for_blocked_session
from tests.integration.test_gifting_agent_pairing import (
    CONTEXT,
    agent_token,
    approve_pair,
    bearer,
    start_pair,
)

async_engine = test_gifting_actions_postgres.async_engine
trial_database = test_gifting_actions_postgres.trial_database
scene = test_gifting_actions_postgres.scene

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not TRIAL_URL, reason="Requires an empty disposable PostgreSQL database"),
]


async def test_binding_deletion_withdraws_approval_that_wins_the_lock(client, scene, async_engine):
    token = agent_token("A")
    code = await start_pair(client, token)
    user_id, person_id = scene["buyer_id"], scene["buyer_person_id"]
    sessions = async_sessionmaker(async_engine)
    waiting_pid = asyncio.get_running_loop().create_future()

    async def withdraw():
        async with sessions() as waiting:
            waiting_pid.set_result(await waiting.scalar(select(func.pg_backend_pid())))
            await waiting.execute(delete(PersonBinding).where(PersonBinding.user_id == user_id))
            waiting.add(PersonBinding(user_id=user_id, person_id=person_id, verified=True))
            await waiting.commit()

    async with asyncio.TaskGroup() as tasks:
        async with sessions() as holder:
            repo = GiftingAgentRepository(holder)
            binding = repo.verified_binding(user_id).with_for_update(read=True)
            assert await holder.scalar(binding) == person_id
            tasks.create_task(withdraw())
            await wait_for_blocked_session(holder, waiting_pid)
            await GiftingAgentService(holder).approve(code, user_id)

    assert (await client.get(CONTEXT, headers=bearer(token))).status_code == 401
    await start_pair(client, token, status=409)
    fresh = agent_token("B")
    await approve_pair(client, scene["buyer"], fresh)
    assert (await client.get(CONTEXT, headers=bearer(fresh))).status_code == 200


async def test_pairing_lookup_rechecks_after_binding_change(client, scene, async_engine):
    token = agent_token("A")
    await approve_pair(client, scene["buyer"], token)
    user_id, replacement_id = scene["buyer_id"], scene["candidate_id"]
    sessions = async_sessionmaker(async_engine)
    waiting_pid = asyncio.get_running_loop().create_future()

    async def check_viewer():
        async with sessions() as waiting:
            waiting_pid.set_result(await waiting.scalar(select(func.pg_backend_pid())))
            return await GiftingAgentService(waiting).viewer(token)

    async with asyncio.TaskGroup() as tasks:
        async with sessions() as holder:
            await holder.execute(
                update(PersonBinding)
                .where(PersonBinding.user_id == user_id)
                .values(person_id=replacement_id)
            )
            lookup = tasks.create_task(check_viewer())
            await wait_for_blocked_session(holder, waiting_pid)
            await holder.commit()

    assert lookup.result() is None
    assert (await client.get(CONTEXT, headers=bearer(token))).status_code == 401

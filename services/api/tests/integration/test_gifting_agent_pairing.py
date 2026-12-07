"""Exercise pairing and binding changes through the public API with synthetic accounts."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import update

from app.core.config import settings
from app.models.gifting_agent import GiftingAgentPairing
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User
from app.services.gifting_agent import credential_digest

PAIR = "/api/v1/gifting/chat/pair"
CONTEXT = "/api/v1/gifting/chat/context"


def agent_token(char):
    return "cfa_" + char * 43


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def start_pair(client, token, *, status=201):
    response = await client.post(
        f"{PAIR}/start", json={"credential_digest": credential_digest(token)}
    )
    assert response.status_code == status, response.text
    return response.json().get("code")


async def approve_pair(client, owner, token):
    code = await start_pair(client, token)
    response = await client.post(f"{PAIR}/approve", headers=owner, json={"code": code})
    assert response.status_code == 204, response.text


def install_binding_withdrawal(connection):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parents[2] / "alembic"))
    migration = ScriptDirectory.from_config(config).get_revision("cf13_revoke_changed_pairings")
    with Operations.context(MigrationContext.configure(connection)):
        migration.module.upgrade()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["unbind", "deverify", "move"])
async def test_binding_change_permanently_withdraws_pairing(
    change, client, async_session, test_user, test_person, auth_service, monkeypatch
):
    user_id, person_id = test_user.id, test_person.id
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", user_id)
    owner = bearer(auth_service.create_access_token(user_id))
    bindings = "/api/v1/person-bindings"
    binding_url = f"{bindings}/{person_id}"
    binding_data = {"user_id": user_id}
    assert (await client.post(binding_url, headers=owner, json=binding_data)).status_code == 204

    original, other = agent_token("A"), agent_token("O")
    await approve_pair(client, owner, original)
    await approve_pair(client, owner, other)
    # Before installing the repair, an unbound account could retain a stale approval.
    stale_user = User(email="synthetic-stale@example.test", password_hash="unused")
    stale_person = Person(display_name="Synthetic stale recipient")
    replacement = Person(display_name="Synthetic replacement")
    async_session.add_all([stale_user, stale_person, replacement])
    await async_session.flush()
    replacement_id = replacement.id
    stale_legacy = agent_token("S")
    async_session.add(
        GiftingAgentPairing(
            credential_digest=credential_digest(stale_legacy),
            viewer_id=stale_user.id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    await async_session.commit()
    await (await async_session.connection()).run_sync(install_binding_withdrawal)
    await async_session.commit()
    rebound = await client.post(
        f"{bindings}/{stale_person.id}", headers=owner, json={"user_id": stale_user.id}
    )
    assert rebound.status_code == 204
    assert (await client.get(CONTEXT, headers=bearer(stale_legacy))).status_code == 401

    assert (await client.post(binding_url, headers=owner, json=binding_data)).status_code == 204
    binding = update(PersonBinding).where(PersonBinding.user_id == user_id)
    await async_session.execute(binding.values(verified=True, person_id=person_id))
    await async_session.commit()
    assert (await client.get(CONTEXT, headers=bearer(original))).status_code == 200

    if change == "unbind":
        assert (await client.delete(binding_url, headers=owner)).status_code == 204
    else:
        values = {"verified": False} if change == "deverify" else {"person_id": replacement_id}
        await async_session.execute(binding.values(**values))
        await async_session.rollback()
        assert (await client.get(CONTEXT, headers=bearer(original))).status_code == 200

        await async_session.execute(binding.values(**values))
        await async_session.commit()
        if change == "move":
            assert (await client.get(CONTEXT, headers=bearer(original))).status_code == 401
            await async_session.execute(binding.values(person_id=person_id))
            await async_session.commit()

    assert (await client.get(CONTEXT, headers=bearer(original))).status_code == 401
    assert (await client.post(binding_url, headers=owner, json=binding_data)).status_code == 204
    assert (await client.get(CONTEXT, headers=bearer(original))).status_code == 401
    assert (await client.get(CONTEXT, headers=bearer(other))).status_code == 401
    preview = await client.post(
        "/api/v1/gifting/actions/preview", headers=bearer(original), json={}
    )
    assert preview.status_code == 401
    assert (await client.post(f"{PAIR}/revoke", headers=bearer(original))).status_code == 204

    await async_session.execute(
        update(GiftingAgentPairing)
        .where(GiftingAgentPairing.credential_digest == credential_digest(original))
        .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await async_session.commit()
    fresh = agent_token("B")
    await approve_pair(client, owner, fresh)
    assert (await client.get(CONTEXT, headers=bearer(fresh))).status_code == 200
    await start_pair(client, original, status=409)

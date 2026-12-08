"""Exercise the schema revision and Confetti cutover with synthetic recipients."""

import asyncio
import json
import os
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import func, inspect, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from alembic import command
from app.core.config import settings
from app.core.database import get_db
from app.family_record.tables import facts, id_map, outbox, people
from app.main import app
from app.models.gift import Gift
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User

API_DIR = Path(__file__).parents[2]
PREVIOUS = "cf03_occurrence_groups"
REVISION = "cf04_family_record"
TABLES = (people, id_map, facts, outbox)
BASE = "/api/v1"


def test_family_migration_is_schema_only(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+psycopg://unused/unused")
    output = StringIO()
    config = Config(str(API_DIR / "alembic.ini"), output_buffer=output)
    config.set_main_option("script_location", str(API_DIR / "alembic"))
    command.upgrade(config, f"{PREVIOUS}:{REVISION}", sql=True)
    ddl = output.getvalue()
    assert "CREATE SCHEMA family" in ddl
    assert {line.split()[2] for line in ddl.splitlines() if line.startswith("CREATE TABLE")} == {
        f"family.{table.name}" for table in TABLES
    }
    assert all(
        not line.startswith(("SELECT", "INSERT", "DELETE", "ALTER TABLE"))
        for line in ddl.splitlines()
    )
    output.truncate(0)
    output.seek(0)
    command.downgrade(config, f"{REVISION}:{PREVIOUS}", sql=True)
    assert "DROP SCHEMA family" in output.getvalue()


@pytest.mark.asyncio
@pytest.mark.skipif(
    not os.environ.get("TEST_FAMILY_RECORD_POSTGRES_URL"),
    reason="Requires an empty disposable PostgreSQL database",
)
async def test_family_record_postgres(client, auth_service, monkeypatch):
    url = os.environ["TEST_FAMILY_RECORD_POSTGRES_URL"]
    assert url.startswith("postgresql+psycopg://")
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def database():
        async with sessions() as session:
            yield session

    async def cli(module, *args):
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", module, *args],
            cwd=API_DIR,
            env={
                **os.environ,
                "DATABASE_URL": url,
                "FAMILY_RECORD_INTERESTS_ENABLED": "false",
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(result.stdout) if module == "app.family_record" else None

    async def counts():
        async with sessions() as session:
            return [
                await session.scalar(select(func.count()).select_from(table)) for table in TABLES
            ]

    def headers(user_id):
        return {"Authorization": f"Bearer {auth_service.create_access_token(user_id=user_id)}"}

    async def get(path, viewer):
        response = await client.get(f"{BASE}{path}", headers=viewer)
        assert response.status_code == 200, response.text
        return response.json()

    app.dependency_overrides[get_db] = database
    try:
        async with engine.connect() as connection:
            assert await connection.run_sync(lambda c: inspect(c).get_table_names()) == []
            assert not await connection.run_sync(lambda c: inspect(c).has_schema("family"))
        await cli("alembic", "upgrade", "head")
        assert await counts() == [0, 0, 0, 0]
        await cli("alembic", "downgrade", PREVIOUS)
        async with engine.connect() as connection:
            assert not await connection.run_sync(lambda c: inspect(c).has_schema("family"))
        await cli("alembic", "upgrade", "head")

        async with sessions.begin() as session:
            nick = Person(
                display_name="Synthetic Nick",
                interests=["Reading"],
                sizes={"shirt": "M"},
                size_profile=[{"type": "shirt", "value": "M", "notes": "Synthetic private note"}],
                notes="Synthetic private note",
                advanced_interests={"gift_preferences": {"budget_comfort": "budget"}},
            )
            twin = Person(display_name=" synthetic NICK ")
            buyer_person = Person(display_name="Synthetic Buyer")
            recipient = User(email="recipient@example.test", password_hash="unused")
            buyer = User(email="buyer@example.test", password_hash="unused")
            session.add_all([nick, twin, buyer_person, recipient, buyer])
            await session.flush()
            session.add_all(
                [
                    PersonBinding(user_id=recipient.id, person_id=nick.id, verified=True),
                    PersonBinding(user_id=buyer.id, person_id=buyer_person.id, verified=True),
                ]
            )
            gift = Gift(name="Synthetic surprise", purchaser_id=buyer_person.id)
            session.add(gift)
            await session.flush()
            session.add(
                GiftPerson(gift_id=gift.id, person_id=nick.id, role=GiftPersonRole.RECIPIENT)
            )

        person_path = f"/persons/{nick.id}"
        gifting_path = f"/gifting/people/{nick.id}"
        own_headers, buyer_headers = headers(recipient.id), headers(buyer.id)
        move = "app.family_record"
        dry_run = await cli(move, "migrate", "--dry-run")
        assert dry_run["duplicate_name_groups"] == [[nick.id, twin.id]]
        assert dry_run["unlinked_person_ids"] == [twin.id]
        assert dry_run["field_counts"] == {"interests": 1, "sizes": 1, "size_profile": 1}
        assert await counts() == [0, 0, 0, 0]

        async def mappings():
            async with sessions() as session:
                return dict(
                    (await session.execute(select(id_map.c.confetti_person_id, id_map.c.person_id)))
                    .tuples()
                    .all()
                )

        await cli(move, "migrate", "--apply")
        assert await counts() == [3, 3, 3, 3]
        original = await mappings()
        assert len(set(original.values())) == 3
        rerun = await cli(move, "migrate", "--apply")
        assert rerun["already_mapped"] == 3
        assert await mappings() == original
        assert await counts() == [3, 3, 3, 3]
        reverted = await cli(move, "migrate", "--revert")
        assert reverted["removed_people"] == 3
        assert await counts() == [0, 0, 0, 0]
        assert (await get(person_path, own_headers))["interests"] == ["Reading"]
        await cli(move, "migrate", "--apply")

        async with sessions() as session:
            assert set(await session.scalars(select(PersonBinding.person_id))) == {
                nick.id,
                buyer_person.id,
            }
            rows = await session.execute(select(facts.c.field, facts.c.value))
            values = dict(rows.tuples().all())
            assert values == {
                "interests": ["Reading"],
                "sizes": {"shirt": "M"},
                "size_profile": [{"type": "shirt", "value": "M"}],
            }
        person_uuid = (await mappings())[nick.id]
        monkeypatch.setattr(settings, "FAMILY_RECORD_INTERESTS_ENABLED", True)
        assert (await get(person_path, own_headers))["interests"] == ["Reading"]
        assert (await get(gifting_path, buyer_headers))["interests"] == ["Reading"]

        edit = await client.put(
            f"{BASE}{person_path}", headers=own_headers, json={"interests": ["Origami"]}
        )
        assert edit.status_code == 200, edit.text
        assert edit.json()["interests"] == ["Origami"]
        assert (await get(person_path, own_headers))["interests"] == ["Origami"]
        assert (await get(gifting_path, own_headers))["interests"] == ["Origami"]
        listed = await get("/persons", own_headers)
        assert next(p for p in listed["items"] if p["id"] == nick.id)["interests"] == ["Origami"]
        async with sessions.begin() as session:
            assert await session.scalar(select(Person.interests).where(Person.id == nick.id)) == [
                "Reading"
            ]
            await session.execute(
                update(facts)
                .where(facts.c.person_id == person_uuid, facts.c.field == "interests")
                .values(audience="person_only")
            )
        assert (await get(person_path, buyer_headers))["interests"] is None
        assert (await get(gifting_path, buyer_headers))["interests"] == []
        outside_list = await get("/persons", buyer_headers)
        assert next(p for p in outside_list["items"] if p["id"] == nick.id)["interests"] is None
        hidden_edit = await client.put(
            f"{BASE}{person_path}", headers=buyer_headers, json={"interests": ["Hidden rewrite"]}
        )
        assert hidden_edit.status_code == 403, hidden_edit.text
        assert (await get(person_path, own_headers))["interests"] == ["Origami"]
        assert (await get(f"/gifts/{gift.id}", buyer_headers))["name"] == "Synthetic surprise"
        assert (await client.get(f"{BASE}/gifts/{gift.id}", headers=own_headers)).status_code == 404

        withdrawal = await client.put(
            f"{BASE}{person_path}", headers=own_headers, json={"interests": None}
        )
        assert withdrawal.status_code == 200, withdrawal.text
        assert withdrawal.json()["interests"] is None
        assert (await get(gifting_path, own_headers))["interests"] == []
        async with sessions() as session:
            assert (
                await session.scalars(
                    select(outbox.c.operation)
                    .where(outbox.c.person_id == person_uuid, outbox.c.field == "interests")
                    .order_by(outbox.c.revision)
                )
            ).all() == ["upsert", "upsert", "withdraw"]

        created = await client.post(
            f"{BASE}/persons",
            headers=own_headers,
            json={"display_name": "Synthetic new recipient", "interests": ["Running"]},
        )
        assert created.status_code == 201, created.text
        new_id = created.json()["id"]
        async with sessions() as session:
            assert await session.scalar(select(Person.interests).where(Person.id == new_id)) is None

        monkeypatch.setattr(settings, "FAMILY_RECORD_INTERESTS_ENABLED", False)
        assert (await get(person_path, own_headers))["interests"] == ["Reading"]
        legacy_edit = await client.put(
            f"{BASE}{person_path}", headers=own_headers, json={"interests": ["Painting"]}
        )
        assert legacy_edit.status_code == 200, legacy_edit.text
        assert legacy_edit.json()["interests"] == ["Painting"]
        assert (await get(gifting_path, own_headers))["interests"] == ["Painting"]
        after_revert = await cli(move, "migrate", "--revert")
        assert after_revert == {"mode": "revert", "removed_people": 2, "retained_edited_people": 1}
        remaining = await mappings()
        assert set(remaining) == {nick.id, new_id}
        assert remaining[nick.id] == person_uuid
        assert await counts() == [2, 2, 2, 3]
        assert (await get(person_path, own_headers))["interests"] == ["Painting"]
        async with sessions() as session:
            assert (
                await session.scalar(
                    select(GiftPerson.person_id).where(GiftPerson.gift_id == gift.id)
                )
                == nick.id
            )
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()

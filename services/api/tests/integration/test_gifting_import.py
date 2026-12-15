"""Bulk import: reviewed rows become people, groups, planned recipients and gifts in one step.

Every name here is synthetic.
"""

from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.database import get_db
from app.main import app
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson
from app.models.gifting_action import GiftingActionReceipt
from app.models.group import Group, PersonGroup
from app.models.occurrence import (
    Occurrence,
    OccurrenceGift,
    OccurrenceGroup,
    OccurrenceGroupMember,
    RecipientEnvelope,
)
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User
from app.repositories.gifting_import import GiftingImportRepository

GIFTING = "/api/v1/gifting"
IMPORT = f"{GIFTING}/import"


@pytest_asyncio.fixture
async def scene(client, async_engine, async_session, auth_service, test_user, test_occasion):
    me = Person(display_name="Synthetic importer")
    nana = Person(display_name="Synthetic Nana")
    grandpa = Person(display_name="Synthetic Grandpa")
    recipient_user = User(email="import-recipient@example.test", password_hash="unused")
    occurrence = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add_all([me, nana, grandpa, recipient_user, occurrence])
    await async_session.flush()
    async_session.add_all(
        [
            PersonBinding(user_id=test_user.id, person_id=me.id, verified=True),
            PersonBinding(user_id=recipient_user.id, person_id=nana.id, verified=True),
        ]
    )
    await async_session.commit()

    sessions = async_sessionmaker(async_engine, expire_on_commit=False)

    async def database():
        async with sessions() as session:
            yield session

    def auth(user):
        return {"Authorization": f"Bearer {auth_service.create_access_token(user.id)}"}

    app.dependency_overrides[get_db] = database
    return {
        "occurrence_id": occurrence.id,
        "me_id": me.id,
        "nana_id": nana.id,
        "grandpa_id": grandpa.id,
        "headers": auth(test_user),
        "nana_headers": auth(recipient_user),
        "sessions": sessions,
    }


def body(scene, rows, **extra):
    return {
        "request_id": str(uuid4()),
        "occurrence_id": scene["occurrence_id"],
        "rows": rows,
        **extra,
    }


def existing(scene, key, who="grandpa_id", gifts=(), group=None):
    return {
        "key": key,
        "person": {"mode": "existing", "person_id": scene[who]},
        "group": group,
        "gifts": list(gifts),
    }


def new(key, name, gifts=(), group=None, allow_duplicate=False):
    return {
        "key": key,
        "person": {"mode": "new", "name": name, "allow_duplicate": allow_duplicate},
        "group": group,
        "gifts": list(gifts),
    }


def gift(name, status="idea", **fields):
    return {"name": name, "status": status, **fields}


async def post(client, scene, path, payload, who="headers"):
    return await client.post(f"{IMPORT}/{path}", headers=scene[who], json=payload)


async def counts(sessions):
    async with sessions() as session:
        return tuple(
            [
                await session.scalar(select(func.count()).select_from(model))
                for model in (
                    Person,
                    Gift,
                    OccurrenceGift,
                    RecipientEnvelope,
                    OccurrenceGroup,
                    OccurrenceGroupMember,
                    GiftingActionReceipt,
                )
            ]
        )


def batch(scene):
    return [
        existing(
            scene,
            "r1",
            "grandpa_id",
            [gift("runner", "idea"), gift("socks", "bought", unit_price="12.5", quantity=2)],
            group="Synthetic family",
        ),
        new(
            "r2",
            "Synthetic Casey",
            [
                gift("frother", "bought"),
                gift("syrups", "to_buy"),
                gift("scarf", "wrapped"),
                gift("mug", "given"),
            ],
            group="Synthetic family",
        ),
        new("r3", "Synthetic Teachers", [], group=None),
    ]


@pytest.mark.asyncio
async def test_preview_reports_the_batch_and_writes_nothing(client, scene):
    before = await counts(scene["sessions"])
    result = await post(client, scene, "preview", body(scene, batch(scene)))
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["ok"] is True and data["problems"] == []
    summary = data["summary"]
    assert summary["people_created"] == 2 and summary["people_matched"] == 1
    assert summary["gifts_created"] == 6 and summary["gifts_skipped"] == 0
    assert summary["recipients_planned"] == 3
    assert summary["groups_created"] == ["Synthetic family"]
    assert await counts(scene["sessions"]) == before


@pytest.mark.asyncio
async def test_confirm_writes_people_groups_plans_and_gifts(client, scene):
    payload = body(scene, batch(scene))
    result = await post(client, scene, "confirm", payload)
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert receipt["replayed"] is False
    summary = receipt["summary"]
    assert (summary["people_created"], summary["gifts_created"]) == (2, 6)
    assert {row["key"]: row["person"] for row in summary["rows"]} == {
        "r1": "matched",
        "r2": "created",
        "r3": "created",
    }

    async with scene["sessions"]() as session:
        casey = await session.scalar(select(Person).where(Person.display_name == "Synthetic Casey"))
        envelope = await session.scalar(
            select(RecipientEnvelope).where(
                RecipientEnvelope.person_id == casey.id,
                RecipientEnvelope.occurrence_id == scene["occurrence_id"],
            )
        )
        assert envelope.planned and envelope.count_allowance == 1
        rows = (
            await session.execute(
                select(Gift.name, OccurrenceGift.phase, Gift.status, OccurrenceGift.quantity)
                .join(OccurrenceGift, OccurrenceGift.gift_id == Gift.id)
                .where(OccurrenceGift.envelope_id == envelope.id)
                .order_by(Gift.name)
            )
        ).all()
        assert [tuple(row) for row in rows] == [
            ("frother", "bought", GiftStatus.PURCHASED, 1),
            ("mug", "given", GiftStatus.RECEIVED, 1),
            ("scarf", "wrapped", GiftStatus.RECEIVED, 1),
            ("syrups", "considering", GiftStatus.SELECTED, 1),
        ]
        links = await session.scalar(
            select(func.count()).select_from(GiftPerson).where(GiftPerson.person_id == casey.id)
        )
        assert links == 4
        teachers = await session.scalar(
            select(Person).where(Person.display_name == "Synthetic Teachers")
        )
        planned = await session.scalar(
            select(RecipientEnvelope).where(RecipientEnvelope.person_id == teachers.id)
        )
        assert planned.planned, "a recipient with no gifts is still planned for the event"
        group = await session.scalar(select(OccurrenceGroup))
        assert group.name == "Synthetic family" and group.shape == "per_person"
        members = set(
            await session.scalars(
                select(OccurrenceGroupMember.person_id).where(
                    OccurrenceGroupMember.group_id == group.id
                )
            )
        )
        assert members == {scene["grandpa_id"], casey.id}

    groups = await client.get(
        f"{GIFTING}/occurrences/{scene['occurrence_id']}/groups", headers=scene["headers"]
    )
    card = next(row for row in groups.json()["groups"] if row["name"] == "Synthetic family")
    states = {gift["name"]: gift["state"] for person in card["people"] for gift in person["gifts"]}
    assert states == {
        "runner": "idea",
        "socks": "bought",
        "frother": "bought",
        "syrups": "to_buy",
        "scarf": "wrapped",
        "mug": "given",
    }
    roll = await client.get(
        f"{GIFTING}/occurrences/{scene['occurrence_id']}/roll-call", headers=scene["headers"]
    )
    assert "Synthetic Teachers" in {row["person_name"] for row in roll.json()["people"]}


@pytest.mark.asyncio
async def test_double_submit_replays_the_receipt_without_new_rows(client, scene):
    payload = body(scene, batch(scene))
    first = await post(client, scene, "confirm", payload)
    after_first = await counts(scene["sessions"])
    second = await post(client, scene, "confirm", payload)
    assert second.status_code == 200, second.text
    assert second.json()["replayed"] is True
    assert second.json()["receipt_id"] == first.json()["receipt_id"]
    assert second.json()["summary"] == first.json()["summary"]
    assert await counts(scene["sessions"]) == after_first

    changed = {**payload, "rows": payload["rows"][:1]}
    reused = await post(client, scene, "confirm", changed)
    assert reused.status_code == 409
    assert await counts(scene["sessions"]) == after_first

    inspected = await client.get(
        f"{IMPORT}/receipts/{first.json()['receipt_id']}", headers=scene["headers"]
    )
    assert inspected.status_code == 200 and inspected.json()["replayed"] is True


@pytest.mark.asyncio
async def test_reimport_skips_known_gifts_and_refuses_silent_duplicate_people(client, scene):
    await post(client, scene, "confirm", body(scene, batch(scene)))
    after_first = await counts(scene["sessions"])

    # Same list again with a fresh request id: the new names now exist, so they must be
    # matched rather than created a second time.
    again = await post(client, scene, "confirm", body(scene, batch(scene)))
    assert again.status_code == 422, again.text
    assert "already exists" in again.json()["error"]["message"]
    assert await counts(scene["sessions"]) == after_first

    async with scene["sessions"]() as session:
        casey = await session.scalar(select(Person).where(Person.display_name == "Synthetic Casey"))
    rows = [
        existing(scene, "r1", "grandpa_id", [gift("runner"), gift(" SOCKS "), gift("tie")]),
        {
            "key": "r2",
            "person": {"mode": "existing", "person_id": casey.id},
            "gifts": [gift("frother", "bought"), gift("lamp")],
        },
    ]
    result = await post(client, scene, "confirm", body(scene, rows))
    assert result.status_code == 200, result.text
    summary = result.json()["summary"]
    assert summary["people_created"] == 0 and summary["people_matched"] == 2
    assert (summary["gifts_created"], summary["gifts_skipped"]) == (2, 3)
    assert {(row["person_name"], row["gift_name"]) for row in summary["skipped"]} == {
        ("Synthetic Grandpa", "runner"),
        ("Synthetic Grandpa", "SOCKS"),
        ("Synthetic Casey", "frother"),
    }

    chosen = await post(
        client,
        scene,
        "confirm",
        body(scene, [new("d1", "synthetic casey", [gift("kite")], allow_duplicate=True)]),
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["summary"]["people_created"] == 1


@pytest.mark.asyncio
async def test_a_failure_part_way_leaves_nothing_behind(client, scene, monkeypatch):
    before = await counts(scene["sessions"])
    original = GiftingImportRepository.create_import_gift
    calls = 0

    async def explode(self, actor_id, envelope, item):
        nonlocal calls
        calls += 1
        if calls == 4:
            raise RuntimeError("synthetic failure after three gifts were written")
        return await original(self, actor_id, envelope, item)

    monkeypatch.setattr(GiftingImportRepository, "create_import_gift", explode)
    with pytest.raises(RuntimeError):
        await post(client, scene, "confirm", body(scene, batch(scene)))
    assert calls == 4
    assert await counts(scene["sessions"]) == before


@pytest.mark.asyncio
async def test_problems_are_reported_in_preview_and_block_commit(client, scene):
    rows = [
        existing(scene, "own", "me_id", [gift("secret")]),
        existing(scene, "gone", "grandpa_id"),
        {**existing(scene, "gone2", "grandpa_id"), "key": "gone2"},
        {
            "key": "ghost",
            "person": {"mode": "existing", "person_id": 999999},
            "gifts": [],
        },
        new("n1", "Synthetic Twin"),
        new("n2", "synthetic twin"),
    ]
    preview = await post(client, scene, "preview", body(scene, rows))
    data = preview.json()
    assert data["ok"] is False and data["summary"] is None
    by_key = {}
    for problem in data["problems"]:
        by_key.setdefault(problem["key"], []).append(problem["message"])
    assert "own profile" in by_key["own"][0]
    assert "already in row gone" in by_key["gone2"][0]
    assert "no longer exists" in by_key["ghost"][0]
    assert "more than once" in by_key["n1"][0] and "more than once" in by_key["n2"][0]

    before = await counts(scene["sessions"])
    refused = await post(client, scene, "confirm", body(scene, rows))
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "IMPORT_BLOCKED"
    assert await counts(scene["sessions"]) == before


@pytest.mark.asyncio
async def test_a_closed_event_refuses_the_batch(client, scene, async_session):
    occurrence = await async_session.get(Occurrence, scene["occurrence_id"])
    occurrence.closed = True
    await async_session.commit()
    before = await counts(scene["sessions"])
    for path in ("preview", "confirm"):
        result = await post(client, scene, path, body(scene, batch(scene)))
        assert result.status_code == 409, result.text
    assert await counts(scene["sessions"]) == before


@pytest.mark.asyncio
async def test_a_legacy_group_name_keeps_its_current_members(
    client, scene, async_session, test_user
):
    legacy = Group(name="Synthetic cousins")
    async_session.add(legacy)
    await async_session.flush()
    async_session.add(PersonGroup(person_id=scene["nana_id"], group_id=legacy.id))
    envelope = RecipientEnvelope(
        occurrence_id=scene["occurrence_id"], person_id=scene["nana_id"], planned=True
    )
    async_session.add(envelope)
    await async_session.commit()

    rows = [new("c1", "Synthetic Cousin", [], group="synthetic COUSINS")]
    result = await post(client, scene, "confirm", body(scene, rows))
    assert result.status_code == 200, result.text
    assert result.json()["summary"]["groups_extended"] == ["Synthetic cousins"]
    async with scene["sessions"]() as session:
        group = await session.scalar(select(OccurrenceGroup))
        members = set(
            await session.scalars(
                select(OccurrenceGroupMember.person_id).where(
                    OccurrenceGroupMember.group_id == group.id
                )
            )
        )
        cousin = await session.scalar(
            select(Person).where(Person.display_name == "Synthetic Cousin")
        )
    assert members == {scene["nana_id"], cousin.id}


@pytest.mark.asyncio
async def test_assigning_to_an_existing_event_group_only_adds_missing_members(client, scene):
    first = await post(
        client,
        scene,
        "confirm",
        body(scene, [existing(scene, "a", "grandpa_id", group="Synthetic crew")]),
    )
    assert first.status_code == 200, first.text
    second = await post(
        client,
        scene,
        "confirm",
        body(
            scene,
            [
                existing(scene, "a", "grandpa_id", group="synthetic CREW"),
                new("b", "Synthetic Friend", group="Synthetic crew"),
            ],
        ),
    )
    assert second.status_code == 200, second.text
    assert second.json()["summary"]["groups_extended"] == ["Synthetic crew"]
    async with scene["sessions"]() as session:
        assert await session.scalar(select(func.count()).select_from(OccurrenceGroup)) == 1
        assert await session.scalar(select(func.count()).select_from(OccurrenceGroupMember)) == 2


@pytest.mark.asyncio
async def test_imported_gifts_stay_hidden_from_the_recipient(client, scene):
    rows = [
        {
            "key": "n",
            "person": {"mode": "existing", "person_id": scene["nana_id"]},
            "gifts": [gift("surprise scarf", "bought")],
        }
    ]
    result = await post(client, scene, "confirm", body(scene, rows))
    assert result.status_code == 200, result.text
    seen_by_importer = await client.get(
        f"{GIFTING}/occurrences/{scene['occurrence_id']}", headers=scene["headers"]
    )
    envelope = next(
        row for row in seen_by_importer.json()["envelopes"] if row["person_id"] == scene["nana_id"]
    )
    assert [card["name"] for card in envelope["gifts"]] == ["surprise scarf"]
    seen_by_recipient = await client.get(
        f"{GIFTING}/occurrences/{scene['occurrence_id']}", headers=scene["nana_headers"]
    )
    mine = next(
        row for row in seen_by_recipient.json()["envelopes"] if row["person_id"] == scene["nana_id"]
    )
    assert mine["gifts"] == []
    closet = await client.get(
        f"{GIFTING}/occurrences/{scene['occurrence_id']}/closet", headers=scene["nana_headers"]
    )
    assert all(not shelf["gifts"] for shelf in closet.json()["shelves"] if shelf["is_own"])


@pytest.mark.asyncio
async def test_a_user_without_a_verified_person_cannot_import(client, scene, async_session):
    stranger = User(email="import-stranger@example.test", password_hash="unused")
    async_session.add(stranger)
    await async_session.commit()
    from app.services.auth import AuthService

    headers = {"Authorization": f"Bearer {AuthService().create_access_token(stranger.id)}"}
    scene["stranger"] = headers
    before = await counts(scene["sessions"])
    for path in ("preview", "confirm"):
        result = await post(client, scene, path, body(scene, batch(scene)), who="stranger")
        assert result.status_code == 404, result.text
    assert await counts(scene["sessions"]) == before


@pytest.mark.asyncio
async def test_an_import_receipt_cannot_be_undone_through_the_action_api(client, scene):
    first = await post(client, scene, "confirm", body(scene, batch(scene)))
    receipt_id = first.json()["receipt_id"]
    before = await counts(scene["sessions"])
    undone = await client.post(
        f"{GIFTING}/actions/receipts/{receipt_id}/undo", headers=scene["headers"]
    )
    assert undone.status_code == 404
    assert await counts(scene["sessions"]) == before


@pytest.mark.asyncio
async def test_input_limits(client, scene):
    bad = [
        body(scene, []),
        body(scene, [existing(scene, "a", "grandpa_id", [gift("x", "mystery")])]),
        body(scene, [existing(scene, "a", "grandpa_id", [gift("x", quantity=0)])]),
        body(scene, [existing(scene, "a", "grandpa_id", [gift("x", unit_price="-1")])]),
        body(scene, [new("a", "Bad\x00name")]),
        body(scene, [new("a", "   ")]),
        body(scene, [{**existing(scene, "a", "grandpa_id"), "extra": 1}]),
    ]
    for payload in bad:
        result = await post(client, scene, "preview", payload)
        assert result.status_code == 422, payload

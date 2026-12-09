"""Compare recipient-visible API and event output before and after a synthetic surprise."""

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from string import ascii_letters, digits
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy import event as event_module
from sqlalchemy import func, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import gifts as gifts_api
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.activity import ActivityLog
from app.models.brand import Brand
from app.models.comment import Comment, CommentVisibility
from app.models.entity_budget import EntityBudget
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftRecipientHold, GiftReveal
from app.models.list import List, ListType, ListVisibility
from app.models.list_item import ListItem
from app.models.occasion import Occasion, OccasionType
from app.models import occurrence as occurrence_model
from app.models.occurrence import (
    Occurrence,
    OccurrenceGift,
    RecipientEnvelope,
    new_envelope_public_id,
)
from app.models.person import Person, PersonOccasion
from app.models.person_binding import PersonBinding
from app.models.store import GiftStore, Store
from app.models.user import User
from app.repositories import catalog, creator_wish, gift_visibility, media
from app.repositories.envelope_handles import insert_envelope
from app.repositories.gifting import GiftingRepository
from app.schemas.gift_lookup import GiftLookupResults
from app.services.auth import VIEWER_AUDIENCE
from app.services.ws_manager import manager
from tests.integration.handle_checks import assert_uniform_handles

BASE = "/api/v1"
TITLE = "Quartz sentinel telescope"
IMAGE = "/uploads/9dc3c7f583104e43a826fbd003898c29.png"


async def get_json(client, path, headers):
    response = await client.get(f"{BASE}{path}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def assert_same_snapshot(expected, actual):
    for path in expected:
        assert actual[path] == expected[path], f"Surprise changes {path}"


@asynccontextmanager
async def isolated_api():
    """A fresh in-memory database behind the app, so two runs allocate identical visible ids.

    Comparing two runs in one database forces a normaliser (every sequence value differs), and
    a normaliser erases exactly the gaps, opaque values and timestamps a side channel lives in.
    Two isolated databases fed the same visible writes need no normaliser: any difference in
    the raw payload is something the viewer could see.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    saved = dict(app.dependency_overrides)
    try:
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with maker() as session:
            async def override():
                yield session

            app.dependency_overrides[get_db] = override
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
                yield api, session
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)
        await engine.dispose()


def handle_from_visible_identity(context):
    """Test-only envelope handle: a function of the row's visible identity, never of order."""
    row = context.get_current_parameters()
    return f"env-o{row['occurrence_id']}-p{row['person_id']}"


def timestamp_keys(value, path=""):
    if isinstance(value, dict):
        return [
            found
            for key, item in value.items()
            for found in ([f"{path}.{key}"] if key.endswith("_at") else [])
            + timestamp_keys(item, f"{path}.{key}")
        ]
    if isinstance(value, list):
        return [found for item in value for found in timestamp_keys(item, f"{path}[]")]
    return []


def test_production_envelope_handles_are_random_and_non_sequential():
    handles = [new_envelope_public_id() for _ in range(200)]
    assert len(set(handles)) == len(handles)
    assert all(len(value) == 22 and not value.isdecimal() for value in handles)
    assert all(set(value) <= set(ascii_letters + digits + "-_") for value in handles)
    # The ORM source; the PostgreSQL default and backfill are checked against the same
    # contract in test_gifting_actions_postgres.py.
    assert_uniform_handles([occurrence_model.envelope_public_id_factory(None) for _ in range(3000)], "orm")


@pytest.mark.asyncio
async def test_a_handle_collision_is_retried_with_a_fresh_handle(
    async_session, test_person, test_occasion, monkeypatch
):
    other = Person(display_name="Synthetic collision recipient")
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 24))
    async_session.add_all([other, event])
    await async_session.flush()
    taken = RecipientEnvelope(
        occurrence_id=event.id, person_id=test_person.id, public_id="takenHandleFixture0000"
    )
    async_session.add(taken)
    await async_session.commit()
    issued = iter(["takenHandleFixture0000", "freshHandleFixture0000"])
    calls = []

    def colliding_factory(context):
        calls.append(context)
        return next(issued)

    monkeypatch.setattr(occurrence_model, "envelope_public_id_factory", colliding_factory)
    row = await GiftingRepository(async_session).ensure_envelope(event.id, other.id)
    await async_session.commit()
    assert len(calls) == 2
    assert row.public_id == "freshHandleFixture0000"
    assert await async_session.scalar(
        select(func.count()).select_from(RecipientEnvelope).where(RecipientEnvelope.occurrence_id == event.id)
    ) == 2

    # Any other conflict is not retried: a second envelope for the same person is a 409.
    def unused_factory(_context):
        calls.append("again")
        return f"neverTakenHandle{len(calls):06d}"

    monkeypatch.setattr(occurrence_model, "envelope_public_id_factory", unused_factory)
    before = len(calls)
    with pytest.raises(IntegrityError):
        await insert_envelope(async_session, occurrence_id=event.id, person_id=other.id)
    assert len(calls) == before + 1
    await async_session.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["none", "collision", "flush_error"])
async def test_envelope_savepoint_preserves_outer_rollback(
    async_session, test_person, test_occasion, monkeypatch, failure,
):
    recipient = Person(display_name="Synthetic rollback recipient")
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 22))
    async_session.add_all([recipient, event])
    await async_session.flush()
    taken = "takenHandleFixture0000"
    async_session.add(
        RecipientEnvelope(occurrence_id=event.id, person_id=test_person.id, public_id=taken)
    )
    await async_session.commit()
    occurrence_id, person_id = event.id, recipient.id
    fresh = "freshHandleFixture0000"
    issued = iter([taken, fresh] if failure == "collision" else [fresh])
    monkeypatch.setattr(
        occurrence_model, "envelope_public_id_factory", lambda _context: next(issued)
    )

    # A SELECT starts a SQLAlchemy transaction, but SQLite's legacy driver has issued no BEGIN.
    assert await async_session.scalar(select(Occurrence.id)) == occurrence_id
    await insert_envelope(async_session, occurrence_id=occurrence_id, person_id=person_id)
    count = select(func.count()).select_from(RecipientEnvelope).where(
        RecipientEnvelope.occurrence_id == occurrence_id
    )
    assert await async_session.scalar(count) == 2
    if failure == "flush_error":
        async_session.add(RecipientEnvelope(
            occurrence_id=occurrence_id, person_id=person_id, public_id="duplicatePairFixture0"
        ))
        with pytest.raises(IntegrityError):
            await async_session.flush()
    await async_session.rollback()
    assert await async_session.scalar(count) == 1


@pytest.mark.asyncio
async def test_hidden_and_unknown_handles_run_identical_sql(
    client, async_session, auth_service, auth_headers, test_user, test_person, test_occasion,
    monkeypatch,
):
    buyer = User(email="handle-buyer@example.test", password_hash="unused")
    async_session.add(buyer)
    await async_session.flush()
    async_session.add(PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True))
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 23))
    visible_gift = Gift(name="Synthetic visible lamp")
    shown = Person(display_name="Synthetic planned recipient")
    async_session.add_all([event, visible_gift, shown])
    await async_session.flush()
    async_session.add(RecipientEnvelope(occurrence_id=event.id, person_id=shown.id, planned=True))
    await async_session.commit()
    buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(buyer.id)}"}
    # A surprise for the viewer creates an incidental envelope that holds a hidden placement.
    capture = await client.post(
        f"{BASE}/gifting/ideas", headers=buyer_headers,
        json={"name": TITLE, "person_id": test_person.id, "occurrence_id": event.id},
    )
    assert capture.status_code == 201, capture.text
    assert (await client.get(f"{BASE}/gifts/{capture.json()['id']}", headers=auth_headers)).status_code == 404
    assert (await client.get(f"{BASE}/gifts/{visible_gift.id}", headers=auth_headers)).status_code == 200
    hidden = await async_session.scalar(
        select(RecipientEnvelope.public_id).where(
            RecipientEnvelope.occurrence_id == event.id,
            RecipientEnvelope.person_id == test_person.id,
        )
    )
    unknown = "unknownHandleFixture00"
    assert hidden is not None and hidden != unknown

    engine = async_session.bind.sync_engine
    statements = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    async def place(handle):
        statements.clear()
        event_module.listen(engine, "before_cursor_execute", record)
        try:
            response = await client.post(
                f"{BASE}/gifting/envelopes/{handle}/gifts", headers=auth_headers,
                json={"gift_id": visible_gift.id},
            )
        finally:
            event_module.remove(engine, "before_cursor_execute", record)
        return response, list(statements)

    for handle in (hidden, unknown):  # warm any per-session caches first
        await place(handle)
    hidden_response, hidden_sql = await place(hidden)
    unknown_response, unknown_sql = await place(unknown)
    assert hidden_response.status_code == unknown_response.status_code == 404
    assert hidden_response.json()["error"]["message"] == unknown_response.json()["error"]["message"]
    assert len(hidden_sql) == len(unknown_sql)
    assert hidden_sql == unknown_sql
    lookup = [sql for sql in hidden_sql if "viewer_envelopes" in sql]
    assert len(lookup) == 1 and "MATERIALIZED" in lookup[0]

    # The occurrence list fetches only viewer-visible envelopes from the database: the rows
    # the envelope query returns inside the request equal the envelopes served.
    fetched = []
    original = GiftingRepository.envelopes

    async def recording(self, user_id):
        rows = await original(self, user_id)
        fetched.append(len(rows))
        return rows

    monkeypatch.setattr(GiftingRepository, "envelopes", recording)
    served = await get_json(client, "/gifting/occurrences", auth_headers)
    stored = await async_session.scalar(select(func.count()).select_from(RecipientEnvelope))
    assert fetched == [sum(len(row["envelopes"]) for row in served)]
    assert stored > fetched[0]
    assert [row["person_id"] for row in next(
        row for row in served if row["id"] == event.id
    )["envelopes"]] == [shown.id]


def without_gift_predicate(mutation):
    for module in (gift_visibility, catalog, creator_wish, media):
        mutation.setattr(module, "viewer_gift_predicate", lambda *_args, **_kwargs: true())


@pytest.mark.asyncio
@pytest.mark.parametrize("joint", [False, True], ids=["own-surprise", "joint-surprise"])
async def test_plan_everyone_cannot_disclose_an_incidental_envelope(
    joint, auth_service, monkeypatch
):
    # Handles are a function of visible identity in this test, so a hidden write cannot shift
    # them; the production generator is checked on its own above.
    monkeypatch.setattr(occurrence_model, "envelope_public_id_factory", handle_from_visible_identity)

    async def run(with_hidden):
        async with isolated_api() as (api, session):
            viewer_user = User(email="viewer@example.test", password_hash="unused")
            buyer = User(email="fixture-buyer@example.test", password_hash="unused")
            viewer = Person(display_name="Synthetic viewer")
            partner = Person(display_name="Synthetic joint recipient")
            third = Person(display_name="Synthetic third recipient")
            session.add_all([viewer_user, buyer, viewer, partner, third])
            await session.flush()
            occasion = Occasion(
                name="Synthetic birthday", type=OccasionType.RECURRING, date=date(2026, 12, 25)
            )
            session.add_all([
                PersonBinding(user_id=viewer_user.id, person_id=viewer.id, verified=True), occasion,
            ])
            await session.flush()
            event = Occurrence(occasion_id=occasion.id, date=occasion.date)
            # The other household member is linked in both runs.
            session.add_all([event, PersonOccasion(occasion_id=occasion.id, person_id=partner.id)])
            await session.commit()
            ids = {"viewer": viewer.id, "partner": partner.id, "third": third.id}
            viewer_headers = {
                "Authorization": f"Bearer {auth_service.create_access_token(viewer_user.id)}"
            }
            buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(buyer.id)}"}
            path = f"/gifting/occurrences/{event.id}"

            async def hidden_write(target, co_recipient=None):
                capture = await api.post(
                    f"{BASE}/gifting/ideas", headers=buyer_headers,
                    json={"name": TITLE, "person_id": target.id, "occurrence_id": event.id},
                )
                assert capture.status_code == 201, capture.text
                gift_id = capture.json()["id"]
                if co_recipient is not None:
                    session.add(GiftPerson(
                        gift_id=gift_id, person_id=co_recipient.id, role=GiftPersonRole.RECIPIENT,
                    ))
                    await session.commit()
                hidden = await api.get(f"{BASE}/gifts/{gift_id}", headers=viewer_headers)
                assert hidden.status_code == 404

            # Hidden writes interleaved with the viewer's own writes; each hidden write consumes
            # gift, placement and envelope sequence values between two visible steps.
            if with_hidden:
                if joint:
                    await hidden_write(partner, co_recipient=viewer)
                else:
                    await hidden_write(viewer)
            visible = await api.put(
                f"{BASE}{path}/people/{partner.id}", headers=viewer_headers,
                json={"start_planning": True},
            )
            assert visible.status_code == 200, visible.text
            if with_hidden:
                # A gift the viewer co-receives, placed on a third person's incidental envelope.
                await hidden_write(third, co_recipient=viewer)
            planned = await api.post(f"{BASE}{path}/roll-call/plan-everyone", headers=viewer_headers)
            assert planned.status_code == 200, planned.text
            snapshot = {
                "start-planning": visible.json(),
                "plan-everyone": planned.json(),
                **{
                    surface: await get_json(api, path + suffix, viewer_headers)
                    for surface, suffix in (
                        ("occurrence", ""), ("budgets", "/budgets"), ("roll-call", "/roll-call"),
                    )
                },
            }
            return ids, snapshot

    ids, without_hidden = await run(False)
    assert {row["person_id"] for row in without_hidden["occurrence"]["envelopes"]} >= {
        ids["viewer"], ids["partner"],
    }
    # Raw payloads carry no timestamps, so equal raw payloads cannot hide a timing field.
    assert timestamp_keys(without_hidden) == []
    hidden_ids, with_hidden = await run(True)
    assert hidden_ids == ids
    # RAW comparison: ids, numeric values, opaque handles and order, all as served.
    for surface in without_hidden:
        assert with_hidden[surface] == without_hidden[surface], f"Hidden writes change {surface}"


@pytest.mark.asyncio
async def test_paired_household_and_mutation(
    client,
    async_session,
    auth_service,
    auth_headers,
    test_list,
    test_user,
    test_person,
    test_occasion,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "LOOKUP_PROVIDER", "estate")
    monkeypatch.setattr(settings, "LOOKUP_PREMIUM_REQUIRED", False)

    async def echo_lookup(_db, _provider, query):
        return GiftLookupResults(
            pictures=[query], looked_up_at=datetime(2026, 12, 1, tzinfo=timezone.utc)
        )

    monkeypatch.setattr(gifts_api, "lookup_gift", echo_lookup)
    recipient_headers = auth_headers
    buyer = User(email="buyer@example.test", password_hash="unused")
    async_session.add(buyer)
    await async_session.flush()
    buyer_token = auth_service.create_access_token(user_id=buyer.id)
    buyer_headers = {"Authorization": f"Bearer {buyer_token}"}
    recipient_token = recipient_headers["Authorization"].split(" ")[1]
    buyer_person = Person(display_name="Synthetic buyer")
    async_session.add(buyer_person)
    await async_session.commit()
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", buyer.id)
    for person, account in ((test_person, test_user), (buyer_person, buyer)):
        assert (await client.post(
            f"{BASE}/person-bindings/{person.id}", headers=buyer_headers,
            json={"user_id": account.id},
        )).status_code == 204
    preview_path = f"{BASE}/person-bindings/{test_person.id}/preview"
    assert (await client.post(preview_path, headers=recipient_headers)).status_code == 403
    preview = await client.post(preview_path, headers=buyer_headers)
    assert preview.status_code == 200, preview.text
    preview_token = preview.json()["access_token"]
    preview_headers = {"Authorization": f"Bearer {preview_token}"}
    expired = jwt.encode({
        "sub": str(buyer.id), "person_id": test_person.id, "aud": VIEWER_AUDIENCE,
        "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
    }, settings.JWT_SECRET_KEY, algorithm="HS256")
    assert (await client.get(f"{BASE}/gifts", headers={
        "Authorization": f"Bearer {expired}"
    })).status_code == 401
    assert (await client.post("/api/v1/gifting/ideas", headers=preview_headers,
                              json={"name": "Write attempt"})).status_code == 403
    assert (await client.post("/api/v1/auth/refresh", headers=preview_headers)).status_code == 403

    occurrence = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add(occurrence)
    await async_session.flush()
    store = Store(name="Shared test store")
    test_occasion.budget_total = Decimal("300")
    idea_list = List(
        name="Test idea inbox", user_id=buyer.id, type=ListType.ideas, visibility=ListVisibility.family,
    )
    async_session.add_all([
        store, idea_list,
        PersonOccasion(person_id=test_person.id, occasion_id=test_occasion.id),
        PersonOccasion(person_id=buyer_person.id, occasion_id=test_occasion.id),
    ])
    await async_session.flush()
    second_recipient = Person(display_name="Synthetic second recipient")
    unplanned_recipient = Person(display_name="Synthetic unplanned recipient")
    async_session.add_all([second_recipient, unplanned_recipient])
    await async_session.flush()
    second_envelope = RecipientEnvelope(
        occurrence_id=occurrence.id, person_id=second_recipient.id, planned=True,
    )
    async_session.add(second_envelope)
    (tmp_path / "avatar.png").write_bytes(b"synthetic avatar")
    test_person.photo_url = "/uploads/avatar.png"
    await async_session.commit()

    empty_occasion = Occasion(name="Synthetic winter gathering", type=OccasionType.HOLIDAY,
                             date=date(2026, 12, 26))
    async_session.add(empty_occasion)
    await async_session.flush()
    empty_event = Occurrence(occasion_id=empty_occasion.id, date=empty_occasion.date)
    async_session.add(empty_event)
    await async_session.commit()
    suggested_path = f"/gifting/occurrences/{empty_event.id}/roll-call"
    planned_path = f"/gifting/occurrences/{occurrence.id}/roll-call"

    list_id, occasion_id, person_id = test_list.id, test_occasion.id, test_person.id
    paths = [
        "/gifts?limit=1",
        f"/gifts?person_ids={person_id}",
        f"/gifts?linked_person_ids={person_id}",
        f"/gifts?purchaser_id={buyer_person.id}",
        f"/gifts/linked-to-person/{person_id}",
        "/gifts?search=Quartz",
        "/gifts/search?q=Quartz",
        "/lists",
        f"/lists/{list_id}",
        f"/lists/{list_id}/items",
        f"/persons/{person_id}/budgets",
        f"/persons/{buyer_person.id}/budgets",
        f"/persons/{person_id}/occasions/{occasion_id}/budget",
        f"/persons/{buyer_person.id}/occasions/{occasion_id}/budget",
        f"/budgets/occasions/{occasion_id}/meter",
        f"/budgets/occasions/{occasion_id}/warning",
        f"/budgets/occasions/{occasion_id}/entities",
        f"/occasions/{occasion_id}",
        f"/occasions/{occasion_id}/persons",
        "/occasions",
        "/occasions/upcoming",
        "/stores",
        f"/stores/{store.id}",
        "/stores/search?q=Quartz",
        "/brands",
        "/brands/guess?gift_name=Quartz%20optics%20brand%20camera",
        "/dashboard",
        "/ideas/inbox",
        "/gifting/occurrences",
        f"/gifting/occurrences/{occurrence.id}",
        f"/gifting/occurrences/{occurrence.id}/closet",
        f"/gifting/occurrences/{occurrence.id}/groups",
        f"/gifting/occurrences/{occurrence.id}/budgets",
        planned_path,
        suggested_path,
        "/stores/recents",
        "/brands/recents",
        "/persons",
        f"/persons/{person_id}",
        f"/gifting/people/{person_id}",
        "/gifting/ideas",
        "/gifting/budgets?year=2026",
        "/activity",
        f"/activity/user/{buyer.id}",
        "/activity/entity/gift/47",
        "/comments?entity_type=gift&entity_id=47",
        "/comments?entity_type=list_item&entity_id=58",
    ]
    metadata_paths = {
        f"/occasions/{occasion_id}", f"/occasions/{occasion_id}/persons",
        "/occasions", "/occasions/upcoming", "/persons", f"/persons/{person_id}",
    }
    media_headers = {"Range": "bytes=0-4"}
    async def snapshot(headers):
        return {path: await get_json(client, path, headers) for path in paths}

    before = await snapshot(recipient_headers)
    buyer_before = await snapshot(buyer_headers)
    assert before[suggested_path]["roster"] == "suggested"
    assert before[suggested_path]["people"] == []
    assert {row["person_id"] for row in before[suggested_path]["suggested_people"]} == {
        buyer_person.id, second_recipient.id, unplanned_recipient.id,
    }
    assert before[planned_path]["roster"] == "planned"
    assert [row["person_id"] for row in before[planned_path]["people"]] == [second_recipient.id]
    assert [row["person_id"] for row in before[planned_path]["suggested_people"]] == [
        buyer_person.id, unplanned_recipient.id,
    ]
    assert_same_snapshot(before, {path: await get_json(client, path, preview_headers) for path in paths})
    def normalize_error(response):
        data = response.json()
        if "error" in data:
            data["error"].pop("trace_id", None)
        return response.status_code, data

    media_before = await client.get(IMAGE, headers=recipient_headers)
    buyer_media_before = await client.get(IMAGE, headers=buyer_headers)
    assert buyer_media_before.status_code == 404
    assert (await client.head(IMAGE, headers=buyer_headers)).status_code == 404
    hidden_paths = [
        ("GET", "/gifts/47", None),
        ("GET", "/gifts/47/people", None),
        ("GET", f"/budgets/occasions/{occasion_id}/entities/gift/47", None),
        ("POST", "/gifts/47/lookup", {}),
        ("PATCH", "/gifting/gifts/59", {"phase": "given"}),
        # The hidden envelope by its public id, and by its primary key (never a valid handle).
        ("POST", "/gifting/envelopes/hiddenEnvelopeFixture/gifts", {"gift_id": 47}),
        ("POST", "/gifting/envelopes/63/gifts", {"gift_id": 47}),
        ("POST", f"/gifting/occurrences/{occurrence.id}/roll-call/matches",
         {"gift_id": 47, "person_id": person_id}),
        ("POST", f"/gifting/occurrences/{occurrence.id}/roll-call/matches/59/undo",
         {"undo_token": "0" * 64}),
    ]
    missing = [
        normalize_error(await client.request(method, f"{BASE}{path}", json=body,
                                             headers=recipient_headers))
        for method, path, body in hidden_paths
    ]
    read_probes = hidden_paths[:4]
    async def direct_snapshot(probes, headers):
        return {
            path: normalize_error(await client.request(method, f"{BASE}{path}", json=body, headers=headers))
            for method, path, body in probes
        }

    buyer_direct_before = await direct_snapshot(read_probes, buyer_headers)
    for (_, path, _), (status, data) in zip(hidden_paths, missing, strict=True):
        assert status == (200 if path.startswith("/budgets") else 404), (path, data)

    entries = {}
    for kind, name in (("brands", "Quartz optics brand"), ("stores", "Quartz optics store")):
        response = await client.post(f"{BASE}/{kind}", headers=buyer_headers, json={"name": name})
        assert response.status_code == 201, response.text
        entries[kind] = response.json()["id"]

    surprise = Gift(
        id=47,
        name=TITLE,
        image_url=IMAGE,
        notes="Telescope tracking number 6417",
        price=Decimal("321.67"),
        purchaser_id=buyer_person.id,
        status=GiftStatus.PURCHASED,
        purchase_date=date(2026, 12, 1),
        brand_id=entries["brands"],
    )
    envelope = RecipientEnvelope(
        id=63, public_id="hiddenEnvelopeFixture", occurrence_id=occurrence.id,
        person_id=test_person.id,
    )
    incidental = RecipientEnvelope(occurrence_id=empty_event.id, person_id=second_recipient.id)
    incidental_planned = RecipientEnvelope(
        occurrence_id=occurrence.id, person_id=unplanned_recipient.id,
    )
    async_session.add_all([surprise, envelope, incidental, incidental_planned])
    await async_session.flush()
    async_session.add_all(
        [
            OccurrenceGift(envelope_id=incidental.id, gift_id=47, phase="considering"),
            OccurrenceGift(envelope_id=incidental_planned.id, gift_id=47, phase="considering"),
            GiftStore(gift_id=47, store_id=store.id),
            GiftStore(gift_id=47, store_id=entries["stores"]),
            GiftPerson(gift_id=47, person_id=person_id, role=GiftPersonRole.RECIPIENT),
            GiftPerson(gift_id=47, person_id=buyer_person.id, role=GiftPersonRole.CONTRIBUTOR),
            OccurrenceGift(
                id=59, envelope_id=envelope.id, gift_id=47, phase="bought", unit_price=surprise.price
            ),
            OccurrenceGift(
                envelope_id=second_envelope.id, gift_id=47, phase="considering", unit_price=surprise.price
            ),
            ActivityLog(
                action="GIFT_ADDED",
                actor_id=buyer.id,
                entity_type="gift",
                entity_id=47,
                entity_name=TITLE,
            ),
            Comment(content="Private quartz note 6417", author_id=buyer.id, parent_type="gift",
                    parent_id=47, visibility=CommentVisibility.private),
            Comment(content=TITLE, author_id=buyer.id, parent_type="gift", parent_id=47),
            ListItem(id=58, gift_id=47, list_id=list_id, price=surprise.price, status="idea"),
            ListItem(id=60, gift_id=47, list_id=idea_list.id, price=surprise.price, status="idea"),
            ActivityLog(
                action="STATUS_CHANGED",
                actor_id=buyer.id,
                entity_type="list_item",
                entity_id=58,
                entity_name=TITLE,
            ),
            Comment(content=TITLE, author_id=buyer.id, parent_type="list_item", parent_id=58),
            EntityBudget(
                occasion_id=occasion_id,
                entity_type="gift",
                entity_id=47,
                budget_amount=surprise.price,
            ),
        ]
    )
    await async_session.commit()
    (tmp_path / IMAGE.split("/")[-1]).write_bytes(b"synthetic image")

    recipient_socket, buyer_socket, preview_socket = AsyncMock(), AsyncMock(), AsyncMock()
    for socket, token in (
        (recipient_socket, recipient_token), (buyer_socket, buyer_token),
        (preview_socket, preview_token),
    ):
        manager.authenticate(socket, token)
        manager.subscribe(socket, f"list:{list_id}")
    try:
        response = await client.put(
            f"{BASE}/list-items/58/status", headers=buyer_headers, json={"status": "purchased"}
        )
        assert response.status_code == 200, response.text
        buyer_socket.send_json.assert_awaited_once()
        assert buyer_socket.send_json.await_args.args[0]["data"]["payload"]["gift_id"] == 47
        recipient_socket.send_json.assert_not_awaited()
        preview_socket.send_json.assert_not_awaited()
        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            response = await client.put(
                f"{BASE}/list-items/58/status", headers=buyer_headers, json={"status": "idea"}
            )
            assert response.status_code == 200, response.text
            with pytest.raises(AssertionError):
                recipient_socket.send_json.assert_not_awaited()
            assert recipient_socket.send_json.await_args.args[0]["data"]["payload"]["gift_id"] == 47
        response = await client.put(
            f"{BASE}/list-items/58/status", headers=buyer_headers, json={"status": "purchased"}
        )
        assert response.status_code == 200, response.text
    finally:
        manager.disconnect(recipient_socket)
        manager.disconnect(buyer_socket)
        manager.disconnect(preview_socket)

    assert {row["content"] for row in await get_json(
        client, "/comments?entity_type=gift&entity_id=47", buyer_headers
    )} == {"Private quartz note 6417", TITLE}
    assert (await client.get(IMAGE, headers={**buyer_headers, **media_headers})).content == b"synth"
    buyer_gift = await get_json(client, "/gifts/47", buyer_headers)
    assert (buyer_gift["name"], buyer_gift["image_url"], buyer_gift["notes"]) == (
        TITLE,
        IMAGE,
        surprise.notes,
    )
    assert Decimal(str(buyer_gift["price"])) == surprise.price
    assert buyer_gift["purchaser_id"] == buyer_person.id
    assert (await client.get(IMAGE, headers=buyer_headers)).content == b"synthetic image"
    assert (await client.head(IMAGE, headers=buyer_headers)).headers["content-length"] == "15"
    assert {row["id"] for row in await get_json(client, "/stores/recents", buyer_headers)} == {
        store.id, entries["stores"],
    }
    assert (await get_json(client, "/brands/recents", buyer_headers))[0]["id"] == entries["brands"]
    assert any(event["action"] == "VIEW_AS_STARTED" for event in
               (await get_json(client, "/activity", buyer_headers))["events"])
    assert (
        await client.get("/uploads/avatar.png", headers=recipient_headers)
    ).content == b"synthetic avatar"
    assert (await client.get(IMAGE)).status_code in (401, 403)
    assert (await get_json(client, "/activity", buyer_headers))["total"] == before["/activity"][
        "total"
    ] + 2
    assert (
        Decimal(
            (await get_json(client, "/gifting/budgets?year=2026", buyer_headers))["events"][0][
                "spent"
            ]
        )
        == surprise.price
    )

    placement = await async_session.scalar(select(OccurrenceGift.id).where(OccurrenceGift.id == 59))
    for phase in ("in_hand", "wrapped", "given"):
        result = await client.patch(
            f"{BASE}/gifting/gifts/{placement}", headers=buyer_headers, json={"phase": phase}
        )
        assert result.status_code == 200, result.text
        assert (await get_json(client, "/gifts/47", buyer_headers))["status"] == "received"
        assert (await client.get(f"{BASE}/gifts/47", headers=recipient_headers)).status_code == 404

    buyer_after = await snapshot(buyer_headers)
    store_path = f"/stores/{store.id}"
    person_budget_path = f"/persons/{person_id}/occasions/{occasion_id}/budget"
    assert (buyer_before[store_path]["gift_count"], buyer_after[store_path]["gift_count"]) == (0, 1)
    assert Decimal(buyer_before[person_budget_path]["recipient_spent"]) == 0
    assert Decimal(str(buyer_after[person_budget_path]["recipient_spent"])) == surprise.price
    after = await snapshot(recipient_headers)
    assert_same_snapshot(before, after)
    assert_same_snapshot(before, await snapshot(preview_headers))

    for path in paths:
        if path in metadata_paths:
            assert buyer_after[path] == buyer_before[path], path
            continue
        assert buyer_after[path] != buyer_before[path], f"Buyer fixture is insensitive for {path}"
        # Only this request runs with the visibility policy bypassed.
        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            leaked = await get_json(client, path, recipient_headers)
        assert leaked != before[path], f"Mutation escaped {path}"
        if path in (suggested_path, planned_path):
            assert leaked["people"] != before[path]["people"], path
            assert leaked["suggested_people"] != before[path]["suggested_people"], path
            assert all(
                row["person_id"] != person_id
                for row in leaked["people"] + leaked["suggested_people"]
            ), path

    buyer_direct_after = await direct_snapshot(read_probes, buyer_headers)
    for method, path, body in read_probes:
        assert buyer_direct_before[path] != buyer_direct_after[path], path
        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            leaked = await direct_snapshot([(method, path, body)], recipient_headers)
        expected = missing[hidden_paths.index((method, path, body))]
        assert leaked[path] != expected, f"Mutation escaped {path}"

    for method, request_headers in (("GET", {}), ("GET", media_headers), ("HEAD", {})):
        headers = {**recipient_headers, **request_headers}
        assert (await client.request(method, IMAGE, headers=headers)).status_code == 404
        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            leaked = await client.request(method, IMAGE, headers=headers)
        assert leaked.status_code == (206 if request_headers else 200), method
    assert (await client.head(IMAGE, headers=preview_headers)).status_code == 404
    assert [
        normalize_error(await client.request(method, f"{BASE}{path}", json=body,
                                             headers=recipient_headers))
        for method, path, body in hidden_paths
    ] == missing
    media_after = await client.get(IMAGE, headers=recipient_headers)
    assert media_before.status_code == media_after.status_code == 404
    assert media_before.json() == media_after.json()

    # An ordinary profile edit can attach a URL but cannot grant access to hidden bytes.
    assert (await client.put(f"{BASE}/persons/{person_id}", headers=recipient_headers,
                             json={"photo_url": IMAGE})).status_code == 200
    assert (await client.get(IMAGE, headers=recipient_headers)).status_code == 404
    assert (await client.head(IMAGE, headers=preview_headers)).status_code == 404

    reveal_path = f"{BASE}/gifts/47/reveal/{person_id}"
    assert (await client.post(reveal_path, headers=recipient_headers)).status_code == 404
    assert (await client.post(reveal_path, headers=preview_headers)).status_code == 403

    observer = User(email="reveal-observer@example.test", password_hash="unused")
    observer_person = Person(display_name="Synthetic observer")
    async_session.add_all([observer, observer_person])
    await async_session.flush()
    async_session.add(
        PersonBinding(user_id=observer.id, person_id=observer_person.id, verified=True)
    )
    await async_session.commit()
    observer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(observer.id)}"}
    assert (await client.post(reveal_path, headers=observer_headers)).status_code == 403

    # Receiving a gift is independent of who administers the household.
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", test_user.id)
    assert (await client.post(reveal_path, headers=recipient_headers)).status_code == 404
    assert (await client.post(reveal_path, headers=buyer_headers)).status_code == 204
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", buyer.id)
    assert (await get_json(client, "/gifts/47", recipient_headers))["name"] == TITLE
    assert (await client.get(IMAGE, headers=recipient_headers)).content == b"synthetic image"
    assert (await get_json(client, "/comments?entity_type=gift&entity_id=47",
                           preview_headers))[0]["content"] == TITLE


@pytest.mark.asyncio
async def test_claim_uniqueness_unbound_multi_recipient_and_undo(
    client,
    async_session,
    auth_service,
    auth_headers,
    test_person,
    test_list,
    test_user,
    monkeypatch,
):
    other_person = Person(display_name="Synthetic second recipient")
    other_user = User(email="another@example.test", password_hash="unused")
    async_session.add_all([other_person, other_user])
    await async_session.flush()
    other_headers = {
        "Authorization": f"Bearer {auth_service.create_access_token(user_id=other_user.id)}"
    }

    direct = Gift(name="Shared surprise")
    listed = Gift(name="List-only surprise")
    async_session.add_all([direct, listed])
    await async_session.flush()
    async_session.add_all(
        [
            GiftPerson(gift_id=direct.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT),
            GiftPerson(gift_id=direct.id, person_id=other_person.id, role=GiftPersonRole.RECIPIENT),
            ListItem(gift_id=listed.id, list_id=test_list.id),
        ]
    )
    await async_session.commit()
    route = f"{BASE}/person-bindings"
    first_id, other_id = test_person.id, other_person.id
    other_user_id = other_user.id
    direct_id, direct_name, listed_name = direct.id, direct.name, listed.name

    async def visible_names(headers):
        return {row["name"] for row in (await get_json(client, "/gifts", headers))["items"]}

    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", test_user.id)
    assert await visible_names(auth_headers) == set()
    assert (await client.post(f"{route}/{first_id}", headers=auth_headers,
                              json={"user_id": test_user.id})).status_code == 204
    assert (await client.post(f"{route}/{first_id}", headers=other_headers,
                              json={"user_id": other_user_id})).status_code == 403
    assert (await client.post(f"{route}/{other_id}", headers=auth_headers,
                              json={"user_id": test_user.id})).status_code == 409
    assert (await client.post(f"{route}/{other_id}", headers=auth_headers,
                              json={"user_id": other_user_id})).status_code == 204
    assert await visible_names(auth_headers) == set()
    assert await visible_names(other_headers) == {listed_name}

    # An unbound account stays conservative even after the recipients are verified.
    observer = User(email="observer@example.test", password_hash="unused")
    async_session.add(observer)
    await async_session.commit()
    observer_headers = {
        "Authorization": f"Bearer {auth_service.create_access_token(user_id=observer.id)}"
    }
    assert await visible_names(observer_headers) == set()
    assert (await client.delete(f"{route}/{first_id}", headers=other_headers)).status_code == 403
    assert (await client.delete(f"{route}/{first_id}", headers=auth_headers)).status_code == 204
    assert (await get_json(client, "/person-bindings", auth_headers))["viewer_person_id"] is None
    assert await visible_names(observer_headers) == set()

    direct = await async_session.get(Gift, direct_id)
    direct.status = GiftStatus.RECEIVED
    async_session.add_all([GiftReveal(gift_id=direct_id, person_id=person)
                           for person in (first_id, other_id)])
    await async_session.commit()
    assert await visible_names(auth_headers) == {direct_name}
    audit = await get_json(client, "/activity", auth_headers)
    assert {event["action"] for event in audit["events"]} == {"PERSON_CLAIMED", "PERSON_UNBOUND"}
    assert (
        next(event for event in audit["events"] if event["action"] == "PERSON_UNBOUND")["actor"][
            "id"
        ]
        == test_user.id
    )


@pytest.mark.asyncio
async def test_closet_snapshot_ignores_surprises_and_their_implicit_envelopes(
    client, async_session, auth_service, auth_headers, test_occasion, test_person, test_user, monkeypatch
):
    buyer = User(email="closet-buyer@example.test", password_hash="unused")
    child = Person(display_name="Synthetic child", birthdate=date(2017, 3, 1))
    buyer_person = Person(display_name="Synthetic planner")
    other = Person(display_name="Synthetic additional recipient")
    occurrence = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    visible = Gift(name="Visible puzzle", image_url=IMAGE, status=GiftStatus.SELECTED)
    mark_ref = "a" * 64 + ".png"
    visible.brand = Brand(name="Sample Workshop", name_key="sample workshop", mark_ref=mark_ref)
    monkeypatch.setattr(settings, "CATALOG_MARKS_ENABLED", True)
    async_session.add_all([buyer, child, buyer_person, other, occurrence, visible])
    await async_session.flush()
    child_envelope = RecipientEnvelope(
        occurrence_id=occurrence.id, person_id=child.id, count_allowance=5
    )
    async_session.add(child_envelope)
    await async_session.flush()
    placement = OccurrenceGift(
        envelope_id=child_envelope.id, gift_id=visible.id, unit_price=Decimal("11.50"), quantity=2
    )
    async_session.add(placement)
    await async_session.commit()

    buyer_headers = {
        "Authorization": f"Bearer {auth_service.create_access_token(user_id=buyer.id)}"
    }
    async_session.add_all([
        PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True),
        PersonBinding(user_id=buyer.id, person_id=buyer_person.id, verified=True),
    ])
    await async_session.commit()
    path = f"/gifting/occurrences/{occurrence.id}/closet"
    assert (await client.get(f"{BASE}{path}")).status_code in (401, 403)
    before = await get_json(client, path, auth_headers)
    assert [row["person_id"] for row in before["shelves"]] == [child.id, test_person.id]
    assert before["shelves"][0]["gifts"] == [
        {
            "id": placement.id,
            "state": "to_buy",
            "name": visible.name,
            "image_url": IMAGE,
            "brand": {
                "id": visible.brand_id,
                "name": "Sample Workshop",
                "domain": None,
                "mark_url": f"/catalog-marks/{mark_ref}",
            },
            "url": None,
            "price": "11.50",
            "quantity": 2,
        }
    ]
    assert before["shelves"][1] == {
        "person_id": test_person.id,
        "person_name": test_person.display_name,
        "photo_url": test_person.photo_url,
        "is_own": True,
        "gifts": [],
    }

    response = await client.post(
        f"{BASE}/gifting/ideas",
        headers=buyer_headers,
        json={
            "name": TITLE,
            "price": "321.67",
            "occurrence_id": occurrence.id,
            "person_id": test_person.id,
        },
    )
    assert response.status_code == 201, response.text
    surprise_id = response.json()["id"]
    implicit = RecipientEnvelope(occurrence_id=occurrence.id, person_id=other.id)
    async_session.add(implicit)
    await async_session.flush()
    async_session.add(
        OccurrenceGift(
            envelope_id=implicit.id,
            gift_id=surprise_id,
            phase="wrapped",
            unit_price=Decimal("321.67"),
        )
    )
    await async_session.commit()

    assert await get_json(client, path, auth_headers) == before
    monkeypatch.setattr(settings, "CATALOG_MARKS_ENABLED", False)
    without_marks = await get_json(client, path, auth_headers)
    assert without_marks["shelves"][0]["gifts"][0]["brand"] == {
        **before["shelves"][0]["gifts"][0]["brand"], "mark_url": None,
    }
    buyer_view = await get_json(client, path, buyer_headers)
    assert any(
        gift["name"] == TITLE and gift["state"] == "wrapped"
        for shelf in buyer_view["shelves"]
        for gift in shelf["gifts"]
    )


@pytest.mark.asyncio
async def test_private_placement_phase_cannot_change_visible_catalog_status(
    client, async_session, auth_service, buyer_headers, test_occasion, test_person, test_list, test_gift
):
    from app.models.list import ListVisibility

    observer = User(email="observer@example.test", password_hash="unused")
    observer_person = Person(display_name="Synthetic observer")
    async_session.add_all([observer, observer_person])
    test_list.visibility = ListVisibility.private
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add(event)
    await async_session.flush()
    envelope = RecipientEnvelope(occurrence_id=event.id, person_id=test_person.id)
    source = ListItem(gift_id=test_gift.id, list_id=test_list.id)
    async_session.add_all([envelope, source])
    await async_session.commit()
    observer_headers = {
        "Authorization": f"Bearer {auth_service.create_access_token(user_id=observer.id)}"
    }
    async_session.add(PersonBinding(user_id=observer.id, person_id=observer_person.id, verified=True))
    await async_session.commit()

    gift_path = f"/gifts/{test_gift.id}"
    before = await get_json(client, gift_path, observer_headers)
    placement = OccurrenceGift(envelope_id=envelope.id, gift_id=test_gift.id, source_list_item_id=source.id)
    async_session.add(placement)
    await async_session.commit()
    phase = await client.patch(
        f"{BASE}/gifting/gifts/{placement.id}", headers=buyer_headers, json={"phase": "wrapped"}
    )
    assert phase.status_code == 200, phase.text
    assert (await get_json(client, gift_path, buyer_headers))["status"] == "received"
    assert (await get_json(client, gift_path, observer_headers)) == before
    filtered = await get_json(client, "/gifts?statuses=received", observer_headers)
    assert test_gift.id not in {gift["id"] for gift in filtered["items"]}


@pytest.mark.asyncio
async def test_own_placement_does_not_control_received_gift_catalog_status(
    client, async_session, auth_service, buyer_headers, test_occasion, test_person, test_gift
):
    recipient = User(email="recipient@example.test", password_hash="unused")
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    test_gift.status = GiftStatus.RECEIVED
    async_session.add_all([recipient, event])
    await async_session.flush()
    envelope = RecipientEnvelope(occurrence_id=event.id, person_id=test_person.id, planned=True)
    async_session.add(envelope)
    await async_session.commit()

    recipient_headers = {
        "Authorization": f"Bearer {auth_service.create_access_token(user_id=recipient.id)}"
    }
    async_session.add(PersonBinding(user_id=recipient.id, person_id=test_person.id, verified=True))
    await async_session.commit()

    gift_path = f"/gifts/{test_gift.id}"
    paths = [gift_path, "/gifts", "/gifts?statuses=received", "/gifts?statuses=selected"]
    before = {path: await get_json(client, path, recipient_headers) for path in paths}
    assert before[gift_path]["status"] == "received"
    assert before[gift_path]["status_holidays"] == []
    assert [gift["id"] for gift in before["/gifts?statuses=received"]["items"]] == [test_gift.id]

    placed = await client.post(
        f"{BASE}/gifting/envelopes/{envelope.public_id}/gifts",
        headers=buyer_headers,
        json={"gift_id": test_gift.id},
    )
    assert placed.status_code == 201, placed.text
    assert placed.json()["phase"] == "considering"
    placement_id = placed.json()["placement_id"]
    assert (await client.get(f"{BASE}{gift_path}", headers=recipient_headers)).status_code == 404
    async_session.add(GiftReveal(gift_id=test_gift.id, person_id=test_person.id))
    await async_session.commit()
    assert_same_snapshot(
        before, {path: await get_json(client, path, recipient_headers) for path in paths}
    )
    buyer_view = await get_json(client, gift_path, buyer_headers)
    assert buyer_view["status"] == "selected"
    assert [holiday["id"] for holiday in buyer_view["status_holidays"]] == [event.id]
    selected = await get_json(client, "/gifts?statuses=selected", buyer_headers)
    assert [gift["id"] for gift in selected["items"]] == [test_gift.id]

    wrapped = await client.patch(
        f"{BASE}/gifting/gifts/{placement_id}", headers=buyer_headers, json={"phase": "wrapped"}
    )
    assert wrapped.status_code == 200, wrapped.text
    assert_same_snapshot(
        before, {path: await get_json(client, path, recipient_headers) for path in paths}
    )

    updated = await client.patch(
        f"{BASE}{gift_path}", headers=recipient_headers, json={"status": "purchased"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "purchased"
    assert updated.json()["status_holidays"] == []
    plan = await get_json(client, f"/gifting/occurrences/{event.id}", buyer_headers)
    assert plan["envelopes"][0]["gifts"][0]["phase"] == "wrapped"
    buyer_view = await get_json(client, gift_path, buyer_headers)
    assert buyer_view["status"] == "received"
    assert [holiday["id"] for holiday in buyer_view["status_holidays"]] == [event.id]



@pytest.mark.asyncio
async def test_uploaded_draft_media_belongs_to_uploader(
    client, async_session, auth_service, auth_headers, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    peer = User(email="upload-peer@example.test", password_hash="unused")
    async_session.add(peer)
    await async_session.commit()
    peer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(user_id=peer.id)}"}
    response = await client.post(f"{BASE}/upload/image", headers=auth_headers, files={
        "file": ("draft.png", b"synthetic draft", "image/png"),
    })
    assert response.status_code == 200, response.text
    key = response.json()["image_url"]
    assert (await client.get(key, headers=auth_headers)).content == b"synthetic draft"
    for headers, path in ((peer_headers, key), (peer_headers, "/uploads/missing.png")):
        status = await client.get(path, headers={**headers, "Range": "bytes=0-5"})
        assert (status.status_code, status.json()) == (404, {"detail": "Image not found"})
        assert (await client.head(path, headers=headers)).status_code == 404


@pytest.mark.asyncio
async def test_unverified_provenance_requires_a_non_recipient_claim(
    client, async_session, auth_service, auth_headers, test_person, test_user, monkeypatch
):
    recipient = User(email="other-recipient@example.test", password_hash="unused")
    originator = User(email="originator@example.test", password_hash="unused")
    async_session.add_all([recipient, originator])
    await async_session.flush()
    recipient_headers = {"Authorization": f"Bearer {auth_service.create_access_token(recipient.id)}"}
    originator_headers = {"Authorization": f"Bearer {auth_service.create_access_token(originator.id)}"}
    async_session.add(PersonBinding(user_id=recipient.id, person_id=test_person.id, verified=False))
    await async_session.commit()
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", test_user.id)

    created = await client.post(f"{BASE}/gifts", headers=originator_headers, json={
        "name": "Recorded creation", "person_ids": [test_person.id],
    })
    assert created.status_code == 201, created.text
    path = f"/gifts/{created.json()['id']}"
    assert (await get_json(client, path, originator_headers))["name"] == "Recorded creation"
    assert (await client.get(f"{BASE}{path}", headers=recipient_headers)).status_code == 404
    assert (await client.get(f"{BASE}{path}", headers=auth_headers)).status_code == 404

    bought = Gift(name="Recorded purchase")
    async_session.add(bought)
    await async_session.commit()
    path = f"/gifts/{bought.id}"
    purchase = await client.post(f"{BASE}{path}/mark-purchased", headers=auth_headers, json={
        "quantity_purchased": 1,
    })
    assert purchase.status_code == 200, purchase.text
    async_session.add(GiftPerson(
        gift_id=bought.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT
    ))
    await async_session.commit()
    assert (await client.get(f"{BASE}{path}", headers=auth_headers)).status_code == 404
    assert (await client.get(f"{BASE}{path}", headers=recipient_headers)).status_code == 404
    buyer_person = Person(display_name="Synthetic claimed buyer")
    async_session.add(buyer_person)
    await async_session.flush()
    async_session.add(PersonBinding(
        user_id=test_user.id, person_id=buyer_person.id, verified=False,
    ))
    await async_session.commit()
    assert (await get_json(client, path, auth_headers))["name"] == "Recorded purchase"

    # A legacy self-claim does not establish purchaser identity.
    legacy = Gift(name="Legacy person-only purchase", purchaser_id=test_person.id)
    async_session.add(legacy)
    await async_session.flush()
    async_session.add(GiftPerson(
        gift_id=legacy.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT
    ))
    await async_session.commit()
    assert (await client.get(f"{BASE}/gifts/{legacy.id}", headers=recipient_headers)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["delete", "reassign"])
async def test_wishlist_owner_can_remove_link_without_exposing_hidden_gift(
    client, async_session, auth_service, auth_headers, test_list, test_person, test_user, operation
):
    surprise = Gift(name="Only on this wishlist")
    other = Person(display_name="New wishlist recipient")
    peer = User(email="wishlist-peer@example.test", password_hash="unused")
    async_session.add_all([surprise, other, peer])
    await async_session.flush()
    buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(peer.id)}"}
    async_session.add(PersonBinding(
        user_id=test_user.id, person_id=test_person.id, verified=(operation == "reassign"),
    ))
    async_session.add(ListItem(gift_id=surprise.id, list_id=test_list.id))
    await async_session.commit()

    path = f"{BASE}/lists/{test_list.id}"
    gift_path = f"{BASE}/gifts/{surprise.id}"
    assert (await client.get(gift_path, headers=auth_headers)).status_code == 404
    if operation == "delete":
        assert (await client.delete(path, headers=buyer_headers)).status_code == 404
        assert (await client.delete(path, headers=auth_headers)).status_code == 204
        assert (await client.get(path, headers=auth_headers)).status_code == 404
    else:
        data = {"person_id": other.id}
        assert (await client.put(path, headers=buyer_headers, json=data)).status_code == 404
        result = await client.put(path, headers=auth_headers, json=data)
        assert result.status_code == 200, result.text
        assert result.json()["item_count"] == 0
        assert result.json()["person_id"] == other.id

    assert (await client.get(gift_path, headers=auth_headers)).status_code == 404
    async_session.add(GiftReveal(gift_id=surprise.id, person_id=test_person.id))
    if operation == "reassign":
        async_session.add(GiftReveal(gift_id=surprise.id, person_id=other.id))
    await async_session.commit()
    assert (await client.get(gift_path, headers=auth_headers)).status_code == 200


@pytest.mark.asyncio
async def test_gifting_action_mutations_on_hidden_match_and_undo(
    client, async_session, auth_headers, auth_service, test_person, test_occasion, monkeypatch
):
    buyer = User(email="match-buyer@example.test", password_hash="unused")
    buyer_person = Person(display_name="Match buyer")
    friend = Person(display_name="Match target")
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add_all([buyer, buyer_person, friend, event])
    await async_session.flush()
    envelope = RecipientEnvelope(occurrence_id=event.id, person_id=friend.id, planned=True)
    async_session.add_all([
        envelope,
        PersonBinding(user_id=buyer.id, person_id=buyer_person.id, verified=True),
    ])
    await async_session.commit()
    buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(buyer.id)}"}
    roll_call = f"/gifting/occurrences/{event.id}/roll-call"
    match_path = f"{BASE}{roll_call}/matches"
    place_path = f"{BASE}/gifting/envelopes/{envelope.public_id}/gifts"
    match_data = {"gift_id": 47, "person_id": friend.id}
    place_data = {"gift_id": 47}
    before = await get_json(client, roll_call, auth_headers)
    buyer_before = await get_json(client, roll_call, buyer_headers)
    for headers in (auth_headers, buyer_headers):
        assert (await client.post(match_path, headers=headers, json=match_data)).status_code == 404
        assert (await client.post(place_path, headers=headers, json=place_data)).status_code == 404

    gift = Gift(id=47, name=TITLE)
    async_session.add(gift)
    await async_session.flush()
    async_session.add(GiftRecipientHold(gift_id=47, person_id=test_person.id))
    await async_session.commit()

    assert await get_json(client, roll_call, auth_headers) == before
    assert await get_json(client, roll_call, buyer_headers) != buyer_before
    assert (await client.post(match_path, headers=auth_headers, json=match_data)).status_code == 404
    buyer_match = await client.post(match_path, headers=buyer_headers, json=match_data)
    assert buyer_match.status_code == 201, buyer_match.text
    receipt = buyer_match.json()
    undo = f"{match_path}/{receipt['placement_id']}/undo"
    assert (await client.post(
        undo, headers=buyer_headers, json={"undo_token": receipt["undo_token"]},
    )).status_code == 200

    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        recipient_match = await client.post(match_path, headers=auth_headers, json=match_data)
    assert recipient_match.status_code == 201, recipient_match.text
    receipt = recipient_match.json()
    undo = f"{match_path}/{receipt['placement_id']}/undo"
    phase_path = f"{BASE}/gifting/gifts/{receipt['placement_id']}"
    undo_data = {"undo_token": receipt["undo_token"]}
    phase_data = {"phase": "considering"}
    assert (await client.post(undo, headers=auth_headers, json=undo_data)).status_code == 404
    assert (await client.patch(phase_path, headers=auth_headers, json=phase_data)).status_code == 404
    assert (await client.patch(phase_path, headers=buyer_headers, json=phase_data)).status_code == 200
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        assert (await client.patch(phase_path, headers=auth_headers, json=phase_data)).status_code == 200
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        assert (await client.post(undo, headers=auth_headers, json=undo_data)).status_code == 200

    assert (await client.post(place_path, headers=auth_headers, json=place_data)).status_code == 404
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        result = await client.post(place_path, headers=auth_headers, json=place_data)
    assert result.status_code == 201, result.text


@pytest.mark.asyncio
async def test_capture_does_not_disclose_its_generated_list(
    client, auth_headers, async_session, auth_service, test_person, monkeypatch
):
    buyer = User(email="capture-buyer@example.test", password_hash="unused")
    async_session.add(buyer)
    await async_session.commit()
    buyer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(buyer.id)}"}
    before = await get_json(client, "/lists", auth_headers)
    assert before == await get_json(client, "/lists", buyer_headers)

    capture = await client.post(f"{BASE}/gifting/ideas", headers=buyer_headers, json={
        "name": TITLE, "person_id": test_person.id, "kind": "wishlist",
    })
    assert capture.status_code == 201, capture.text
    [generated] = (await get_json(client, "/lists", buyer_headers))["items"]
    assert generated["item_count"] == 1
    assert await get_json(client, "/lists", auth_headers) == before
    detail = f"{BASE}/lists/{generated['id']}"
    assert (await client.get(detail, headers=buyer_headers)).status_code == 200
    assert (await client.get(detail, headers=auth_headers)).status_code == 404
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        assert await get_json(client, "/lists", auth_headers) != before
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        assert (await client.get(detail, headers=auth_headers)).status_code == 200


async def bind_wish_household(async_session, auth_service, recipient, person, *, linked=True):
    buyer = User(email="wish-buyer@example.test", password_hash="unused")
    buyer_person = Person(display_name="Synthetic wish buyer")
    async_session.add_all([buyer, buyer_person])
    await async_session.flush()
    async_session.add(PersonBinding(user_id=buyer.id, person_id=buyer_person.id, verified=True))
    if linked:
        async_session.add(PersonBinding(user_id=recipient.id, person_id=person.id, verified=True))
    await async_session.commit()
    token = auth_service.create_access_token(buyer.id)
    return buyer, buyer_person, {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entry_point", "linked"), [("catalog", True), ("capture", True), ("catalog", False)]
)
async def test_creator_wish_snapshot_survives_buyer_purchase_and_placement(
    client, async_session, auth_service, auth_headers, test_person, test_user, test_list,
    test_occasion, monkeypatch, tmp_path, entry_point, linked,
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    original_image = "/uploads/" + "a" * 32 + ".png"
    (tmp_path / original_image.rsplit("/", 1)[1]).write_bytes(b"creator wish image")
    buyer, buyer_person, buyer_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person, linked=linked
    )
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    buyer_list = List(
        name="Shared event plans", user_id=buyer.id, type=ListType.ideas,
        visibility=ListVisibility.family,
    )
    async_session.add_all([event, buyer_list])
    await async_session.flush()
    envelope = RecipientEnvelope(occurrence_id=event.id, person_id=test_person.id, planned=True)
    async_session.add(envelope)
    await async_session.commit()

    if entry_point == "catalog":
        created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
            "name": "Synthetic own wish", "person_ids": [test_person.id],
            "notes": "My original wish note", "status": "selected", "price": 42,
            "image_url": original_image,
        })
        assert created.status_code == 201, created.text
        gift_id = created.json()["id"]
        list_id = test_list.id
        item = await client.post(f"{BASE}/lists/{list_id}/items", headers=auth_headers, json={
            "gift_id": gift_id, "status": "selected", "notes": "My list note",
        })
        assert item.status_code == 201, item.text
        item_id = item.json()["id"]
        original_status = "selected"
    else:
        created = await client.post(f"{BASE}/gifting/ideas", headers=auth_headers, json={
            "name": "Synthetic own wish", "person_id": test_person.id, "kind": "wishlist",
            "price": 42,
        })
        assert created.status_code == 201, created.text
        gift_id = created.json()["id"]
        [item] = (await get_json(client, f"/gifts/{gift_id}", auth_headers))["list_items"]
        item_id, list_id = item["id"], item["list_id"]
        original_status = "idea"

    gift_path = f"/gifts/{gift_id}"
    closet_path = f"/gifting/occurrences/{event.id}/closet"
    comments_path = f"/comments?entity_type=gift&entity_id={gift_id}"
    item_comments_path = f"/comments?entity_type=list_item&entity_id={item_id}"
    paths = [
        gift_path, "/gifts", f"/gifts?statuses={original_status}", "/gifts?statuses=purchased",
        "/gifts?search=Synthetic%20own%20wish", "/gifts?search=Buyer%20renamed",
        f"/gifts/linked-to-person/{test_person.id}",
        closet_path, "/gifting/occurrences", f"/gifting/occurrences/{event.id}",
        f"/gifting/people/{test_person.id}", "/gifting/ideas",
        "/lists", f"/lists/{list_id}", f"/lists/{list_id}/items",
        f"/lists/{buyer_list.id}", f"/lists/{buyer_list.id}/items",
        comments_path, item_comments_path,
    ]

    async def snapshot(headers):
        return {path: await get_json(client, path, headers) for path in paths}

    for parent_type, parent_id in (("gift", gift_id), ("list_item", item_id)):
        result = await client.post(f"{BASE}/comments", headers=auth_headers, json={
            "entity_type": parent_type, "entity_id": parent_id, "content": "My wish comment",
        })
        assert result.status_code == 201, result.text
    before = await snapshot(auth_headers)
    buyer_before = await snapshot(buyer_headers)
    for path in (comments_path, item_comments_path):
        assert [comment["content"] for comment in before[path]] == ["My wish comment"]
    if entry_point == "catalog":
        assert (await client.get(original_image, headers=auth_headers)).content == b"creator wish image"
    assert (await client.get(IMAGE, headers=auth_headers)).status_code == 404
    assert before[gift_path]["status"] == original_status
    assert before[gift_path]["notes"] == ("My original wish note" if entry_point == "catalog" else None)
    assert before[f"/lists/{list_id}/items"][0]["status"] == original_status
    assert all(not shelf["gifts"] for shelf in before[closet_path]["shelves"])

    recipient_socket, buyer_socket = AsyncMock(), AsyncMock()
    for socket, headers in ((recipient_socket, auth_headers), (buyer_socket, buyer_headers)):
        manager.authenticate(socket, headers["Authorization"].split()[1])
        manager.subscribe(socket, f"list:{list_id}")
    try:
        (tmp_path / IMAGE.rsplit("/", 1)[1]).write_bytes(b"buyers surprise image")
        result = await client.patch(f"{BASE}{gift_path}", headers=buyer_headers, json={
            "image_url": IMAGE,
            "name": "Buyer renamed the wish", "notes": "Buyer surprise note", "status": "purchased",
            "purchase_date": "2026-12-04", "sale_price": 23, "purchaser_id": buyer_person.id,
        })
        assert result.status_code == 200, result.text
        result = await client.put(
            f"{BASE}/list-items/{item_id}/status", headers=buyer_headers, json={"status": "purchased"}
        )
        assert result.status_code == 200, result.text
        buyer_socket.send_json.assert_awaited_once()
        recipient_socket.send_json.assert_not_awaited()
        result = await client.put(f"{BASE}/list-items/{item_id}/assign", headers=buyer_headers, json={
            "assigned_to_id": buyer.id,
        })
        assert result.status_code == 200, result.text
        result = await client.post(f"{BASE}/lists/{buyer_list.id}/items", headers=buyer_headers, json={
            "gift_id": gift_id, "status": "purchased", "assigned_to": buyer.id,
        })
        assert result.status_code == 201, result.text
        placed = await client.post(
            f"{BASE}/gifting/envelopes/{envelope.public_id}/gifts",
            headers=buyer_headers, json={"gift_id": gift_id},
        )
        assert placed.status_code == 201, placed.text
        placement = placed.json()["placement_id"]
        result = await client.patch(
            f"{BASE}/gifting/gifts/{placement}", headers=buyer_headers, json={"phase": "bought"}
        )
        assert result.status_code == 200, result.text
        for parent_type, parent_id in (("gift", gift_id), ("list_item", item_id)):
            result = await client.post(f"{BASE}/comments", headers=buyer_headers, json={
                "entity_type": parent_type, "entity_id": parent_id, "content": "Buyer surprise comment",
            })
            assert result.status_code == 201, result.text

        recipient_socket.send_json.assert_not_awaited()
        assert_same_snapshot(before, await snapshot(auth_headers))
        if entry_point == "catalog":
            assert (await client.get(original_image, headers=auth_headers)).content == b"creator wish image"
        for method, extra_headers, expected in (
            ("GET", {}, 200), ("HEAD", {}, 200), ("GET", {"Range": "bytes=0-4"}, 206),
        ):
            inaccessible = await client.request(method, IMAGE, headers={**auth_headers, **extra_headers})
            visible = await client.request(method, IMAGE, headers={**buyer_headers, **extra_headers})
            assert inaccessible.status_code == 404
            assert visible.status_code == expected
        buyer_after = await snapshot(buyer_headers)
        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            assert (await client.get(IMAGE, headers=auth_headers)).content == b"buyers surprise image"
            assert (await client.head(IMAGE, headers=auth_headers)).status_code == 200
            assert (await client.get(
                IMAGE, headers={**auth_headers, "Range": "bytes=0-4"}
            )).status_code == 206
            bypass = await snapshot(auth_headers)
            for path in paths:
                assert buyer_after[path] != buyer_before[path], f"Buyer fixture missed {path}"
                assert bypass[path] != before[path], f"Visibility mutation missed {path}"
            for status in ("selected", "purchased"):
                result = await client.put(
                    f"{BASE}/list-items/{item_id}/status", headers=buyer_headers, json={"status": status}
                )
                assert result.status_code == 200, result.text
            assert recipient_socket.send_json.await_args.args[0]["data"]["payload"]["status"] == "purchased"
    finally:
        manager.disconnect(recipient_socket)
        manager.disconnect(buyer_socket)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provenance", "linked"),
    [
        ("patch", True), ("mark-purchased", True), ("purchaser", True), ("creator", True),
        ("patch", False), ("mark-purchased", False), ("purchaser", False), ("creator", False),
    ],
)
async def test_targeting_an_unlinked_idea_conceals_it_from_the_recipient(
    client, async_session, auth_service, auth_headers, test_person, test_user, provenance, linked,
    monkeypatch,
):
    _, _, buyer_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person, linked=linked
    )
    if provenance == "mark-purchased" and linked:
        binding = await async_session.get(PersonBinding, test_user.id)
        binding.verified = False
        await async_session.commit()
    creator_headers = auth_headers if provenance == "creator" else buyer_headers
    created = await client.post(f"{BASE}/gifts", headers=creator_headers, json={"name": "Unlinked idea"})
    assert created.status_code == 201, created.text
    path = f"/gifts/{created.json()['id']}"
    if provenance == "patch":
        wrote = await client.patch(f"{BASE}{path}", headers=auth_headers, json={"status": "purchased"})
    elif provenance == "mark-purchased":
        wrote = await client.post(f"{BASE}{path}/mark-purchased", headers=auth_headers, json={
            "quantity_purchased": 1,
        })
    elif provenance == "purchaser":
        wrote = await client.patch(f"{BASE}{path}", headers=auth_headers, json={
            "purchaser_id": test_person.id,
        })
    else:
        wrote = await client.get(f"{BASE}{path}", headers=auth_headers)
    assert wrote.status_code == 200, wrote.text
    targeted = await client.patch(f"{BASE}{path}", headers=buyer_headers, json={
        "person_ids": [test_person.id],
    })
    assert targeted.status_code == 200, targeted.text
    assert (await client.get(f"{BASE}{path}", headers=auth_headers)).status_code == 404
    assert (await get_json(client, path, buyer_headers))["name"] == "Unlinked idea"
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        assert (await get_json(client, path, auth_headers))["name"] == "Unlinked idea"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["edit", "status", "delete"])
async def test_own_wish_writes_are_independent_of_buyer_state(
    client, async_session, auth_service, auth_headers, test_person, test_user, test_list,
    test_occasion, monkeypatch, operation,
):
    buyer, buyer_person, buyer_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person
    )
    created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
        "name": "My wish", "person_ids": [test_person.id], "notes": "My notes",
    })
    assert created.status_code == 201, created.text
    gift_id = created.json()["id"]
    list_path = f"/lists/{test_list.id}/items"
    added = await client.post(f"{BASE}{list_path}", headers=auth_headers, json={
        "gift_id": gift_id, "notes": "My list notes",
    })
    assert added.status_code == 201, added.text
    item_id = added.json()["id"]
    gift_path = f"/gifts/{gift_id}"
    item_path = f"/list-items/{item_id}"
    comment_path = f"/comments?entity_type=gift&entity_id={gift_id}"
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add(event)
    await async_session.flush()
    envelope = RecipientEnvelope(occurrence_id=event.id, person_id=test_person.id, planned=True)
    async_session.add(envelope)
    await async_session.commit()

    async def invalid_writes(headers):
        patch = await client.patch(f"{BASE}{gift_path}", headers=headers, json={
            "status": "purchased", "occurrence_id": event.id,
        })
        status = await client.put(f"{BASE}{item_path}/status", headers=headers, json={
            "status": "purchased",
        })
        errors = []
        for response in (patch, status):
            body = response.json()
            assert body["error"].pop("trace_id")
            errors.append((response.status_code, body))
        return errors

    errors_before = await invalid_writes(auth_headers)
    assert [code for code, _ in errors_before] == [400, 400]
    if operation == "delete":
        # Delete a pristine projection, then exercise the same operation on the bought wish.
        pristine = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
            "name": "Pristine wish", "person_ids": [test_person.id],
        })
        pristine_path = f"{BASE}/gifts/{pristine.json()['id']}"
        removed = await client.delete(pristine_path, headers=auth_headers)
        assert (removed.status_code, removed.content) == (204, b"")
        assert (await client.get(pristine_path, headers=auth_headers)).status_code == 404

    bought = await client.patch(f"{BASE}{gift_path}", headers=buyer_headers, json={
        "status": "purchased", "sale_price": 17, "purchase_date": "2026-12-04",
        "purchaser_id": buyer_person.id, "notes": "Buyer notes",
    })
    assert bought.status_code == 200, bought.text
    status = await client.put(f"{BASE}{item_path}/status", headers=buyer_headers, json={
        "status": "purchased",
    })
    assert status.status_code == 200, status.text
    assigned = await client.put(f"{BASE}{item_path}/assign", headers=buyer_headers, json={
        "assigned_to_id": buyer.id,
    })
    assert assigned.status_code == 200, assigned.text
    placed = await client.post(
        f"{BASE}/gifting/envelopes/{envelope.public_id}/gifts", headers=buyer_headers,
        json={"gift_id": gift_id},
    )
    assert placed.status_code == 201, placed.text
    comment = await client.post(f"{BASE}/comments", headers=buyer_headers, json={
        "entity_type": "gift", "entity_id": gift_id, "content": "Buyer comment",
    })
    assert comment.status_code == 201, comment.text
    assert await invalid_writes(auth_headers) == errors_before

    paths = [gift_path, list_path, comment_path, f"/gifting/occurrences/{event.id}/closet"]
    buyer_before = {path: await get_json(client, path, buyer_headers) for path in paths}
    if operation == "edit":
        edited = await client.patch(f"{BASE}{gift_path}", headers=auth_headers, json={
            "name": "Corrected wish", "url": "https://example.test/wish", "notes": "My revised notes",
        })
        assert edited.status_code == 200, edited.text
        view = edited.json()
        assert view == await get_json(client, gift_path, auth_headers)
        assert (view["name"], view["url"], view["notes"]) == (
            "Corrected wish", "https://example.test/wish", "My revised notes",
        )
        assert view["status"] == view["list_items"][0]["status"] == "idea"
        assert view["purchase_date"] is view["sale_price"] is view["purchaser_id"] is None
        assert view["holiday_placement_ids"] == []
    elif operation == "status":
        result = await client.put(f"{BASE}{item_path}/status", headers=auth_headers, json={
            "status": "selected",
        })
        assert result.status_code == 200, result.text
        [listed] = await get_json(client, list_path, auth_headers)
        assert result.json() == {field: listed[field] for field in result.json()}
        assert result.json()["status"] == "selected"
        assert result.json()["assigned_to"] is None
        assert result.json()["notes"] == "My list notes"
        assert (await get_json(client, gift_path, auth_headers))["list_items"][0]["status"] == "selected"
    else:
        removed = await client.delete(f"{BASE}{gift_path}", headers=auth_headers)
        assert (removed.status_code, removed.content) == (204, b"")
        assert (await client.get(f"{BASE}{gift_path}", headers=auth_headers)).status_code == 404
        assert (await client.delete(f"{BASE}{gift_path}", headers=auth_headers)).status_code == 404
        assert await get_json(client, list_path, auth_headers) == []

    assert buyer_before == {path: await get_json(client, path, buyer_headers) for path in paths}
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        if operation == "edit":
            receipt = await client.patch(f"{BASE}{gift_path}", headers=auth_headers, json={})
            assert receipt.json()["notes"] == "Buyer notes"
            assert receipt.json()["purchaser_id"] == buyer_person.id
        elif operation == "status":
            receipt = await client.put(f"{BASE}{item_path}/status", headers=auth_headers, json={
                "status": "selected",
            })
            assert receipt.json()["assigned_to"] == buyer.id
        else:
            assert (await client.delete(f"{BASE}{gift_path}", headers=auth_headers)).status_code == 204
            assert (await client.get(f"{BASE}{gift_path}", headers=buyer_headers)).status_code == 404


@pytest.mark.asyncio
async def test_editing_wish_image_cannot_authorize_a_buyer_upload(
    client, async_session, auth_service, auth_headers, test_person, test_user, monkeypatch, tmp_path,
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    _, _, buyer_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person,
    )
    created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
        "name": "Wish with a photo", "person_ids": [test_person.id],
    })
    assert created.status_code == 201, created.text
    path = f"{BASE}/gifts/{created.json()['id']}"
    uploaded = await client.post(f"{BASE}/upload/image", headers=buyer_headers, files={
        "file": ("buyer.png", b"hidden buyer photo", "image/png"),
    })
    assert uploaded.status_code == 200, uploaded.text
    buyer_image = uploaded.json()["image_url"]
    for image in ("/uploads/missing.png", buyer_image):
        rejected = await client.patch(path, headers=auth_headers, json={"image_url": image})
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["error"]["message"] == "Choose an image uploaded by your account"

    attached = await client.patch(path, headers=buyer_headers, json={"image_url": buyer_image})
    assert attached.status_code == 200, attached.text
    rejected = await client.patch(path, headers=auth_headers, json={"image_url": buyer_image})
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["error"]["message"] == "Choose an image uploaded by your account"
    assert (await client.get(buyer_image, headers=auth_headers)).status_code == 404

    uploaded = await client.post(f"{BASE}/upload/image", headers=auth_headers, files={
        "file": ("creator.png", b"creator photo", "image/png"),
    })
    assert uploaded.status_code == 200, uploaded.text
    creator_image = uploaded.json()["image_url"]
    edited = await client.patch(path, headers=auth_headers, json={"image_url": creator_image})
    assert edited.status_code == 200, edited.text
    assert edited.json()["image_url"] == creator_image
    assert (await client.get(creator_image, headers=auth_headers)).content == b"creator photo"
    assert (await client.get(path, headers=buyer_headers)).json()["image_url"] == buyer_image


@pytest.mark.asyncio
@pytest.mark.parametrize("linked", [True, False])
async def test_adding_plain_gift_to_own_wishlist_keeps_the_creator_view(
    client, async_session, auth_service, auth_headers, test_person, test_user, test_list,
    monkeypatch, linked,
):
    buyer, _, buyer_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person, linked=linked,
    )
    person_id = test_person.id
    created = await client.post(f"{BASE}/gifts", headers=auth_headers, json={
        "name": "Plain gift", "notes": "Creator note",
    })
    assert created.status_code == 201, created.text
    gift_id = created.json()["id"]
    gift_path = f"/gifts/{gift_id}"
    list_path = f"/lists/{test_list.id}/items"
    changed = await client.patch(f"{BASE}{gift_path}", headers=buyer_headers, json={
        "notes": "Buyer note", "status": "purchased", "sale_price": 17,
    })
    assert changed.status_code == 200, changed.text
    if not linked:
        hidden_entry = await client.post(f"{BASE}{list_path}", headers=buyer_headers, json={
            "gift_id": gift_id, "status": "purchased", "assigned_to": buyer.id, "notes": "Buyer item",
        })
        assert hidden_entry.status_code == 201, hidden_entry.text
        assert (await client.get(f"{BASE}{gift_path}", headers=auth_headers)).status_code == 404

    added = await client.post(f"{BASE}{list_path}", headers=auth_headers, json={
        "gift_id": gift_id, "notes": "Creator list note", "assigned_to": buyer.id,
    })
    assert added.status_code == 201, added.text
    [listed] = await get_json(client, list_path, auth_headers)
    assert added.json() == {field: listed[field] for field in added.json()}
    assert listed["assigned_to"] is None
    assert listed["notes"] == "Creator list note"
    view = await get_json(client, gift_path, auth_headers)
    assert view["name"] == "Plain gift"
    assert view["notes"] == "Creator note"
    assert view["status"] == "idea"
    assert view["sale_price"] is None
    assert view["list_items"][0]["id"] == added.json()["id"]
    duplicate = await client.post(f"{BASE}{list_path}", headers=auth_headers, json={"gift_id": gift_id})
    assert duplicate.status_code == 400, duplicate.text
    assert duplicate.json()["error"]["message"] == "This gift is already in the list"
    if not linked:
        entries = await get_json(client, list_path, buyer_headers)
        original = hidden_entry.json()
        buyer_row = next(entry for entry in entries if entry["id"] == original["id"])
        assert original == {field: buyer_row[field] for field in original}
        assert buyer_row["id"] != listed["id"]
    surprise = await client.post(f"{BASE}/gifts", headers=buyer_headers, json={
        "name": "Separate surprise", "person_ids": [person_id],
    })
    assert surprise.status_code == 201, surprise.text
    other_gift = {"gift_id": surprise.json()["id"]}
    blocked = await client.post(f"{BASE}{list_path}", headers=auth_headers, json=other_gift)
    assert blocked.status_code == 404, blocked.text
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        assert (await get_json(client, gift_path, auth_headers))["notes"] == "Buyer note"
        allowed = await client.post(f"{BASE}{list_path}", headers=auth_headers, json=other_gift)
        assert allowed.status_code == 201, allowed.text


@pytest.mark.asyncio
async def test_legacy_reveal_candidates_are_owner_only_and_stay_concealed(
    client, async_session, auth_service, auth_headers, test_person, test_user, monkeypatch,
):
    buyer, _, buyer_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person
    )
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", buyer.id)
    gift = Gift(name="Legacy in-hand wish", status=GiftStatus.RECEIVED, legacy_reveal_candidate=True)
    async_session.add(gift)
    await async_session.flush()
    async_session.add(GiftPerson(gift_id=gift.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT))
    await async_session.commit()
    path = "/gifts/legacy-reveal-candidates"
    assert (await client.get(f"{BASE}{path}", headers=auth_headers)).status_code == 403
    assert await get_json(client, path, buyer_headers) == [{
        "gift_id": gift.id, "person_id": test_person.id,
        "gift_name": "Legacy in-hand wish", "person_name": test_person.display_name,
    }]
    assert (await client.get(f"{BASE}/gifts/{gift.id}", headers=auth_headers)).status_code == 404
    assert (await client.post(
        f"{BASE}/gifts/{gift.id}/reveal/{test_person.id}", headers=buyer_headers
    )).status_code == 204
    assert await get_json(client, path, buyer_headers) == []
    assert (await get_json(client, f"/gifts/{gift.id}", auth_headers))["status"] == "received"

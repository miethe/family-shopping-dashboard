"""Legacy reveal decisions on a migrated PostgreSQL database, with separate sessions.

Point TEST_LEGACY_REVEAL_POSTGRES_URL at an empty scratch database whose role may create
and drop its own databases. Each test migrates a fresh database with ``alembic upgrade head``.
Invented household data only.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import date
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.exceptions import AppException, NotFoundError
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import (
    GiftRecipientHold,
    GiftReveal,
    GiftRevealKeep,
    LegacyRevealReview,
)
from app.models.list import List, ListType, ListVisibility
from app.models.list_item import ListItem
from app.models.occasion import Occasion, OccasionType
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User
from app.repositories import gift_visibility
from app.repositories.gift import GiftRepository
from app.repositories.gifting import GiftingRepository
from app.repositories.gift_visibility import decide_legacy_reveal, scope_gift_reads
from app.repositories.list import ListRepository
from app.schemas.gifting import QuickMatch, UndoMatch
from app.services.gifting import GiftingService

URL = os.environ.get("TEST_LEGACY_REVEAL_POSTGRES_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not URL, reason="Requires an empty disposable PostgreSQL database"),
]


@pytest_asyncio.fixture
async def engine():
    assert URL and URL.startswith("postgresql+psycopg://")
    parent = create_async_engine(make_url(URL), hide_parameters=True, isolation_level="AUTOCOMMIT")
    database = f"confetti_reveal_{uuid4().hex}"  # local, safe identifier characters only
    location, separator, query = URL.partition("?")
    authority, _, _ = location.rpartition("/")
    trial_url = f"{authority}/{database}{separator}{query}"
    trial = create_async_engine(trial_url, hide_parameters=True)
    created = False
    try:
        async with parent.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{database}" TEMPLATE template0'))
            created = True
        migration = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=Path(__file__).parents[2],
            env={**os.environ, "DATABASE_URL": trial_url},
            capture_output=True, text=True, timeout=180,
        )
        assert migration.returncode == 0, migration.stderr
        yield trial
    finally:
        try:
            await trial.dispose()
            if created:
                async with parent.connect() as conn:
                    await conn.execute(text(f'DROP DATABASE "{database}" WITH (FORCE)'))
        finally:
            await parent.dispose()


@pytest_asyncio.fixture
async def scene(engine):
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as s:
        owner = User(email="owner@example.test", password_hash="unused")
        owner_person = Person(display_name="Sample Owner")
        robin = Person(display_name="Sample Robin")
        s.add_all([owner, owner_person, robin])
        await s.flush()
        s.add(PersonBinding(user_id=owner.id, person_id=owner_person.id, verified=True))
        gift = Gift(name="Invented kite", status=GiftStatus.RECEIVED, legacy_reveal_candidate=True)
        s.add(gift)
        await s.flush()
        s.add(GiftPerson(gift_id=gift.id, person_id=robin.id, role=GiftPersonRole.RECIPIENT))
        await s.commit()
        return {"sessions": sessions, "owner": owner.id, "owner_person": owner_person.id,
                "gift": gift.id, "person": robin.id}


async def decide(scene, decision):
    async with scene["sessions"]() as s:
        scope_gift_reads(s, scene["owner"])
        await decide_legacy_reveal(
            s, scene["gift"], scene["person"], scene["owner"], reveal=decision == "reveal"
        )


async def state(scene):
    async with scene["sessions"]() as s:
        async def n(model):
            return await s.scalar(select(func.count()).select_from(model))
        return {
            "reveals": await n(GiftReveal), "keeps": await n(GiftRevealKeep),
            "audit": [r for r in await s.scalars(
                select(LegacyRevealReview.decision).order_by(LegacyRevealReview.id))],
        }


@asynccontextmanager
async def holding(scene):
    """A separate session holding the gift row lock the way detach does (FOR UPDATE)."""
    holder = scene["sessions"]()
    try:
        await holder.execute(text("SELECT id FROM gifts WHERE id = :id FOR UPDATE"), {"id": scene["gift"]})
        yield holder
    finally:
        await holder.rollback()
        await holder.close()


@asynccontextmanager
async def decision_holding(scene):
    """A separate session holding exactly the lock a decision takes, mid-transaction."""
    holder = scene["sessions"]()
    try:
        scope_gift_reads(holder, scene["owner"])
        await gift_visibility._lock_visible_pair(
            holder, scene["gift"], scene["person"], candidate_only=True
        )
        yield holder
    finally:
        await holder.rollback()
        await holder.close()


@asynccontextmanager
async def running(*coroutines):
    """Start tasks; on any exit cancel the unfinished ones and await them all."""
    pending = [asyncio.create_task(c) for c in coroutines]
    try:
        yield pending
    finally:
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


async def wait_until_blocked(holder, count):
    query = text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND wait_event_type = 'Lock'"
    )
    async with asyncio.timeout(15):
        while True:
            # Activity stats are snapshotted per transaction; refresh before each read.
            await holder.execute(text("SELECT pg_stat_clear_snapshot()"))
            if await holder.scalar(query) >= count:
                return
            await asyncio.sleep(0.02)


async def test_concurrent_decisions_on_one_pair_store_exactly_one(scene):
    async with holding(scene) as holder:
        async with running(*(decide(scene, d) for d in ("reveal", "keep_hidden", "reveal"))) as attempts:
            await wait_until_blocked(holder, 3)
            await holder.rollback()
            results = await asyncio.wait_for(asyncio.gather(*attempts, return_exceptions=True), 30)
    final = await state(scene)
    assert final["reveals"] == 1 and final["keeps"] == 0, (results, final)
    keep_result = results[1]
    if isinstance(keep_result, AppException):  # keep ran after a reveal
        assert keep_result.code == "ALREADY_REVEALED"
        assert final["audit"] == ["reveal"]
    else:  # keep ran first, then the reveal cleared it
        assert keep_result is None
        assert final["audit"] == ["keep_hidden", "reveal"]
    assert results[0] is None and results[2] is None


async def test_recipient_detached_while_waiting_for_lock_persists_nothing(scene):
    async with holding(scene) as holder:
        async with running(decide(scene, "reveal")) as (attempt,):
            await wait_until_blocked(holder, 1)
            async with scene["sessions"]() as detacher:
                await detacher.execute(delete(GiftPerson).where(
                    GiftPerson.gift_id == scene["gift"], GiftPerson.person_id == scene["person"]))
                await detacher.commit()
            await holder.rollback()
            with pytest.raises(NotFoundError):
                await asyncio.wait_for(attempt, 30)
    assert await state(scene) == {"reveals": 0, "keeps": 0, "audit": []}


async def test_privacy_hold_insert_does_not_wait_on_a_decision_lock(scene):
    """A recipient's own list change inserts a hold (FK key-share on the gift row). It must
    not queue behind a decision, or its latency would reveal that a decision is running."""
    async with decision_holding(scene):
        async with scene["sessions"]() as recipient:
            await recipient.execute(text("SET LOCAL lock_timeout = '3s'"))
            await recipient.execute(insert(GiftRecipientHold.__table__).values(
                gift_id=scene["gift"], person_id=scene["owner_person"]))
            await recipient.commit()


async def test_decision_lock_still_serializes_with_detach(scene):
    async def detach():
        async with scene["sessions"]() as session:
            return await GiftRepository(session).detach_person(scene["gift"], scene["person"])

    async with decision_holding(scene) as holder:
        async with running(detach()) as (attempt,):
            await wait_until_blocked(holder, 1)
            assert not attempt.done()
            await holder.rollback()
            assert await asyncio.wait_for(attempt, 30) is True


@pytest.mark.parametrize("route", ["detach", "replace"])
@pytest.mark.parametrize("decision", ["keep_hidden", "reveal"])
async def test_recipient_edit_preserves_concealment_after_waiting_for_owner(scene, monkeypatch, route, decision):
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", scene["owner"])
    async with scene["sessions"]() as session:
        editor = User(email="editor@example.test", password_hash="unused")
        recipient = User(email="recipient@example.test", password_hash="unused")
        editor_person = Person(display_name="Sample Editor")
        session.add_all([editor, recipient, editor_person])
        await session.flush()
        session.add_all([
            PersonBinding(user_id=editor.id, person_id=editor_person.id, verified=True),
            PersonBinding(user_id=recipient.id, person_id=scene["person"], verified=True),
        ])
        await session.commit()

    async def edit():
        async with scene["sessions"]() as session:
            scope_gift_reads(session, editor.id)
            repo = GiftRepository(session)
            if route == "detach":
                assert await repo.detach_person(scene["gift"], scene["person"])
            else:
                assert await repo.lock_for_update(scene["gift"]) is not None
                await repo.set_people(scene["gift"], [])

    async with decision_holding(scene) as holder:
        async with running(edit()) as (attempt,):
            await wait_until_blocked(holder, 1)
            await decide_legacy_reveal(
                holder, scene["gift"], scene["person"], scene["owner"], reveal=decision == "reveal",
            )
            await asyncio.wait_for(attempt, 30)

    kept = decision == "keep_hidden"
    assert await state(scene) == {"reveals": int(not kept), "keeps": int(kept), "audit": [decision]}
    async with scene["sessions"]() as session:
        assert await session.scalar(select(func.count()).select_from(GiftPerson)) == 0
        assert await session.scalar(select(func.count()).select_from(GiftRecipientHold)) == int(kept)
        assert await gift_visibility.gift_is_visible(session, scene["gift"], recipient.id) is not kept


@pytest.mark.parametrize("prior_keep", [False, True])
async def test_failed_decision_rolls_back_every_row(scene, monkeypatch, prior_keep):
    if prior_keep:
        await decide(scene, "keep_hidden")
    before = await state(scene)
    original = gift_visibility._audit_review

    def explode(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("invented failure after the writes were staged")

    monkeypatch.setattr(gift_visibility, "_audit_review", explode)
    with pytest.raises(RuntimeError):
        await decide(scene, "reveal")
    assert await state(scene) == before


async def matched_by_editor(scene, monkeypatch):
    """A non-owner clears the legacy gift's recipients, turns it into an idea and quick-matches
    it to a second person's event envelope. Returns the ids the undo and checks need."""
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", scene["owner"])
    async with scene["sessions"]() as session:
        editor = User(email="editor@example.test", password_hash="unused")
        second_user = User(email="second@example.test", password_hash="unused")
        editor_person = Person(display_name="Sample Editor")
        second = Person(display_name="Sample Second")
        occasion = Occasion(name="Sample Holiday", type=OccasionType.HOLIDAY, date=date(2026, 12, 24))
        session.add_all([editor, second_user, editor_person, second, occasion])
        await session.flush()
        event = Occurrence(occasion_id=occasion.id, date=date(2026, 12, 24))
        session.add_all([
            event,
            PersonBinding(user_id=editor.id, person_id=editor_person.id, verified=True),
            PersonBinding(user_id=second_user.id, person_id=second.id, verified=True),
        ])
        await session.flush()
        session.add(RecipientEnvelope(occurrence_id=event.id, person_id=second.id, count_allowance=1))
        await session.commit()
        ids = {"editor": editor.id, "second": second.id, "second_user": second_user.id,
               "event": event.id}

    async with scene["sessions"]() as session:
        scope_gift_reads(session, ids["editor"])
        repo = GiftRepository(session)
        assert await repo.lock_for_update(scene["gift"]) is not None
        await session.execute(update(Gift.__table__).where(Gift.__table__.c.id == scene["gift"])
                              .values(status=GiftStatus.IDEA))
        await repo.set_people(scene["gift"], [])
    async with scene["sessions"]() as session:
        assert await gift_visibility.gift_is_visible(session, scene["gift"], ids["second_user"])
        scope_gift_reads(session, ids["editor"])
        receipt = await GiftingService(session).match_idea(
            ids["event"], QuickMatch(gift_id=scene["gift"], person_id=ids["second"]), ids["editor"],
        )
    async with scene["sessions"]() as session:
        assert not await gift_visibility.gift_is_visible(session, scene["gift"], ids["second_user"])
    return ids, receipt


async def undo_as_editor(scene, ids, receipt):
    async with scene["sessions"]() as session:
        scope_gift_reads(session, ids["editor"])
        await GiftingService(session).undo_match(
            ids["event"], receipt.placement_id, UndoMatch(undo_token=receipt.undo_token), ids["editor"],
        )


async def second_person_state(scene, ids):
    async with scene["sessions"]() as session:
        async def n(model, *where):
            return await session.scalar(select(func.count()).select_from(model).where(*where))
        return {
            "visible": await gift_visibility.gift_is_visible(session, scene["gift"], ids["second_user"]),
            "placements": await n(OccurrenceGift),
            "keeps": await n(GiftRevealKeep, GiftRevealKeep.person_id == ids["second"]),
            "reveals": await n(GiftReveal, GiftReveal.person_id == ids["second"]),
            "holds": await n(GiftRecipientHold, GiftRecipientHold.person_id == ids["second"]),
        }


async def test_non_owner_match_undo_after_keep_hidden_preserves_concealment(scene, monkeypatch):
    ids, receipt = await matched_by_editor(scene, monkeypatch)
    async with scene["sessions"]() as session:
        scope_gift_reads(session, scene["owner"])
        await decide_legacy_reveal(session, scene["gift"], ids["second"], scene["owner"], reveal=False)
    await undo_as_editor(scene, ids, receipt)
    assert await second_person_state(scene, ids) == {
        "visible": False, "placements": 0, "keeps": 1, "reveals": 0, "holds": 1,
    }


@pytest.mark.parametrize("decision", ["keep_hidden", "reveal"])
async def test_match_undo_waiting_for_owner_decision_preserves_concealment(scene, monkeypatch, decision):
    ids, receipt = await matched_by_editor(scene, monkeypatch)
    pair = {**scene, "person": ids["second"]}
    async with decision_holding(pair) as holder:
        async with running(undo_as_editor(scene, ids, receipt)) as (attempt,):
            await wait_until_blocked(holder, 1)
            assert not attempt.done()
            await decide_legacy_reveal(
                holder, scene["gift"], ids["second"], scene["owner"], reveal=decision == "reveal",
            )
            await asyncio.wait_for(attempt, 30)
    kept = decision == "keep_hidden"
    assert await second_person_state(scene, ids) == {
        "visible": not kept, "placements": 0, "keeps": int(kept), "reveals": int(not kept),
        "holds": int(kept),
    }


async def test_match_undo_and_wishlist_owner_change_share_one_lock_order(scene, monkeypatch):
    """Undo holds the gift lock, then a wishlist owner change for the same person writes its
    hold. The list writer must queue for the gift before inserting, not deadlock with undo."""
    ids, receipt = await matched_by_editor(scene, monkeypatch)
    async with scene["sessions"]() as session:
        wishlist = List(name="Sample wishlist", type=ListType.wishlist,
                        visibility=ListVisibility.family, user_id=ids["second_user"],
                        person_id=ids["second"])
        session.add(wishlist)
        await session.flush()
        session.add(ListItem(gift_id=scene["gift"], list_id=wishlist.id))
        await session.commit()
        list_id = wishlist.id

    async def owner_change():
        async with scene["sessions"]() as session:
            scope_gift_reads(session, ids["second_user"])
            await ListRepository(session).prepare_owner_change(
                list_id, ids["second_user"], remove_recipient=True,
            )
            await session.execute(update(List.__table__).where(List.__table__.c.id == list_id)
                                  .values(person_id=None))
            await session.commit()

    undo = scene["sessions"]()
    try:
        scope_gift_reads(undo, ids["editor"])
        repo = GiftingRepository(undo)
        await repo.lock_gift(scene["gift"])
        async with running(owner_change()) as (attempt,):
            await wait_until_blocked(undo, 1)
            assert await repo.remove_considering_placement(receipt.placement_id, scene["gift"])
            await asyncio.wait_for(attempt, 30)
    finally:
        await undo.rollback()
        await undo.close()
    state = await second_person_state(scene, ids)
    assert (state["placements"], state["holds"], state["visible"]) == (0, 1, False)
    async with scene["sessions"]() as session:
        assert await session.scalar(select(List.person_id).where(List.id == list_id)) is None


async def test_match_undo_waiting_behind_holiday_move_keeps_the_moved_placement(scene, monkeypatch):
    """A holiday move commits while the old event's undo waits for the gift lock. The undo
    must not delete the placement from its new event."""
    ids, receipt = await matched_by_editor(scene, monkeypatch)
    async with scene["sessions"]() as session:
        occasion_id = await session.scalar(
            select(Occurrence.occasion_id).where(Occurrence.id == ids["event"]))
        later = Occurrence(occasion_id=occasion_id, date=date(2027, 12, 24))
        session.add(later)
        await session.commit()
        later_id = later.id

    mover = scene["sessions"]()
    try:
        scope_gift_reads(mover, ids["editor"])
        repo = GiftRepository(mover)
        gift = await repo.lock_for_update(scene["gift"])
        async with running(undo_as_editor(scene, ids, receipt)) as (attempt,):
            await wait_until_blocked(mover, 1)
            await repo.set_gift_holiday(gift, later_id, [])
            await mover.commit()
            with pytest.raises(AppException):
                await asyncio.wait_for(attempt, 30)
    finally:
        await mover.rollback()
        await mover.close()
    async with scene["sessions"]() as session:
        events = (await session.scalars(
            select(RecipientEnvelope.occurrence_id)
            .join(OccurrenceGift, OccurrenceGift.envelope_id == RecipientEnvelope.id)
            .where(OccurrenceGift.gift_id == scene["gift"])
        )).all()
    assert events == [later_id]
    assert (await second_person_state(scene, ids))["holds"] == 0

"""Exercise the same action contract a signed-in client uses."""

import re
from datetime import date, datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.models.comment import Comment
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson
from app.models.gift_reveal import GiftPurchaseAccount
from app.models.gifting_action import GiftingActionReceipt
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User
from app.repositories.gifting_action import GiftingActionRepository

GIFTING = "/api/v1/gifting"
BASE = f"{GIFTING}/actions"


@pytest_asyncio.fixture
async def scene(client, async_engine, async_session, auth_service, test_user, test_occasion):
    buyer = Person(display_name="Synthetic buyer")
    recipient = Person(display_name="Synthetic recipient")
    candidate = Person(display_name="Synthetic unplanned person")
    other = User(email="gifting-action-recipient@example.test", password_hash="unused")
    peer_person = Person(display_name="Synthetic second buyer")
    unbound = User(email="gifting-action-unbound@example.test", password_hash="unused")
    second_buyer = User(email="gifting-action-peer@example.test", password_hash="unused")
    occurrence = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add_all(
        [
            buyer,
            recipient,
            candidate,
            other,
            second_buyer,
            peer_person,
            unbound,
            occurrence,
        ]
    )
    await async_session.flush()
    envelope = RecipientEnvelope(
        occurrence_id=occurrence.id,
        person_id=recipient.id,
        planned=True,
        count_allowance=2,
    )
    async_session.add_all(
        [
            envelope,
            RecipientEnvelope(occurrence_id=occurrence.id, person_id=buyer.id, planned=True),
            PersonBinding(user_id=test_user.id, person_id=buyer.id, verified=True),
            PersonBinding(user_id=other.id, person_id=recipient.id, verified=True),
            PersonBinding(user_id=second_buyer.id, person_id=peer_person.id, verified=True),
        ]
    )
    await async_session.commit()

    # Route calls have independent transactions, as they do outside tests.
    sessions = async_sessionmaker(async_engine, expire_on_commit=False)

    async def database():
        async with sessions() as session:
            yield session

    def auth(user):
        return {"Authorization": f"Bearer {auth_service.create_access_token(user.id)}"}

    app.dependency_overrides[get_db] = database
    return {
        "occurrence_id": occurrence.id,
        "person_id": recipient.id,
        "candidate_id": candidate.id,
        "buyer_person_id": buyer.id,
        "envelope_id": envelope.id,
        "buyer_id": test_user.id,
        "buyer": auth(test_user),
        "recipient": auth(other),
        "peer": auth(second_buyer),
        "unbound": auth(unbound),
    }


def request(scene, *, action_type="record_purchase", **fields):
    return {
        "request_id": str(uuid4()),
        "action": {
            "type": action_type,
            "occurrence_id": scene["occurrence_id"],
            "person_id": scene["person_id"],
            "name": "  Synthetic bench kit  ",
            **fields,
        },
    }


def confirmation(preview):
    return {key: preview[key] for key in ("request_id", "action", "preview_token")}


async def preview(client, scene, payload):
    result = await client.post(f"{BASE}/preview", headers=scene["buyer"], json=payload)
    assert result.status_code == 200, result.text
    return result.json()


async def confirm(client, scene, payload):
    return await client.post(f"{BASE}/confirm", headers=scene["buyer"], json=payload)


async def undo(client, scene, receipt):
    return await client.post(
        f"{BASE}/receipts/{receipt['receipt_id']}/undo", headers=scene["buyer"]
    )


async def counts(client, scene):
    result = await client.get(
        f"{GIFTING}/occurrences/{scene['occurrence_id']}/roll-call", headers=scene["buyer"]
    )
    assert result.status_code == 200, result.text
    row = next(
        person for person in result.json()["people"] if person["person_id"] == scene["person_id"]
    )
    return row["bought"], row["ideas"], row["remaining"]


@pytest.mark.asyncio
async def test_plan_create_and_reuse_run_identical_sql(client, scene, async_engine, async_session):
    engine = async_engine.sync_engine
    statements = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    async def plan(target):
        action = {
            "type": "plan_recipient",
            "occurrence_id": scene["occurrence_id"],
            "person_id": scene["candidate_id"],
            "target": target,
        }
        body = confirmation(
            await preview(client, scene, {"request_id": str(uuid4()), "action": action})
        )
        statements.clear()
        event.listen(engine, "before_cursor_execute", record)
        try:
            response = await confirm(client, scene, body)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert response.status_code == 200
        return statements.copy()

    envelope = select(RecipientEnvelope.public_id, RecipientEnvelope.count_allowance).where(
        RecipientEnvelope.occurrence_id == scene["occurrence_id"],
        RecipientEnvelope.person_id == scene["candidate_id"],
    )
    created = await plan(2)
    handle, target = (await async_session.execute(envelope)).one()
    assert target == 2
    reused = await plan(3)
    assert (await async_session.execute(envelope)).one() == (handle, 3)
    unchanged = await plan(3)
    assert len(created) == len(reused) == len(unchanged)
    assert created == reused == unchanged


async def table_counts(session):
    return tuple(
        [
            await session.scalar(select(func.count()).select_from(model))
            for model in (Gift, OccurrenceGift, GiftingActionReceipt, GiftPurchaseAccount)
        ]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action_type", "phase", "price", "bought_after", "ideas_after", "remaining_after"),
    [
        ("save_idea", "considering", None, 0, 1, 2),
        ("record_purchase", "bought", "12.50", 1, 0, 1),
    ],
)
async def test_legacy_preview_response_contract(
    client, scene, action_type, phase, price, bought_after, ideas_after, remaining_after
):
    price_input = {"unit_price": "12.5"} if price is not None else {}
    payload = request(scene, action_type=action_type, **price_input)
    result = await preview(client, scene, payload)

    token = result["preview_token"]
    expires_at = result["expires_at"]
    assert re.fullmatch(r"[0-9]{1,12}\.[0-9a-f]{64}", token)
    assert int(token.split(".")[0]) == datetime.fromisoformat(expires_at).timestamp()
    assert result == {
        "request_id": payload["request_id"],
        "action": {
            **payload["action"],
            "name": "Synthetic bench kit",
            "quantity": 1,
            "unit_price": price,
            "currency": "USD",
        },
        "preview_token": token,
        "expires_at": expires_at,
        "occurrence_name": "Test Birthday",
        "occurrence_date": "2026-12-25",
        "recipient_name": "Synthetic recipient",
        "phase": phase,
        "coverage": {
            "target": 2,
            "bought_before": 0,
            "bought_after": bought_after,
            "ideas_before": 0,
            "ideas_after": ideas_after,
            "remaining_before": 2,
            "remaining_after": remaining_after,
        },
    }


@pytest.mark.asyncio
async def test_plan_preview_includes_previous_target(client, scene):
    action = {
        "type": "plan_recipient",
        "occurrence_id": scene["occurrence_id"],
        "person_id": scene["person_id"],
        "target": 3,
    }
    result = await preview(client, scene, {"request_id": str(uuid4()), "action": action})
    assert result["action"] == action
    assert result["phase"] is None
    assert result["coverage"]["target_before"] == 2
    assert result["coverage"]["target"] == 3


@pytest.mark.asyncio
async def test_purchase_preview_cancel_confirm_replay_and_undo(client, scene, async_session):
    payload = request(scene, quantity=2, unit_price="12.5")
    plan = await preview(client, scene, payload)
    assert plan["action"]["name"] == "Synthetic bench kit"
    assert plan["action"]["unit_price"] == "12.50"
    assert (plan["phase"], plan["occurrence_date"]) == ("bought", "2026-12-25")
    assert plan["coverage"] == {
        "target": 2,
        "bought_before": 0,
        "bought_after": 2,
        "ideas_before": 0,
        "ideas_after": 0,
        "remaining_before": 2,
        "remaining_after": 0,
    }
    assert await table_counts(async_session) == (0, 0, 0, 0)
    assert await counts(client, scene) == (0, 0, 2)

    # Discard the first preview. Create only by confirming a new, explicit preview.
    payload["request_id"] = str(uuid4())
    body = confirmation(await preview(client, scene, payload))
    changed = {**body, "action": {**body["action"], "quantity": 1}}
    assert (await confirm(client, scene, changed)).status_code == 409
    assert await table_counts(async_session) == (0, 0, 0, 0)

    response = await confirm(client, scene, body)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["request_id"] == payload["request_id"]
    assert receipt["status"] == "applied"
    assert (await confirm(client, scene, body)).json() == receipt
    assert (await confirm(client, scene, changed)).status_code == 409
    assert await table_counts(async_session) == (1, 1, 1, 1)
    assert await counts(client, scene) == (2, 0, 0)
    gift = await async_session.get(Gift, receipt["gift_id"])
    assert gift.status == GiftStatus.PURCHASED
    assert (gift.quantity, str(gift.price)) == (2, "12.50")

    # A new key still cannot create a same-name purchase in this envelope.
    duplicate = {**payload, "request_id": str(uuid4())}
    assert (
        await client.post(f"{BASE}/preview", headers=scene["buyer"], json=duplicate)
    ).status_code == 409
    assert (await undo(client, {**scene, "buyer": scene["peer"]}, receipt)).status_code == 404
    undone = {**receipt, "status": "undone"}
    assert (await undo(client, scene, receipt)).json() == undone
    assert (await undo(client, scene, receipt)).json() == undone
    assert (await confirm(client, scene, body)).json() == undone
    assert await table_counts(async_session) == (0, 0, 1, 0)
    assert await counts(client, scene) == (0, 0, 2)


@pytest.mark.asyncio
async def test_idea_does_not_cover_target_and_undo_guards_gift_edits(client, scene, async_session):
    idea = request(scene, action_type="save_idea", quantity=2)
    plan = await preview(client, scene, idea)
    assert plan["phase"] == "considering"
    assert plan["coverage"] == {
        "target": 2,
        "bought_before": 0,
        "bought_after": 0,
        "ideas_before": 0,
        "ideas_after": 2,
        "remaining_before": 2,
        "remaining_after": 2,
    }
    result = await confirm(client, scene, confirmation(plan))
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert await counts(client, scene) == (0, 2, 2)
    # A purchase sentence cannot silently fork an already visible idea into a
    # second same-name gift; the caller must resolve the existing item first.
    duplicate = await client.post(
        f"{BASE}/preview",
        headers=scene["buyer"],
        json=request(scene, action_type="record_purchase"),
    )
    assert duplicate.status_code == 409
    assert await counts(client, scene) == (0, 2, 2)
    assert (await undo(client, scene, receipt)).status_code == 200
    assert await counts(client, scene) == (0, 0, 2)

    body = confirmation(await preview(client, scene, request(scene, name="Synthetic easel")))
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    purchase = result.json()
    phase_url = f"{GIFTING}/gifts/{purchase['placement_id']}"
    response = await client.patch(phase_url, headers=scene["buyer"], json={"phase": "wrapped"})
    assert response.status_code == 200, response.text
    assert (await undo(client, scene, purchase)).status_code == 409
    assert await counts(client, scene) == (1, 0, 1)
    assert (await async_session.get(OccurrenceGift, purchase["placement_id"])).phase == "wrapped"


@pytest.mark.asyncio
async def test_stale_closed_and_expired_preview(client, scene):
    payload = request(scene)
    stale = confirmation(await preview(client, scene, payload))
    event_url = f"{GIFTING}/occurrences/{scene['occurrence_id']}"
    changed = await client.put(
        f"{event_url}/people/{scene['person_id']}",
        headers=scene["buyer"],
        json={"count_allowance": 3},
    )
    assert changed.status_code == 200, changed.text
    assert (await confirm(client, scene, stale)).status_code == 409

    body = confirmation(await preview(client, scene, payload))
    expired = {**body, "preview_token": "1." + body["preview_token"].split(".")[1]}
    assert (await confirm(client, scene, expired)).status_code == 409
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text

    new = request(scene, name="Synthetic dominoes")
    pending = confirmation(await preview(client, scene, new))
    closed = await client.patch(event_url, headers=scene["buyer"], json={"closed": True})
    assert closed.status_code == 200, closed.text
    assert (
        await client.post(f"{BASE}/preview", headers=scene["buyer"], json=new)
    ).status_code == 409
    assert (await confirm(client, scene, pending)).status_code == 409
    assert (await undo(client, scene, result.json())).status_code == 409
    assert await counts(client, scene) == (1, 0, 2)


@pytest.mark.asyncio
async def test_auth_planning_concealment_and_scoped_token(client, scene, auth_service, monkeypatch):
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", scene["buyer_id"])
    payload = request(scene)
    assert (await client.post(f"{BASE}/preview", json=payload)).status_code in (401, 403)
    unbound = await client.post(f"{BASE}/preview", headers=scene["unbound"], json=payload)
    assert unbound.status_code == 404
    view_token = auth_service.create_viewer_token(scene["buyer_id"], scene["buyer_person_id"])
    assert (
        await client.post(
            f"{BASE}/preview", headers={"Authorization": f"Bearer {view_token}"}, json=payload
        )
    ).status_code == 403
    for invalid_target in (scene["buyer_person_id"], scene["candidate_id"], 99999):
        response = await client.post(
            f"{BASE}/preview", headers=scene["buyer"], json=request(scene, person_id=invalid_target)
        )
        assert response.status_code == 404, response.text
    for invalid in (
        {"currency": "EUR"},
        {"quantity": 0},
        {"quantity": True},
        {"unit_price": "1.005"},
        {"name": " "},
        {"viewer_id": scene["buyer_id"]},
    ):
        assert (
            await client.post(
                f"{BASE}/preview", headers=scene["buyer"], json=request(scene, **invalid)
            )
        ).status_code == 422

    recipient = {**scene, "buyer": scene["recipient"]}
    missing = await client.post(f"{BASE}/preview", headers=recipient["buyer"], json=payload)
    assert missing.status_code == 404
    body = confirmation(await preview(client, scene, payload))
    assert (await confirm(client, {**scene, "buyer": scene["peer"]}, body)).status_code == 409
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    receipt = result.json()
    after = await client.post(f"{BASE}/preview", headers=recipient["buyer"], json=payload)
    assert after.status_code == missing.status_code
    for field in ("code", "message"):
        assert after.json()["error"][field] == missing.json()["error"][field]
    assert (await undo(client, recipient, receipt)).status_code == 404
    assert (
        await client.get(f"/api/v1/gifts/{receipt['gift_id']}", headers=recipient["buyer"])
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/gifts/{receipt['gift_id']}", headers=scene["buyer"])
    ).status_code == 200


@pytest.mark.asyncio
async def test_binding_change_revokes_confirm_replay_and_undo(client, scene, async_session):
    body = confirmation(await preview(client, scene, request(scene)))
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    receipt = result.json()
    pending = confirmation(await preview(client, scene, request(scene, name="Synthetic markers")))

    await async_session.execute(
        delete(PersonBinding).where(PersonBinding.person_id == scene["person_id"])
    )
    await async_session.execute(
        update(PersonBinding)
        .where(PersonBinding.user_id == scene["buyer_id"])
        .values(person_id=scene["person_id"])
    )
    await async_session.commit()

    assert (await confirm(client, scene, pending)).status_code == 404
    replay = await confirm(client, scene, body)
    denied_undo = await undo(client, scene, receipt)
    assert replay.status_code == denied_undo.status_code == 404
    assert replay.json()["error"]["message"] == denied_undo.json()["error"]["message"]
    assert await table_counts(async_session) == (1, 1, 1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("revocation", ["removed", "unverified"])
async def test_action_authority_requires_current_verified_binding(
    client, scene, async_session, revocation
):
    body = confirmation(await preview(client, scene, request(scene)))
    applied = await confirm(client, scene, body)
    assert applied.status_code == 200, applied.text
    undone_action = request(scene, name="Synthetic compass")
    undone_body = confirmation(await preview(client, scene, undone_action))
    second = await confirm(client, scene, undone_body)
    assert second.status_code == 200, second.text
    assert (await undo(client, scene, second.json())).status_code == 200
    pending_action = request(scene, name="Synthetic markers")
    pending = confirmation(await preview(client, scene, pending_action))

    if revocation == "removed":
        statement = delete(PersonBinding)
    else:
        statement = update(PersonBinding).values(verified=False)
    await async_session.execute(statement.where(PersonBinding.user_id == scene["buyer_id"]))
    await async_session.commit()

    for payload in (pending_action, undone_action):
        result = await client.post(f"{BASE}/preview", headers=scene["buyer"], json=payload)
        assert result.status_code == 404, result.text
    for confirmation_body in (body, undone_body, pending):
        assert (await confirm(client, scene, confirmation_body)).status_code == 404
    for receipt in (applied.json(), second.json()):
        assert (await undo(client, scene, receipt)).status_code == 404
    assert await table_counts(async_session) == (1, 1, 2, 1)


@pytest.mark.asyncio
async def test_normal_recipient_detach_survives_action_undo(client, scene, async_session):
    body = confirmation(await preview(client, scene, request(scene, quantity=2)))
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    receipt = result.json()
    detached = await client.delete(
        f"/api/v1/gifts/{receipt['gift_id']}/people/{scene['person_id']}",
        headers=scene["buyer"],
    )
    assert detached.status_code == 200, detached.text
    assert detached.json() == []
    assert (await undo(client, scene, receipt)).status_code == 409
    assert await async_session.scalar(select(func.count()).select_from(GiftPerson)) == 0
    assert await table_counts(async_session) == (1, 1, 1, 1)
    assert await counts(client, scene) == (2, 0, 0)


@pytest.mark.asyncio
async def test_undo_preserves_later_private_comment(client, scene, async_session):
    body = confirmation(await preview(client, scene, request(scene)))
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    receipt = result.json()
    async_session.add(
        Comment(
            parent_type="gift",
            parent_id=receipt["gift_id"],
            author_id=scene["buyer_id"],
            content="Synthetic private comment",
            visibility="private",
        )
    )
    await async_session.commit()
    result = await undo(client, scene, receipt)
    assert result.status_code == 409
    assert "Synthetic private comment" not in result.text
    assert await async_session.scalar(select(func.count()).select_from(Comment)) == 1
    assert await table_counts(async_session) == (1, 1, 1, 1)


@pytest.mark.asyncio
async def test_receipt_failure_rolls_back_gift_placement_and_purchase(
    client, scene, async_session, monkeypatch
):
    body = confirmation(await preview(client, scene, request(scene)))

    def fail_receipt(*args, **kwargs):
        raise IntegrityError("synthetic receipt insertion", None, Exception())

    with monkeypatch.context() as patch:
        patch.setattr(GiftingActionRepository, "add_receipt", fail_receipt)
        assert (await confirm(client, scene, body)).status_code == 409
    assert await table_counts(async_session) == (0, 0, 0, 0)
    result = await confirm(client, scene, body)
    assert result.status_code == 200, result.text
    assert await table_counts(async_session) == (1, 1, 1, 1)

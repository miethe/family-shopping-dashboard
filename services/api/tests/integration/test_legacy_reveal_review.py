"""Owner review of legacy reveal candidates (invented household data only)."""

from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import event, func, select

from app.api import gifts as gifts_api
from app.core.config import settings
from app.models.activity import ActivityLog
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import (
    GiftPurchaseAccount,
    GiftRecipientHold,
    GiftReveal,
    GiftRevealKeep,
    LegacyRevealReview,
)
from app.models.list_item import ListItem
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User
from app.schemas.gift_lookup import GiftLookupResults
from tests.integration.test_recipient_visibility import BASE, assert_same_snapshot, bind_wish_household, get_json

LIST = "/gifts/legacy-reveal-candidates"


def decide_path(gift_id, person_id):
    return f"{BASE}{LIST}/{gift_id}/{person_id}"


async def legacy_gift(async_session, name, person_id):
    gift = Gift(name=name, status=GiftStatus.RECEIVED, legacy_reveal_candidate=True)
    async_session.add(gift)
    await async_session.flush()
    async_session.add(GiftPerson(gift_id=gift.id, person_id=person_id, role=GiftPersonRole.RECIPIENT))
    await async_session.commit()
    return gift


def without_trace(response):
    body = response.json()
    if isinstance(body, dict):
        body.get("error", {}).pop("trace_id", None)
    return response.status_code, body


async def count(async_session, model, *where):
    return await async_session.scalar(select(func.count()).select_from(model).where(*where))


@pytest_asyncio.fixture
async def household(async_session, auth_service, test_user, test_person, monkeypatch):
    owner, owner_person, owner_headers = await bind_wish_household(
        async_session, auth_service, test_user, test_person
    )
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", owner.id)
    return owner, owner_person, owner_headers


@pytest.mark.asyncio
async def test_owner_reveals_and_keeps_hidden(client, async_session, auth_headers, test_person, household):
    _, _, owner_headers = household
    kite = await legacy_gift(async_session, "Invented kite", test_person.id)
    lamp = await legacy_gift(async_session, "Invented lamp", test_person.id)
    name = test_person.display_name
    assert await get_json(client, LIST, owner_headers) == [
        {"gift_id": kite.id, "person_id": test_person.id, "gift_name": "Invented kite", "person_name": name},
        {"gift_id": lamp.id, "person_id": test_person.id, "gift_name": "Invented lamp", "person_name": name},
    ]

    for _ in range(2):  # idempotent
        kept = await client.post(decide_path(lamp.id, test_person.id), headers=owner_headers,
                                 json={"decision": "keep_hidden"})
        assert kept.status_code == 204, kept.text
    assert [c["gift_id"] for c in await get_json(client, LIST, owner_headers)] == [kite.id]
    assert await count(async_session, GiftRevealKeep) == 1
    assert await count(async_session, GiftReveal) == 0
    assert await count(async_session, LegacyRevealReview, LegacyRevealReview.decision == "keep_hidden") == 1
    assert await count(async_session, ActivityLog) == 0
    # Keep hidden changes nothing for the recipient.
    assert (await client.get(f"{BASE}/gifts/{lamp.id}", headers=auth_headers)).status_code == 404
    assert (await client.get(f"{BASE}/gifts/{kite.id}", headers=auth_headers)).status_code == 404

    for _ in range(2):
        revealed = await client.post(decide_path(kite.id, test_person.id), headers=owner_headers,
                                     json={"decision": "reveal"})
        assert revealed.status_code == 204, revealed.text
    assert await get_json(client, LIST, owner_headers) == []
    assert await count(async_session, GiftReveal) == 1
    assert await count(async_session, LegacyRevealReview, LegacyRevealReview.decision == "reveal") == 1
    assert await count(async_session, ActivityLog) == 0
    assert (await get_json(client, f"/gifts/{kite.id}", auth_headers))["name"] == "Invented kite"
    assert (await client.get(f"{BASE}/gifts/{lamp.id}", headers=auth_headers)).status_code == 404

    # A reveal cannot be taken back; a keep can later become a reveal.
    undo = await client.post(decide_path(kite.id, test_person.id), headers=owner_headers,
                             json={"decision": "keep_hidden"})
    assert undo.status_code == 409
    assert undo.json()["error"]["code"] == "ALREADY_REVEALED"
    later = await client.post(decide_path(lamp.id, test_person.id), headers=owner_headers,
                              json={"decision": "reveal"})
    assert later.status_code == 204
    assert await count(async_session, GiftRevealKeep) == 0
    assert (await get_json(client, f"/gifts/{lamp.id}", auth_headers))["name"] == "Invented lamp"


@pytest.mark.asyncio
async def test_non_owner_learns_nothing(client, async_session, auth_headers, test_person, household):
    kite = await legacy_gift(async_session, "Invented kite", test_person.id)
    responses = [
        await client.get(f"{BASE}{LIST}", headers=auth_headers),
        await client.post(decide_path(kite.id, test_person.id), headers=auth_headers,
                          json={"decision": "reveal"}),
        await client.post(decide_path(kite.id, test_person.id), headers=auth_headers,
                          json={"decision": "keep_hidden"}),
        await client.post(decide_path(987654, test_person.id), headers=auth_headers,
                          json={"decision": "reveal"}),
        await client.post(decide_path(kite.id, 987654), headers=auth_headers, json={"decision": "bogus"}),
    ]
    assert {r.status_code for r in responses} == {403}
    assert len({r.content for r in responses}) == 1
    assert await count(async_session, GiftReveal) == 0
    assert await count(async_session, GiftRevealKeep) == 0
    assert (await client.get(f"{BASE}/gifts/{kite.id}", headers=auth_headers)).status_code == 404


@pytest.mark.asyncio
async def test_owner_cannot_see_or_decide_own_concealed_gift(client, async_session, household):
    _, owner_person, owner_headers = household
    surprise = await legacy_gift(async_session, "Invented surprise", owner_person.id)
    assert await get_json(client, LIST, owner_headers) == []
    hidden = await client.post(decide_path(surprise.id, owner_person.id), headers=owner_headers,
                               json={"decision": "reveal"})
    missing = await client.post(decide_path(987654, owner_person.id), headers=owner_headers,
                                json={"decision": "reveal"})
    assert hidden.status_code == 404
    assert without_trace(hidden) == without_trace(missing)
    assert await count(async_session, GiftReveal) == 0


@pytest.mark.asyncio
async def test_non_candidate_pairs_are_not_decidable(client, async_session, test_person, household):
    _, _, owner_headers = household
    plain = Gift(name="Invented plain gift", status=GiftStatus.RECEIVED)
    async_session.add(plain)
    await async_session.flush()
    async_session.add(GiftPerson(gift_id=plain.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT))
    await async_session.commit()
    response = await client.post(decide_path(plain.id, test_person.id), headers=owner_headers,
                                 json={"decision": "reveal"})
    assert response.status_code == 404
    assert await count(async_session, GiftReveal) == 0


async def visible_event(async_session, actor_id, person_id):
    log = ActivityLog(action="VIEW_AS_STARTED", actor_id=actor_id, entity_type="person",
                      entity_id=person_id, entity_name="Invented feed event")
    async_session.add(log)
    await async_session.commit()
    return log.id


@pytest.mark.asyncio
async def test_review_decisions_leave_recipient_feed_and_activity_ids_untouched(
    client, async_session, auth_headers, test_person, household,
):
    owner, owner_person, owner_headers = household
    kite = await legacy_gift(async_session, "Invented kite", test_person.id)
    lamp = await legacy_gift(async_session, "Invented lamp", test_person.id)
    last = await visible_event(async_session, owner.id, owner_person.id)
    feed = f"{BASE}/activity?limit=50"
    before = await client.get(feed, headers=auth_headers)
    assert before.status_code == 200 and before.json()["events"], before.text

    for gift, decision in ((lamp, "keep_hidden"), (kite, "reveal")):
        decided = await client.post(decide_path(gift.id, test_person.id), headers=owner_headers,
                                    json={"decision": decision})
        assert decided.status_code == 204, decided.text
        after = await client.get(feed, headers=auth_headers)
        assert after.content == before.content
    # No activity id was consumed: the next visible event takes the id it would have had.
    assert await visible_event(async_session, owner.id, owner_person.id) == last + 1
    assert [e["id"] for e in (await get_json(client, "/activity?limit=50", auth_headers))["events"]][:2] == [
        last + 1, last,
    ]


@pytest.mark.asyncio
async def test_missing_and_concealed_pairs_take_identical_statements(
    client, async_session, async_engine, household,
):
    _, owner_person, owner_headers = household
    surprise = await legacy_gift(async_session, "Invented surprise", owner_person.id)
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    async def attempt(gift_id):
        statements.clear()
        event.listen(async_engine.sync_engine, "before_cursor_execute", record)
        try:
            response = await client.post(decide_path(gift_id, owner_person.id), headers=owner_headers,
                                         json={"decision": "reveal"})
        finally:
            event.remove(async_engine.sync_engine, "before_cursor_execute", record)
        return without_trace(response), list(statements)

    concealed, concealed_sql = await attempt(surprise.id)
    missing, missing_sql = await attempt(surprise.id + 1000)
    assert concealed == missing and concealed[0] == 404
    assert concealed_sql == missing_sql
    assert sum("FROM gifts" in s for s in concealed_sql) == 1  # the scoped pair lookup only


@pytest.mark.asyncio
async def test_reveal_and_keep_are_never_both_stored_through_either_route(
    client, async_session, auth_headers, test_person, household,
):
    _, _, owner_headers = household
    kite = await legacy_gift(async_session, "Invented kite", test_person.id)
    keep = {"decision": "keep_hidden"}
    assert (await client.post(decide_path(kite.id, test_person.id), headers=owner_headers, json=keep)).status_code == 204
    # The pre-existing reveal route shares the transition and clears the keep.
    legacy_route = f"{BASE}/gifts/{kite.id}/reveal/{test_person.id}"
    assert (await client.post(legacy_route, headers=owner_headers)).status_code == 204
    assert await count(async_session, GiftRevealKeep) == 0
    assert await count(async_session, GiftReveal) == 1
    assert (await client.post(decide_path(kite.id, test_person.id), headers=owner_headers, json=keep)).status_code == 409
    # Retries through both routes stay single-valued.
    for _ in range(2):
        assert (await client.post(legacy_route, headers=owner_headers)).status_code == 204
        assert (await client.post(decide_path(kite.id, test_person.id), headers=owner_headers,
                                  json={"decision": "reveal"})).status_code == 204
    assert await count(async_session, GiftReveal) == 1
    assert await count(async_session, GiftRevealKeep) == 0
    # A legacy pair is revealed privately through either route: no household activity.
    assert await count(async_session, ActivityLog) == 0
    assert await audit(async_session) == ["keep_hidden", "reveal"]


async def bound_account(async_session, auth_service, label):
    user = User(email=f"{label}@example.test", password_hash="unused")
    person = Person(display_name=f"Sample {label.title()}")
    async_session.add_all([user, person])
    await async_session.flush()
    async_session.add(PersonBinding(user_id=user.id, person_id=person.id, verified=True))
    await async_session.commit()
    return user, person, {"Authorization": f"Bearer {auth_service.create_access_token(user.id)}"}


async def audit(async_session):
    return list(await async_session.scalars(
        select(LegacyRevealReview.decision).order_by(LegacyRevealReview.id)))


@pytest.mark.asyncio
async def test_only_the_owner_decides_legacy_pairs_through_either_route(
    client, async_session, auth_service, test_person, household,
):
    _, _, owner_headers = household
    buyer, _, buyer_headers = await bound_account(async_session, auth_service, "purchaser")
    kite = await legacy_gift(async_session, "Invented kite", test_person.id)
    plain = Gift(name="Invented ordinary scarf", status=GiftStatus.PURCHASED)
    async_session.add(plain)
    await async_session.flush()
    async_session.add_all([
        GiftPerson(gift_id=plain.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT),
        GiftPurchaseAccount(gift_id=kite.id, user_id=buyer.id),
        GiftPurchaseAccount(gift_id=plain.id, user_id=buyer.id),
    ])
    await async_session.commit()
    kept = await client.post(decide_path(kite.id, test_person.id), headers=owner_headers,
                             json={"decision": "keep_hidden"})
    assert kept.status_code == 204

    existing_route = f"{BASE}/gifts/{kite.id}/reveal/{test_person.id}"
    assert (await client.post(existing_route, headers=buyer_headers)).status_code == 403
    assert (await client.post(decide_path(kite.id, test_person.id), headers=buyer_headers,
                              json={"decision": "reveal"})).status_code == 403
    assert await count(async_session, GiftRevealKeep) == 1
    assert await count(async_session, GiftReveal) == 0
    assert await audit(async_session) == ["keep_hidden"]

    # Ordinary gifts keep purchaser authorization and their household activity.
    ordinary = await client.post(f"{BASE}/gifts/{plain.id}/reveal/{test_person.id}", headers=buyer_headers)
    assert ordinary.status_code == 204, ordinary.text
    assert await count(async_session, GiftReveal, GiftReveal.gift_id == plain.id) == 1
    assert await count(async_session, ActivityLog, ActivityLog.action == "GIFT_REVEALED") == 1

    # The owner may still reveal the legacy pair through the existing route, privately.
    assert (await client.post(existing_route, headers=owner_headers)).status_code == 204
    assert await count(async_session, GiftRevealKeep) == 0
    assert await count(async_session, GiftReveal, GiftReveal.gift_id == kite.id) == 1
    assert await audit(async_session) == ["keep_hidden", "reveal"]
    assert await count(async_session, ActivityLog, ActivityLog.action == "GIFT_REVEALED") == 1


@pytest.mark.parametrize("route", ["existing", "review"])
@pytest.mark.asyncio
async def test_legacy_reveal_by_either_route_leaves_no_gap_for_a_still_concealed_viewer(
    client, async_session, auth_service, test_person, household, route,
):
    owner, owner_person, owner_headers = household
    _, jules, jules_headers = await bound_account(async_session, auth_service, "jules")
    shared = await legacy_gift(async_session, "Invented shared kite", test_person.id)
    async_session.add(GiftPerson(gift_id=shared.id, person_id=jules.id, role=GiftPersonRole.RECIPIENT))
    await async_session.commit()
    last = await visible_event(async_session, owner.id, owner_person.id)
    feed = f"{BASE}/activity?limit=50"
    before = await client.get(feed, headers=jules_headers)
    assert before.status_code == 200 and before.json()["events"], before.text

    if route == "existing":
        revealed = await client.post(f"{BASE}/gifts/{shared.id}/reveal/{test_person.id}",
                                     headers=owner_headers)
    else:
        revealed = await client.post(decide_path(shared.id, test_person.id), headers=owner_headers,
                                     json={"decision": "reveal"})
    assert revealed.status_code == 204, revealed.text
    assert (await client.get(f"{BASE}/gifts/{shared.id}", headers=jules_headers)).status_code == 404
    assert (await client.get(feed, headers=jules_headers)).content == before.content
    assert await visible_event(async_session, owner.id, owner_person.id) == last + 1
    assert await audit(async_session) == ["reveal"]


async def edit_recipient(client, route, gift_id, person_id, replacement_id, headers):
    path = f"{BASE}/gifts/{gift_id}"
    if route == "detach":
        return await client.delete(f"{path}/people/{person_id}", headers=headers)
    return await client.patch(path, headers=headers, json={"person_ids": [replacement_id]})


@pytest_asyncio.fixture
async def replacement(async_session):
    person = Person(display_name="Sample replacement")
    async_session.add(person)
    await async_session.commit()
    return person


async def recipient_snapshot(client, headers, gift, original, replacement, list_id):
    gift_path = f"{BASE}/gifts/{gift.id}"
    paths = (
        "/gifts?limit=1",
        f"/gifts?person_ids={original}",
        f"/gifts?linked_person_ids={original}&linked_person_ids={replacement}",
        f"/gifts/linked-to-person/{original}",
        f"/gifts/linked-to-person/{replacement}",
        f"/gifts?purchaser_id={replacement}",
        "/gifts?search=Kite",
        "/gifts/search?q=Kite",
        "/lists", f"/lists/{list_id}", f"/lists/{list_id}/items",
        "/dashboard", "/ideas/inbox", "/gifting/ideas",
        f"/gifting/people/{original}", f"/gifting/people/{replacement}",
        "/activity", f"/activity/entity/gift/{gift.id}",
        f"/comments?entity_type=gift&entity_id={gift.id}",
    )
    result = {path: await get_json(client, path, headers) for path in paths}
    for suffix in ("", "/people"):
        result[gift_path + suffix] = without_trace(await client.get(gift_path + suffix, headers=headers))
    result[gift_path + "/lookup"] = without_trace(await client.post(
        gift_path + "/lookup", headers=headers, json={},
    ))
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["detach", "replace"])
@pytest.mark.parametrize("keep", [False, True], ids=["undecided", "kept"])
async def test_non_owner_recipient_edit_keeps_legacy_gift_concealed(
    client, async_session, auth_service, auth_headers, test_person, test_list,
    household, replacement, monkeypatch, route, keep,
):
    _, _, owner_headers = household
    monkeypatch.setattr(settings, "LOOKUP_PROVIDER", "estate")
    monkeypatch.setattr(settings, "LOOKUP_PREMIUM_REQUIRED", False)

    async def echo_lookup(_db, _provider, query):
        return GiftLookupResults(pictures=[query], looked_up_at=datetime(2026, 12, 1, tzinfo=timezone.utc))

    monkeypatch.setattr(gifts_api, "lookup_gift", echo_lookup)
    editor, _, editor_headers = await bound_account(async_session, auth_service, "editor")
    gift = await legacy_gift(async_session, "Invented kite", test_person.id)
    gift.purchaser_id = replacement.id
    # This list can display the gift but does not itself protect the gift from the recipient.
    test_list.person_id = None
    async_session.add_all([
        ListItem(gift_id=gift.id, list_id=test_list.id),
        GiftPurchaseAccount(gift_id=gift.id, user_id=editor.id),
    ])
    await async_session.commit()
    review_path = decide_path(gift.id, test_person.id)
    if keep:
        assert (await client.post(review_path, headers=owner_headers,
                                  json={"decision": "keep_hidden"})).status_code == 204

    async def snapshot():
        return await recipient_snapshot(
            client, auth_headers, gift, test_person.id, replacement.id, test_list.id,
        )

    before = await snapshot()
    assert before[f"{BASE}/gifts/{gift.id}"][0] == 404
    edited = await edit_recipient(client, route, gift.id, test_person.id, replacement.id, editor_headers)
    assert edited.status_code == 200, edited.text
    expected = [] if route == "detach" else [replacement.id]
    assert (edited.json() if route == "detach" else edited.json()["person_ids"]) == expected
    assert (await get_json(client, f"/gifts/{gift.id}/people", editor_headers)) == expected
    assert await count(async_session, GiftRevealKeep) == int(keep)
    assert await count(async_session, GiftReveal) == 0
    assert await audit(async_session) == (["keep_hidden"] if keep else [])
    assert await count(async_session, ActivityLog) == 0
    after = await snapshot()
    assert after[f"{BASE}/gifts/{gift.id}"][0] == 404
    assert_same_snapshot(before, after)

    # Direct reattachment and a subsequent edit cannot erase the protection.
    attached = await client.post(f"{BASE}/gifts/{gift.id}/people", headers=editor_headers,
                                 json={"person_ids": [test_person.id]})
    assert attached.status_code == 200 and set(attached.json()) == {*expected, test_person.id}
    assert_same_snapshot(before, await snapshot())
    edited = await edit_recipient(client, route, gift.id, test_person.id, replacement.id, editor_headers)
    assert edited.status_code == 200, edited.text
    assert_same_snapshot(before, await snapshot())
    assert await count(async_session, GiftRevealKeep) == int(keep)
    assert await audit(async_session) == (["keep_hidden"] if keep else [])

    # Compare with the same edit for an ordinary received gift.
    plain = await legacy_gift(async_session, "Invented ordinary kite", test_person.id)
    plain.legacy_reveal_candidate = False
    await async_session.commit()
    ordinary = await edit_recipient(client, route, plain.id, test_person.id, replacement.id, editor_headers)
    assert ordinary.status_code == edited.status_code
    if route == "detach":
        assert ordinary.json() == edited.json()
    else:
        assert ordinary.json().keys() == edited.json().keys()
        assert ordinary.json()["person_ids"] == edited.json()["person_ids"]
    assert (await client.get(f"{BASE}/gifts/{plain.id}", headers=auth_headers)).status_code == 200

    # The owner can still resolve the pair even after the last direct link goes away.
    candidates = await get_json(client, LIST, owner_headers)
    assert any(row["gift_id"] == gift.id and row["person_id"] == test_person.id
               for row in candidates) is (not keep)
    reveal = await client.post(review_path, headers=owner_headers, json={"decision": "reveal"})
    assert reveal.status_code == 204, reveal.text
    assert await count(async_session, GiftRevealKeep) == 0
    assert (await client.get(f"{BASE}/gifts/{gift.id}", headers=auth_headers)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["detach", "replace"])
@pytest.mark.parametrize("keep", [False, True], ids=["undecided", "kept"])
async def test_owner_recipient_edit_preserves_detach_and_readd_semantics(
    client, async_session, auth_headers, test_person, household, replacement, route, keep,
):
    _, _, owner_headers = household
    gift = await legacy_gift(async_session, "Invented kite", test_person.id)
    review_path = decide_path(gift.id, test_person.id)
    gift_path = f"{BASE}/gifts/{gift.id}"
    if keep:
        assert (await client.post(review_path, headers=owner_headers,
                                  json={"decision": "keep_hidden"})).status_code == 204
    edited = await edit_recipient(client, route, gift.id, test_person.id, replacement.id, owner_headers)
    assert edited.status_code == 200, edited.text
    assert (await client.get(gift_path, headers=auth_headers)).status_code == 200
    assert (await client.post(review_path, headers=owner_headers,
                              json={"decision": "reveal"})).status_code == 404
    assert (await client.post(f"{gift_path}/reveal/{test_person.id}", headers=owner_headers)).status_code == 404
    assert await count(async_session, GiftReveal) == 0
    assert await count(async_session, GiftRevealKeep) == int(keep)

    # Re-add the same person through gift update, rather than the attach endpoint.
    attached = await client.patch(gift_path, headers=owner_headers, json={"person_ids": [test_person.id]})
    assert attached.status_code == 200, attached.text
    assert (await client.get(gift_path, headers=auth_headers)).status_code == 404
    assert await count(async_session, GiftRevealKeep) == int(keep)
    assert await audit(async_session) == (["keep_hidden"] if keep else [])


@pytest.mark.asyncio
async def test_bulk_assignment_cannot_remove_legacy_recipient(
    client, async_session, auth_service, auth_headers, test_person, household, replacement,
):
    _, _, owner_headers = household
    _, _, editor_headers = await bound_account(async_session, auth_service, "editor")
    gift = await legacy_gift(async_session, "Invented kite", test_person.id)
    assert (await client.post(decide_path(gift.id, test_person.id), headers=owner_headers,
                              json={"decision": "keep_hidden"})).status_code == 204
    response = await client.patch(f"{BASE}/gifts/bulk", headers=editor_headers, json={
        "gift_ids": [gift.id], "action": "assign_recipient", "person_id": replacement.id,
    })
    assert response.status_code == 200
    assert response.json() == {"success_count": 1, "failed_ids": [], "errors": []}
    assert set(await get_json(client, f"/gifts/{gift.id}/people", editor_headers)) == {
        test_person.id, replacement.id,
    }
    assert (await client.get(f"{BASE}/gifts/{gift.id}", headers=auth_headers)).status_code == 404
    assert (await get_json(client, "/gifts", auth_headers))["items"] == []
    assert await count(async_session, GiftRevealKeep) == 1
    assert await count(async_session, GiftReveal) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["reassign", "delete"])
async def test_non_owner_wishlist_edit_keeps_legacy_gift_concealed(
    client, async_session, auth_service, auth_headers, test_person, test_list, household, replacement, route,
):
    _, _, owner_headers = household
    editor, _, editor_headers = await bound_account(async_session, auth_service, "editor")
    test_list.user_id = editor.id
    gift = Gift(name="Invented kite on a wishlist", status=GiftStatus.RECEIVED, legacy_reveal_candidate=True)
    async_session.add(gift)
    await async_session.flush()
    async_session.add(ListItem(gift_id=gift.id, list_id=test_list.id))
    await async_session.commit()
    assert (await client.post(decide_path(gift.id, test_person.id), headers=owner_headers,
                              json={"decision": "keep_hidden"})).status_code == 204
    path = f"{BASE}/lists/{test_list.id}"
    if route == "reassign":
        edited = await client.put(path, headers=editor_headers, json={"person_id": replacement.id})
        assert edited.status_code == 200, edited.text
        assert edited.json()["person_id"] == replacement.id
    else:
        edited = await client.delete(path, headers=editor_headers)
        assert edited.status_code == 204, edited.text
    assert (await client.get(f"{BASE}/gifts/{gift.id}", headers=auth_headers)).status_code == 404
    assert (await get_json(client, "/gifts", auth_headers))["items"] == []
    assert await count(async_session, GiftRevealKeep) == 1
    assert await count(async_session, GiftReveal) == 0


async def matched_idea(client, async_session, auth_service, test_person, test_occasion, *, legacy=True):
    """A non-owner turns a received gift into an unmatched idea, then quick-matches it to a
    second person's event envelope in roll call. Returns the actors, paths and match receipt."""
    _, _, editor_headers = await bound_account(async_session, auth_service, "editor")
    _, second, second_headers = await bound_account(async_session, auth_service, "second")
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 24))
    async_session.add(event)
    await async_session.flush()
    async_session.add(RecipientEnvelope(occurrence_id=event.id, person_id=second.id, count_allowance=1))
    gift = await legacy_gift(async_session, "Invented lantern", test_person.id)
    gift.legacy_reveal_candidate = legacy
    await async_session.commit()
    gift_path = f"{BASE}/gifts/{gift.id}"
    roll_call = f"{BASE}/gifting/occurrences/{event.id}/roll-call"

    edited = await client.patch(gift_path, headers=editor_headers, json={"status": "idea", "person_ids": []})
    assert edited.status_code == 200, edited.text
    ideas = (await get_json(client, f"/gifting/occurrences/{event.id}/roll-call", editor_headers))["ideas"]
    assert gift.id in [idea["id"] for idea in ideas]
    assert (await client.get(gift_path, headers=second_headers)).status_code == 200
    return {
        "gift": gift, "second": second, "second_headers": second_headers,
        "editor_headers": editor_headers, "gift_path": gift_path, "roll_call": roll_call,
    }


async def match(client, scene, headers):
    matched = await client.post(f"{scene['roll_call']}/matches", headers=headers,
                                json={"gift_id": scene["gift"].id, "person_id": scene["second"].id})
    assert matched.status_code == 201, matched.text
    return matched.json()


async def undo(client, scene, receipt, headers):
    return await client.post(f"{scene['roll_call']}/matches/{receipt['placement_id']}/undo",
                             headers=headers, json={"undo_token": receipt["undo_token"]})


async def held(async_session, gift_id, person_id):
    return await count(async_session, GiftRecipientHold, GiftRecipientHold.gift_id == gift_id,
                       GiftRecipientHold.person_id == person_id)


async def kept(async_session, gift_id, person_id):
    return await count(async_session, GiftRevealKeep, GiftRevealKeep.gift_id == gift_id,
                       GiftRevealKeep.person_id == person_id)


def candidate_pairs(rows):
    return {(row["gift_id"], row["person_id"]) for row in rows}


@pytest.mark.asyncio
@pytest.mark.parametrize("keep", [False, True], ids=["undecided", "kept"])
async def test_non_owner_match_undo_keeps_legacy_gift_concealed(
    client, async_session, auth_service, test_person, test_occasion, household, keep,
):
    _, _, owner_headers = household
    scene = await matched_idea(client, async_session, auth_service, test_person, test_occasion)
    gift, second, second_headers = scene["gift"], scene["second"], scene["second_headers"]
    receipt = await match(client, scene, scene["editor_headers"])
    assert (await client.get(scene["gift_path"], headers=second_headers)).status_code == 404
    pair = (gift.id, second.id)
    assert pair in candidate_pairs(await get_json(client, LIST, owner_headers))
    review_path = decide_path(gift.id, second.id)
    if keep:
        assert (await client.post(review_path, headers=owner_headers,
                                  json={"decision": "keep_hidden"})).status_code == 204

    undone = await undo(client, scene, receipt, scene["editor_headers"])
    assert undone.status_code == 200, undone.text
    assert undone.json() == {"placement_id": receipt["placement_id"]}
    assert await count(async_session, OccurrenceGift, OccurrenceGift.gift_id == gift.id) == 0

    # The removed envelope person stays a protected recipient of the legacy gift.
    assert (await client.get(scene["gift_path"], headers=second_headers)).status_code == 404
    assert gift.id not in [row["id"] for row in (await get_json(client, "/gifts", second_headers))["items"]]
    assert await kept(async_session, *pair) == int(keep)
    assert await held(async_session, *pair) == 1
    assert await count(async_session, GiftReveal) == 0
    assert (pair in candidate_pairs(await get_json(client, LIST, owner_headers))) is (not keep)

    # The owner can still reveal the pair after the undo.
    revealed = await client.post(review_path, headers=owner_headers, json={"decision": "reveal"})
    assert revealed.status_code == 204, revealed.text
    assert await kept(async_session, *pair) == 0
    assert await count(async_session, GiftReveal, GiftReveal.gift_id == gift.id,
                       GiftReveal.person_id == second.id) == 1
    assert pair not in candidate_pairs(await get_json(client, LIST, owner_headers))
    assert (await client.get(scene["gift_path"], headers=second_headers)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ordinary", "revealed", "owner"])
async def test_match_undo_writes_no_hold_outside_unrevealed_legacy_non_owner(
    client, async_session, auth_service, test_person, test_occasion, household, case,
):
    _, _, owner_headers = household
    scene = await matched_idea(
        client, async_session, auth_service, test_person, test_occasion, legacy=case != "ordinary",
    )
    gift, second = scene["gift"], scene["second"]
    actor = owner_headers if case == "owner" else scene["editor_headers"]
    receipt = await match(client, scene, actor)
    if case == "revealed":
        assert (await client.post(decide_path(gift.id, second.id), headers=owner_headers,
                                  json={"decision": "reveal"})).status_code == 204
    undone = await undo(client, scene, receipt, actor)
    assert undone.status_code == 200, undone.text
    assert undone.json() == {"placement_id": receipt["placement_id"]}
    assert await held(async_session, gift.id, second.id) == 0
    assert await count(async_session, OccurrenceGift, OccurrenceGift.gift_id == gift.id) == 0
    assert (await client.get(scene["gift_path"], headers=scene["second_headers"])).status_code == 200


@pytest.mark.asyncio
async def test_match_undo_after_holiday_move_leaves_the_moved_placement(
    client, async_session, auth_service, test_person, test_occasion, household,
):
    scene = await matched_idea(client, async_session, auth_service, test_person, test_occasion)
    receipt = await match(client, scene, scene["editor_headers"])
    later = Occurrence(occasion_id=test_occasion.id, date=date(2027, 12, 24))
    async_session.add(later)
    await async_session.commit()
    moved = await client.patch(scene["gift_path"], headers=scene["editor_headers"],
                               json={"occurrence_id": later.id})
    assert moved.status_code == 200, moved.text
    undone = await undo(client, scene, receipt, scene["editor_headers"])
    assert undone.status_code == 404, undone.text
    events = (await async_session.scalars(
        select(RecipientEnvelope.occurrence_id)
        .join(OccurrenceGift, OccurrenceGift.envelope_id == RecipientEnvelope.id)
        .where(OccurrenceGift.gift_id == scene["gift"].id)
    )).all()
    assert events == [later.id]
    assert await held(async_session, scene["gift"].id, scene["second"].id) == 0

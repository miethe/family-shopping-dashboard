"""Compare recipient-visible API and event output before and after a synthetic surprise."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from jose import jwt
from sqlalchemy import select, true

from app.api import gifts as gifts_api
from app.core.config import settings
from app.models.activity import ActivityLog
from app.models.brand import Brand
from app.models.comment import Comment, CommentVisibility
from app.models.entity_budget import EntityBudget
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftRecipientHold, GiftReveal
from app.models.list import List, ListType, ListVisibility
from app.models.list_item import ListItem
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person, PersonOccasion
from app.models.person_binding import PersonBinding
from app.models.store import GiftStore, Store
from app.models.user import User
from app.repositories import catalog, gift_visibility, media
from app.schemas.gift_lookup import GiftLookupResults
from app.services.auth import VIEWER_AUDIENCE
from app.services.ws_manager import manager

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


def without_gift_predicate(mutation):
    for module in (gift_visibility, catalog, media):
        mutation.setattr(module, "viewer_gift_predicate", lambda *_args, **_kwargs: true())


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
    async_session.add(second_recipient)
    await async_session.flush()
    second_envelope = RecipientEnvelope(
        occurrence_id=occurrence.id, person_id=second_recipient.id, planned=True,
    )
    async_session.add(second_envelope)
    (tmp_path / "avatar.png").write_bytes(b"synthetic avatar")
    test_person.photo_url = "/uploads/avatar.png"
    await async_session.commit()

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
        f"/gifting/occurrences/{occurrence.id}/roll-call",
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
    envelope = RecipientEnvelope(id=63, occurrence_id=occurrence.id, person_id=test_person.id)
    async_session.add_all([surprise, envelope])
    await async_session.flush()
    async_session.add_all(
        [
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
        f"{BASE}/gifting/envelopes/{envelope.id}/gifts",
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
async def test_unverified_accounts_keep_their_own_gift_writes(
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
    assert (await get_json(client, path, auth_headers))["name"] == "Recorded purchase"
    assert (await client.get(f"{BASE}{path}", headers=recipient_headers)).status_code == 404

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
    place_path = f"{BASE}/gifting/envelopes/{envelope.id}/gifts"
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

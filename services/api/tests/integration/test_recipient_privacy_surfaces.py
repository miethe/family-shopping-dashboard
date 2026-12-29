"""A gift stays hidden from its recipient in chat, tools, imports, receipts and live events.

test_recipient_visibility.py covers the REST pages. Here Alex is a recipient who also shops.
Some hidden gifts are shared: they sit in Kid A's plan, which Alex can open, so counts, totals
and duplicate checks could give them away. Each test compares what Alex sees with and without
the hidden gifts, and the reads are repeated with the policy bypassed to prove they can fail.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.models.comment import Comment
from app.models.entity_budget import EntityBudget
from app.models.gift import Gift, GiftStatus
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftPurchaseAccount
from app.models.list import List, ListType, ListVisibility
from app.models.list_item import ListItem
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User
from app.services.gifting_agent import credential_digest
from app.services.list_item import ListItemService
from app.services.ws_manager import manager
from tests.integration.test_recipient_visibility import without_gift_predicate

pytestmark = pytest.mark.asyncio

BASE = "/api/v1"
ACTIONS = f"{BASE}/gifting/actions"
IMPORT = f"{BASE}/gifting/import"
TELESCOPE, ATLAS, KITE = "Telescope", "Star atlas", "Kite"
HIDDEN, UNKNOWN = 700_000, 800_000
# Random or time-based values. Everything else must match exactly.
VOLATILE = {
    "continuation", "expires_at", "gift_continuation", "preview_token", "receipt_id",
    "request_id", "trace_id",
}


def scrub(value):
    if isinstance(value, dict):
        return {key: scrub(item) for key, item in value.items() if key not in VOLATILE}
    return [scrub(item) for item in value] if isinstance(value, list) else value


@pytest_asyncio.fixture
async def home(client, async_engine, async_session, auth_service, test_occasion):
    people = {
        key: Person(display_name=name)
        for key, name in (("alex", "Alex"), ("sam", "Sam"), ("kid_a", "Kid A"), ("kid_b", "Kid B"))
    }
    users = {
        key: User(email=f"{key}@example.test", password_hash="unused") for key in ("alex", "sam")
    }
    event = Occurrence(occasion_id=test_occasion.id, date=date(2026, 12, 25))
    async_session.add_all([*people.values(), *users.values(), event])
    await async_session.flush()
    plans = {
        "alex": RecipientEnvelope(
            occurrence_id=event.id, person_id=people["alex"].id, planned=True
        ),
        "kid_a": RecipientEnvelope(
            occurrence_id=event.id, person_id=people["kid_a"].id, planned=True, count_allowance=2
        ),
    }
    family_list = List(
        name="Ideas for Kid A", type=ListType.ideas, visibility=ListVisibility.family,
        user_id=users["sam"].id, person_id=people["kid_a"].id, occasion_id=test_occasion.id,
    )
    wishlist = List(
        name="Alex's wishes", type=ListType.wishlist, visibility=ListVisibility.family,
        user_id=users["alex"].id, person_id=people["alex"].id,
    )
    lantern = Gift(name="Lantern", price=Decimal("5.00"), status=GiftStatus.IDEA)
    async_session.add_all([
        *plans.values(), family_list, wishlist, lantern,
        *(
            PersonBinding(user_id=users[key].id, person_id=people[key].id, verified=True)
            for key in users
        ),
    ])
    await async_session.flush()
    async_session.add(ListItem(gift_id=lantern.id, list_id=family_list.id))
    await async_session.commit()

    # Each request gets its own session, as it does outside tests.
    sessions = async_sessionmaker(async_engine, expire_on_commit=False)

    async def database():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = database
    tokens = {key: auth_service.create_access_token(user.id) for key, user in users.items()}
    return SimpleNamespace(
        event_id=event.id,
        occasion_id=test_occasion.id,
        list_id=family_list.id,
        wishlist_id=wishlist.id,
        lantern_id=lantern.id,
        plans={key: row.id for key, row in plans.items()},
        users={key: row.id for key, row in users.items()},
        tokens=tokens,
        alex={"Authorization": f"Bearer {tokens['alex']}"},
        sam={"Authorization": f"Bearer {tokens['sam']}"},
        alex_id=people["alex"].id,
        kid_a=people["kid_a"].id,
        kid_b=people["kid_b"].id,
    )


async def hide_gifts(session, home):
    """Sam's gifts for Alex: two shared with Kid A in Kid A's plan, and one for Alex alone."""
    for offset, name, status, phase, plan, price in (
        (1, TELESCOPE, GiftStatus.PURCHASED, "bought", "kid_a", "120.00"),
        (2, ATLAS, GiftStatus.IDEA, "considering", "kid_a", "30.00"),
        (3, KITE, GiftStatus.PURCHASED, "bought", "alex", "18.00"),
    ):
        gift_id = HIDDEN + offset
        session.add(Gift(
            id=gift_id, name=name, status=status, price=Decimal(price),
            creator_user_id=home.users["sam"],
        ))
        await session.flush()
        session.add_all([
            GiftPerson(gift_id=gift_id, person_id=home.alex_id, role=GiftPersonRole.RECIPIENT),
            GiftPurchaseAccount(gift_id=gift_id, user_id=home.users["sam"]),
            OccurrenceGift(
                id=gift_id, envelope_id=home.plans[plan], gift_id=gift_id, phase=phase,
                unit_price=Decimal(price),
            ),
        ])
        if plan == "kid_a":
            session.add(
                GiftPerson(gift_id=gift_id, person_id=home.kid_a, role=GiftPersonRole.RECIPIENT)
            )
    session.add_all([
        ListItem(id=HIDDEN + 1, gift_id=HIDDEN + 1, list_id=home.list_id, price=Decimal("120.00")),
        Comment(
            id=HIDDEN + 1, content=TELESCOPE, author_id=home.users["sam"], parent_type="gift",
            parent_id=HIDDEN + 1,
        ),
        Comment(
            id=HIDDEN + 2, content=TELESCOPE, author_id=home.users["sam"],
            parent_type="list_item", parent_id=HIDDEN + 1,
        ),
        EntityBudget(
            occasion_id=home.occasion_id, entity_type="gift", entity_id=HIDDEN + 1,
            budget_amount=Decimal("120.00"),
        ),
    ])
    await session.commit()


async def call(client, headers, method, path, body=None):
    response = await client.request(method, f"{BASE}{path}", headers=headers, json=body)
    return response.status_code, scrub(response.json()) if response.content else None


def action(home, kind, person=None, **fields):
    return {
        "request_id": str(uuid4()),
        "action": {
            "type": kind, "occurrence_id": home.event_id,
            "person_id": home.kid_a if person is None else person, **fields,
        },
    }


def confirmation(preview):
    return {key: preview[key] for key in ("request_id", "action", "preview_token")}


async def apply(client, headers, body):
    preview = await client.post(f"{ACTIONS}/preview", headers=headers, json=body)
    assert preview.status_code == 200, preview.text
    confirmed = confirmation(preview.json())
    result = await client.post(f"{ACTIONS}/confirm", headers=headers, json=confirmed)
    assert result.status_code == 200, result.text
    return result.json(), confirmed


def import_body(home, person, *names):
    return {
        "request_id": str(uuid4()),
        "occurrence_id": home.event_id,
        "rows": [{
            "key": "r1",
            "person": {"mode": "existing", "person_id": person},
            "gifts": [{"name": name} for name in names],
        }],
    }


def assistant_probes(home):
    def chat(message):
        return "POST", "/gifting/chat/message", {"message": message, "occurrence_id": home.event_id}

    def preview(kind, **fields):
        return "POST", "/gifting/actions/preview", action(home, kind, **fields)

    return {
        "chat context": ("GET", f"/gifting/chat/context?occurrence_id={home.event_id}", None),
        "chat who needs gifts": chat("Who still needs gifts?"),
        "chat same idea": chat(f"Save idea {TELESCOPE} for Kid A"),
        "chat same purchase": chat(f"Record purchase {ATLAS} for Kid A"),
        "action same idea": preview("save_idea", name=TELESCOPE),
        "action same purchase": preview("record_purchase", name=ATLAS),
        "action other gift counts": preview("record_purchase", name="Puzzle"),
        "action plan counts": preview("plan_recipient", target=3),
        "action budget counts": preview("set_budget", amount="40.00"),
        "action hidden placement": preview("mark_bought", placement_id=HIDDEN + 2),
        "import duplicates": (
            "POST", "/gifting/import/preview", import_body(home, home.kid_a, TELESCOPE, ATLAS)
        ),
    }


async def test_assistant_actions_and_import_ignore_hidden_gifts(
    client, async_session, home, monkeypatch
):
    probes = assistant_probes(home)

    async def snapshot(headers):
        return {name: await call(client, headers, *probe) for name, probe in probes.items()}

    before = await snapshot(home.alex)
    assert before["chat who needs gifts"][1]["reply"] == "Still need gifts for Kid A (2)."
    assert before["action hidden placement"][0] == 404
    for name, (status, _) in before.items():
        assert status == (404 if name == "action hidden placement" else 200), name
    # A review Alex opened before the surprise must still confirm after it.
    open_review = await client.post(
        f"{ACTIONS}/preview", headers=home.alex, json=action(home, "save_idea", name=TELESCOPE)
    )
    assert open_review.status_code == 200, open_review.text

    await hide_gifts(async_session, home)
    after = await snapshot(home.alex)
    for name in probes:
        assert after[name] == before[name], f"Hidden gifts change {name}"
    for name, probe in probes.items():
        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            leaked = await call(client, home.alex, *probe)
        assert leaked != before[name], f"Probe cannot detect a leak: {name}"
    # Sam, who bought them, does see them.
    assert TELESCOPE in str((await snapshot(home.sam))["chat context"])

    confirmed = await client.post(
        f"{ACTIONS}/confirm", headers=home.alex, json=confirmation(open_review.json())
    )
    assert confirmed.status_code == 200, confirmed.text
    status, context = await call(client, home.alex, *probes["chat context"])
    assert status == 200
    kid_a = next(row for row in context["people"] if row["person_id"] == home.kid_a)
    assert (kid_a["bought"], kid_a["ideas"], kid_a["remaining"]) == (0, 1, 2)
    assert len(kid_a["gifts"]) == 1


async def test_filters_sorting_and_page_ends_ignore_hidden_gifts(
    client, async_session, home, monkeypatch
):
    paths = [
        "/gifts?limit=1&sort=price_desc",
        "/gifts?statuses=purchased",
        f"/gifts?limit=1&list_ids={home.list_id}",
        f"/gifts?limit=1&occasion_ids={home.occasion_id}",
        f"/gifts?limit=1&cursor={UNKNOWN}",
        f"/lists?person_id={home.kid_a}",
        f"/lists?occasion_id={home.occasion_id}",
    ]
    before = {path: await call(client, home.alex, "GET", path) for path in paths}
    assert all(status == 200 for status, _ in before.values()), before
    assert [row["id"] for row in before[paths[0]][1]["items"]] == [home.lantern_id]
    assert before[paths[0]][1]["has_more"] is False
    await hide_gifts(async_session, home)
    for path in paths:
        assert await call(client, home.alex, "GET", path) == before[path], path
        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            leaked = await call(client, home.alex, "GET", path)
        assert leaked != before[path], f"Probe cannot detect a leak: {path}"


def direct_probes(home, base):
    gift, row, second = base + 1, base + 1, base + 2
    entity = f"/budgets/occasions/{home.occasion_id}/entities/gift/{gift}"
    return [
        ("GET", f"/gifts/{gift}", None),
        ("GET", f"/gifts/{gift}/people", None),
        ("PATCH", f"/gifts/{gift}", {"name": "Renamed"}),
        ("DELETE", f"/gifts/{gift}", None),
        ("POST", f"/gifts/{gift}/people", {"person_ids": [home.kid_b]}),
        ("DELETE", f"/gifts/{gift}/people/{home.alex_id}", None),
        ("POST", f"/gifts/{gift}/mark-purchased", {"quantity_purchased": 1}),
        ("POST", f"/gifts/{gift}/reveal/{home.alex_id}", None),
        *(
            ("PATCH", "/gifts/bulk", {"gift_ids": [gift], "action": kind, "person_id": home.kid_b})
            for kind in ("assign_recipient", "assign_purchaser", "mark_purchased", "delete")
        ),
        ("PUT", f"/list-items/{row}/status", {"status": "purchased"}),
        ("PUT", f"/list-items/{row}/assign", {"assigned_to_id": home.users["alex"]}),
        ("POST", f"/lists/{home.wishlist_id}/items", {"gift_id": gift}),
        ("POST", f"/lists/{home.list_id}/items", {"gift_id": gift}),
        *(
            probe
            for kind in ("gift", "list_item")
            for probe in (
                ("GET", f"/comments?entity_type={kind}&entity_id={row}", None),
                ("POST", "/comments", {"content": "Hi", "entity_type": kind, "entity_id": row}),
            )
        ),
        ("PATCH", f"/comments/{row}", {"content": "Edited"}),
        ("DELETE", f"/comments/{row}", None),
        ("DELETE", f"/comments/{second}", None),
        ("GET", entity, None),
        ("DELETE", entity, None),
        ("GET", f"/activity/entity/gift/{gift}", None),
        ("PATCH", f"/gifting/gifts/{gift}", {"phase": "given"}),
        ("POST", f"/gifting/occurrences/{home.event_id}/roll-call/matches",
         {"gift_id": second, "person_id": home.kid_b}),
        ("POST", "/gifting/actions/preview",
         action(home, "mark_bought", placement_id=second)),
    ]


@pytest.mark.parametrize("alex_owns_the_household", [False, True], ids=["member", "owner"])
async def test_hidden_and_unknown_ids_answer_alike(
    client, async_session, home, monkeypatch, alex_owns_the_household
):
    owner = home.users["alex" if alex_owns_the_household else "sam"]
    monkeypatch.setattr(settings, "HOUSEHOLD_OWNER_USER_ID", owner)
    await hide_gifts(async_session, home)

    async def stored():
        state = (
            (await async_session.execute(
                select(Gift.id, Gift.name, Gift.status, Gift.purchaser_id).order_by(Gift.id)
            )).all(),
            (await async_session.execute(
                select(GiftPerson.gift_id, GiftPerson.person_id).order_by(GiftPerson.id)
            )).all(),
            (await async_session.execute(
                select(ListItem.id, ListItem.status, ListItem.assigned_to).order_by(ListItem.id)
            )).all(),
            (await async_session.execute(
                select(OccurrenceGift.id, OccurrenceGift.phase).order_by(OccurrenceGift.id)
            )).all(),
            (await async_session.execute(
                select(Comment.id, Comment.content).order_by(Comment.id)
            )).all(),
            (await async_session.execute(select(EntityBudget.id))).all(),
        )
        await async_session.rollback()
        return state

    untouched = await stored()
    # The rows are real: their buyer can open them.
    for method, path, body in direct_probes(home, HIDDEN)[:2]:
        assert (await call(client, home.sam, method, path, body))[0] == 200, path

    for hidden, unknown in zip(
        direct_probes(home, HIDDEN), direct_probes(home, UNKNOWN), strict=True
    ):
        answers = []
        for probe, base in ((hidden, HIDDEN), (unknown, UNKNOWN)):
            status, body = await call(client, home.alex, *probe)
            answers.append((status, str(body).replace(str(base // 100), "ID")))
        assert answers[0] == answers[1], f"{hidden[0]} {hidden[1]} tells hidden from unknown"
        assert answers[0][0] != 403, hidden[1]
    assert await stored() == untouched


async def test_receipts_for_the_recipient_look_unknown(client, home):
    async def answers(receipt_id):
        return [
            await call(client, home.alex, method, path.format(receipt_id))
            for method, path in (
                ("GET", "/gifting/actions/receipts/{}"),
                ("POST", "/gifting/actions/receipts/{}/undo"),
                ("GET", "/gifting/import/receipts/{}"),
            )
        ]

    unknown = await answers(uuid4())
    assert {status for status, _ in unknown} == {404}
    purchase, _ = await apply(
        client, home.sam, action(home, "record_purchase", person=home.alex_id, name=TELESCOPE)
    )
    imported = await client.post(
        f"{IMPORT}/confirm", headers=home.sam, json=import_body(home, home.alex_id, KITE)
    )
    assert imported.status_code == 200, imported.text
    for receipt_id in (purchase["receipt_id"], imported.json()["receipt_id"]):
        assert await answers(receipt_id) == unknown


async def test_own_receipt_stops_answering_once_the_gift_becomes_a_surprise(client, home):
    receipt, confirmed = await apply(client, home.alex, action(home, "save_idea", name="Puzzle"))
    path = f"/gifting/actions/receipts/{receipt['receipt_id']}"
    assert (await call(client, home.alex, "GET", path))[0] == 200
    shared = await client.post(
        f"{BASE}/gifts/{receipt['gift_id']}/people", headers=home.sam,
        json={"person_ids": [home.alex_id]},
    )
    assert shared.status_code == 200, shared.text
    unknown = await call(client, home.alex, "GET", f"/gifting/actions/receipts/{uuid4()}")
    assert unknown[0] == 404
    assert await call(client, home.alex, "GET", path) == unknown
    assert await call(client, home.alex, "POST", f"{path}/undo") == unknown
    assert await call(
        client, home.alex, "POST", "/gifting/actions/confirm", confirmed
    ) == unknown


async def share_hidden_gift(session, home, person_id):
    """Sam puts a gift that Alex also receives into someone's plan."""
    envelope_id = await session.scalar(
        select(RecipientEnvelope.id).where(
            RecipientEnvelope.occurrence_id == home.event_id,
            RecipientEnvelope.person_id == person_id,
        )
    )
    session.add(Gift(id=HIDDEN + 1, name=TELESCOPE, creator_user_id=home.users["sam"]))
    await session.flush()
    session.add_all([
        GiftPerson(gift_id=HIDDEN + 1, person_id=home.alex_id, role=GiftPersonRole.RECIPIENT),
        OccurrenceGift(
            id=HIDDEN + 1, envelope_id=envelope_id, gift_id=HIDDEN + 1, phase="considering"
        ),
    ])
    await session.commit()


async def test_undoing_a_plan_does_not_disclose_a_hidden_gift_in_it(client, async_session, home):
    roll_call = f"/gifting/occurrences/{home.event_id}/roll-call"
    before = await call(client, home.alex, "GET", roll_call)
    receipt, _ = await apply(
        client, home.alex, action(home, "plan_recipient", person=home.kid_b, target=2)
    )
    await share_hidden_gift(async_session, home, home.kid_b)

    undone = await client.post(
        f"{ACTIONS}/receipts/{receipt['receipt_id']}/undo", headers=home.alex
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["status"] == "undone"
    assert await call(client, home.alex, "GET", roll_call) == before
    # The hidden gift is still in the plan for Sam.
    _, event = await call(client, home.sam, "GET", f"/gifting/occurrences/{home.event_id}")
    plan = next(row for row in event["envelopes"] if row["person_id"] == home.kid_b)
    assert [gift["name"] for gift in plan["gifts"]] == [TELESCOPE]
    assert (plan["count_allowance"], plan["money_allowance"]) == (None, None)


async def test_undoing_a_plan_with_visible_gifts_still_refuses(client, home):
    receipt, _ = await apply(
        client, home.alex, action(home, "plan_recipient", person=home.kid_b, target=2)
    )
    await apply(client, home.alex, action(home, "save_idea", person=home.kid_b, name="Puzzle"))
    status, body = await call(
        client, home.alex, "POST", f"/gifting/actions/receipts/{receipt['receipt_id']}/undo"
    )
    assert status == 409
    assert body["error"]["message"] == "This plan now has gifts and could not be undone"


async def test_undoing_a_new_recipient_does_not_say_a_gift_is_in_the_way(
    client, async_session, home
):
    body = {
        "request_id": str(uuid4()),
        "action": {
            "type": "create_recipient", "occurrence_id": home.event_id, "name": "Kid C",
            "target": 1,
        },
    }
    receipt, _ = await apply(client, home.alex, body)
    await share_hidden_gift(async_session, home, receipt["person_id"])
    status, answer = await call(
        client, home.alex, "POST", f"/gifting/actions/receipts/{receipt['receipt_id']}/undo"
    )
    assert status == 409
    assert answer["error"]["message"] == "This recipient is now used elsewhere"
    assert await async_session.scalar(
        select(func.count()).select_from(Person).where(Person.id == receipt["person_id"])
    ) == 1


async def test_live_list_events_skip_the_recipient(client, async_session, home, monkeypatch):
    async_session.add_all([
        Gift(id=HIDDEN + 1, name=TELESCOPE), Gift(id=HIDDEN + 2, name=ATLAS),
        Gift(id=HIDDEN + 3, name=KITE),
    ])
    await async_session.flush()
    async_session.add_all([
        GiftPerson(gift_id=HIDDEN + offset, person_id=home.alex_id, role=GiftPersonRole.RECIPIENT)
        for offset in (1, 2)
    ])
    await async_session.commit()
    sockets = {"alex": AsyncMock(), "sam": AsyncMock()}
    for who, socket in sockets.items():
        manager.authenticate(socket, home.tokens[who])
        for list_id in (home.list_id, home.wishlist_id):
            manager.subscribe(socket, f"list:{list_id}")

    async def add(list_id, gift_id):
        response = await client.post(
            f"{BASE}/lists/{list_id}/items", headers=home.sam, json={"gift_id": gift_id}
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def last_event():
        return sockets["sam"].send_json.await_args.args[0]["event"]

    try:
        item_id = await add(home.list_id, HIDDEN + 1)
        assert last_event() == "ADDED"
        assigned = await client.put(
            f"{BASE}/list-items/{item_id}/assign", headers=home.sam,
            json={"assigned_to_id": home.users["sam"]},
        )
        assert assigned.status_code == 200, assigned.text
        assert last_event() == "ASSIGNED"

        # Alex can see the kite until Sam puts it on Alex's own list.
        kite = f"/gifts/{HIDDEN + 3}"
        assert (await call(client, home.alex, "GET", kite))[0] == 200
        wish_id = await add(home.wishlist_id, HIDDEN + 3)
        assert (await call(client, home.alex, "GET", kite))[0] == 404
        # Removing that link makes the kite visible again, but the event still names a surprise.
        assert await ListItemService(async_session).delete(wish_id, home.users["sam"])
        assert last_event() == "DELETED"
        sockets["alex"].send_json.assert_not_awaited()

        with monkeypatch.context() as mutation:
            without_gift_predicate(mutation)
            await add(home.list_id, HIDDEN + 2)
        sockets["alex"].send_json.assert_awaited_once()
    finally:
        for socket in sockets.values():
            manager.disconnect(socket)


async def test_mcp_tools_answer_the_recipient_without_hidden_gifts(
    client, async_session, home, monkeypatch
):
    confetti_mcp = pytest.importorskip("app.confetti_mcp")
    from mcp.server.fastmcp.exceptions import ToolError

    token = "cfa_" + "A" * 43
    started = await client.post(
        f"{BASE}/gifting/chat/pair/start", json={"credential_digest": credential_digest(token)}
    )
    assert started.status_code == 201, started.text
    approved = await client.post(
        f"{BASE}/gifting/chat/pair/approve", headers=home.alex,
        json={"code": started.json()["code"]},
    )
    assert approved.status_code == 204, approved.text

    # The real connector client, sent to the app in memory instead of over the network.
    http_client = confetti_mcp.httpx.AsyncClient
    monkeypatch.setattr(confetti_mcp, "checked_addresses", AsyncMock(return_value=["127.0.0.1"]))
    monkeypatch.setattr(
        confetti_mcp.httpx, "AsyncClient",
        lambda **options: http_client(transport=ASGITransport(app=app), **options),
    )
    api = confetti_mcp.ConfettiAPI("http://127.0.0.1:1234", "synthetic")
    monkeypatch.setattr(api, "credential", lambda: token)
    reviews = []

    async def approve(text):
        reviews.append(text)
        return True

    server = confetti_mcp.create_server(api, approve)
    assert {tool.name for tool in await server.list_tools()} == {
        "gifting_context", "gifting_preview", "gifting_confirm", "gifting_receipt",
    }

    async def tool(name, **arguments):
        try:
            result = await server.call_tool(name, arguments)
        except ToolError as error:
            return {"error": str(error)}
        return result[1] if isinstance(result, tuple) else result

    def preview(kind, **fields):
        return "gifting_preview", {"action": action(home, kind, **fields)["action"]}

    probes = {
        "context": ("gifting_context", {"occurrence_id": home.event_id}),
        "same idea": preview("save_idea", name=TELESCOPE),
        "purchase counts": preview("record_purchase", name=ATLAS),
        "plan counts": preview("plan_recipient", target=3),
        "hidden placement": preview("mark_bought", placement_id=HIDDEN + 2),
    }

    async def snapshot():
        return {
            name: scrub(await tool(which, **arguments))
            for name, (which, arguments) in probes.items()
        }

    before = await snapshot()
    assert [name for name, answer in before.items() if "error" in answer] == ["hidden placement"]
    await hide_gifts(async_session, home)
    after = await snapshot()
    for name in probes:
        assert after[name] == before[name], f"Hidden gifts change MCP {name}"
    with monkeypatch.context() as mutation:
        without_gift_predicate(mutation)
        leaked = await snapshot()
    for name in probes:
        assert leaked[name] != before[name], f"Probe cannot detect a leak: MCP {name}"

    # Alex can record a gift of the same name, and its review and receipt show only that gift.
    draft = await tool("gifting_preview", **probes["same idea"][1])
    receipt = await tool("gifting_confirm", request_id=draft["request_id"])
    assert receipt["status"] == "applied"
    assert "Remaining gifts: 2 → 2" in reviews[-1]
    assert await tool("gifting_receipt", receipt_id=receipt["receipt_id"]) == receipt

    # Sam's receipt for a gift to Alex reads exactly like a receipt that does not exist.
    purchase, _ = await apply(
        client, home.sam, action(home, "record_purchase", person=home.alex_id, name="Scarf")
    )
    unknown = await tool("gifting_receipt", receipt_id=str(uuid4()))
    assert "could not find that record" in unknown["error"]
    assert await tool("gifting_receipt", receipt_id=purchase["receipt_id"]) == unknown

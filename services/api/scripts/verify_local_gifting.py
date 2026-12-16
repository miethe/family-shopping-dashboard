"""Exercise Confetti over loopback HTTP and real MCP stdio with synthetic data.

Run with uv run --extra dev --extra mcp python scripts/verify_local_gifting.py.
This creates and removes its own temporary SQLite database.
"""

import asyncio
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from datetime import date
from pathlib import Path
from uuid import uuid4

import httpx
import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PREFIX = "/api/v1"
ACTIONS = PREFIX + "/gifting/actions"
CHAT = PREFIX + "/gifting/chat"
PASSWORD = "synthetic household password"
SENTINEL = "SYNTHETIC-SECRET-BRIDGE"


async def seed():
    from app.core.database import Base, async_session_maker, engine
    from app.models import Occasion, OccasionType, Person, PersonBinding, User
    from app.models.occurrence import Occurrence, RecipientEnvelope
    from app.services.auth import AuthService

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_session_maker() as session:
        digest = AuthService().hash_password(PASSWORD)
        buyer = User(email="buyer@example.test", password_hash=digest)
        recipient = User(email="recipient@example.test", password_hash=digest)
        people = [
            Person(display_name=name)
            for name in (
                "Morgan",
                "Robin",
                "Lee",
                "Lee",
                "Taylor",
            )
        ]
        date_ = date(2027, 1, 2)
        occasion = Occasion(name="Winter Exchange", date=date_, type=OccasionType.HOLIDAY)
        other_occasion = Occasion(name="Summer Exchange", date=date_, type=OccasionType.HOLIDAY)
        session.add_all([buyer, recipient, occasion, other_occasion, *people])
        await session.flush()
        occurrence = Occurrence(occasion_id=occasion.id, date=date_)
        other = Occurrence(occasion_id=other_occasion.id, date=date_.replace(month=7))
        session.add_all(
            [
                occurrence,
                other,
                PersonBinding(user_id=buyer.id, person_id=people[0].id, verified=True),
                PersonBinding(user_id=recipient.id, person_id=people[1].id, verified=True),
            ]
        )
        await session.flush()
        session.add(
            RecipientEnvelope(
                occurrence_id=occurrence.id,
                person_id=people[1].id,
                planned=True,
                count_allowance=2,
            )
        )
        await session.commit()
        return occurrence.id, [person.id for person in people]


def ok(response, status=200):
    if response.status_code != status:
        path = response.request.url.path
        detail = "" if path.endswith(("/auth/login", "/pair/start")) else response.text
        raise AssertionError(f"{path} {response.status_code}: {detail}")
    return response.json() if response.content else None


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def request(action):
    return {"request_id": str(uuid4()), "action": action}


def confirm_body(preview):
    return {key: preview[key] for key in ("request_id", "action", "preview_token")}


TEST_MCP = """
import json
import os

from app.confetti_mcp import ConfettiAPI, create_server

# Test-only dependency injection replaces the native confirmation dialog and
# Keychain. MCP transport and Confetti HTTP requests are unchanged.
credentials = json.loads(os.environ["SYNTHETIC_CONFETTI_CREDENTIALS"])

class SyntheticAPI(ConfettiAPI):
    def credential(self):
        return credentials["token"]

local_choices = iter([False, True])

async def approve(review):
    assert "buyer@example.test" in review and "preview_token" not in review
    if "Fixture Puzzle" in review:
        return next(local_choices)
    assert "Synthetic" in review
    return True

create_server(SyntheticAPI(credentials["origin"], "fixture"), approve=approve).run()
"""


async def mcp_walk(origin, paired_buyer, paired_recipient, occurrence_id, recipient_id):
    async def call(client, name, arguments=None):
        result = await client.call_tool(name, arguments)
        assert not result.isError, result.content
        return result.structuredContent

    def session_parameters(token):
        return StdioServerParameters(
            command=sys.executable,
            args=["-c", TEST_MCP],
            env={"SYNTHETIC_CONFETTI_CREDENTIALS": json.dumps({"origin": origin, "token": token})},
        )

    async with stdio_client(session_parameters(paired_buyer)) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert tools == {
                "gifting_context",
                "gifting_preview",
                "gifting_confirm",
                "gifting_receipt",
            }
            events = await call(client, "gifting_context")
            assert len(events["occurrences"]) == 2
            context = await call(client, "gifting_context", {"occurrence_id": occurrence_id})
            assert SENTINEL in json.dumps(context)
            preview = await call(
                client,
                "gifting_preview",
                {
                    "action": {
                        "type": "save_idea",
                        "occurrence_id": occurrence_id,
                        "person_id": recipient_id,
                        "name": "Fixture Puzzle",
                        "quantity": 1,
                    }
                },
            )
            assert "preview_token" not in preview
            assert preview["coverage"]["remaining_before"] == preview["coverage"]["remaining_after"]
            arguments = {"request_id": preview["request_id"]}
            assert await call(client, "gifting_confirm", arguments) == {"status": "cancelled"}
            receipt = await call(client, "gifting_confirm", arguments)
            assert receipt["status"] == "applied"
            assert await call(client, "gifting_confirm", arguments) == receipt
            assert (
                await call(client, "gifting_receipt", {"receipt_id": receipt["receipt_id"]})
                == receipt
            )
            # Both agent clients use the same reviewed interface; only the local
            # approval dialog is injected for this synthetic rehearsal.
            chain = []

            async def apply(action):
                review = await call(client, "gifting_preview", {"action": action})
                assert "preview_token" not in review
                result = await call(client, "gifting_confirm", {"request_id": review["request_id"]})
                assert (
                    await call(client, "gifting_confirm", {"request_id": review["request_id"]})
                    == result
                )
                chain.append(result)
                return result

            created = await apply(
                {"type": "create_event", "name": "Synthetic MCP gathering", "date": "2027-12-21"}
            )
            duplicate = await client.call_tool(
                "gifting_preview",
                {
                    "action": {
                        "type": "create_event",
                        "name": "Synthetic MCP gathering",
                        "date": "2027-12-21",
                    }
                },
            )
            assert duplicate.isError and "name and date already exists" in str(duplicate.content)
            event_id = created["occurrence_id"]
            person = await apply(
                {
                    "type": "create_recipient",
                    "occurrence_id": event_id,
                    "name": "Synthetic MCP Taylor",
                    "target": 2,
                }
            )
            person_id = person["person_id"]
            common = {"occurrence_id": event_id, "person_id": person_id}
            await apply({"type": "add_to_group", **common, "group_name": "Synthetic Teachers"})
            await apply(
                {"type": "add_interests", **common, "interests": ["puzzles", " Puzzles ", "tea"]}
            )
            for action, explanation in (
                (
                    {"type": "add_to_group", **common, "group_name": "Synthetic Teachers"},
                    "already in that group",
                ),
                (
                    {"type": "add_interests", **common, "interests": ["puzzles", "tea"]},
                    "already recorded",
                ),
            ):
                duplicate = await client.call_tool("gifting_preview", {"action": action})
                assert duplicate.isError and explanation in str(duplicate.content)
            await apply({"type": "save_idea", **common, "name": "Synthetic MCP puzzle"})
    async with stdio_client(session_parameters(paired_recipient)) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            context = await call(client, "gifting_context", {"occurrence_id": occurrence_id})
            assert SENTINEL not in json.dumps(context) and "Fixture Puzzle" not in json.dumps(
                context
            )
            result = await client.call_tool(
                "gifting_receipt", {"receipt_id": receipt["receipt_id"]}
            )
            assert result.isError
    return chain


def verify_undone_rows(chain):
    from sqlalchemy import create_engine, func, select

    from app.core.config import settings
    from app.models.gift import Gift
    from app.models.occasion import Occasion
    from app.models.occurrence import (
        Occurrence,
        OccurrenceGroup,
        OccurrenceGroupMember,
        RecipientEnvelope,
    )
    from app.models.person import Person

    engine = create_engine(settings.DATABASE_URL.replace("+aiosqlite", ""))
    try:
        with engine.connect() as conn:
            for model, condition in (
                (Occurrence, Occurrence.id == chain[0]["occurrence_id"]),
                (Occasion, Occasion.name == "Synthetic MCP gathering"),
                (Person, Person.id == chain[1]["person_id"]),
                (RecipientEnvelope, RecipientEnvelope.occurrence_id == chain[0]["occurrence_id"]),
                (OccurrenceGroup, OccurrenceGroup.occurrence_id == chain[0]["occurrence_id"]),
                (OccurrenceGroupMember, OccurrenceGroupMember.person_id == chain[1]["person_id"]),
                (Gift, Gift.id == chain[-1]["gift_id"]),
            ):
                assert conn.scalar(select(func.count()).select_from(model).where(condition)) == 0
    finally:
        engine.dispose()
    print("MCP create event → person → group → interests → idea → replay; web Undo: all rows gone")


def http_walk(client, occurrence_id, people):
    from app.services.gifting_agent import credential_digest

    buyer_person, recipient_person, _, _, candidate = people

    def sign_in(name):
        return auth(
            ok(
                client.post(
                    PREFIX + "/auth/login",
                    json={
                        "email": f"{name}@example.test",
                        "password": PASSWORD,
                    },
                )
            )["token"]["access_token"]
        )

    buyer, recipient = sign_in("buyer"), sign_in("recipient")

    def pair(headers):
        token = "cfa_" + secrets.token_urlsafe(32)
        code = ok(
            client.post(
                CHAT + "/pair/start",
                json={
                    "credential_digest": credential_digest(token),
                },
            ),
            201,
        )["code"]
        assert client.get(PREFIX + "/auth/me", headers=auth(token)).status_code == 401
        ok(client.post(CHAT + "/pair/approve", headers=headers, json={"code": code}), 204)
        assert (
            client.post(
                CHAT + "/pair/approve",
                headers=headers,
                json={
                    "code": code,
                },
            ).status_code
            == 404
        )
        assert (
            ok(client.get(PREFIX + "/auth/me", headers=auth(token)))["email"]
            == ok(client.get(PREFIX + "/auth/me", headers=headers))["email"]
        )
        assert client.get(PREFIX + "/gifts", headers=auth(token)).status_code == 401
        return token

    assert "Pair a Confetti agent" in client.get(CHAT + "/pair").text
    assert client.get(CHAT + "/pair/page.js").status_code == 200
    paired_buyer, paired_recipient = pair(buyer), pair(recipient)

    def context(headers):
        return ok(
            client.get(CHAT + "/context", headers=headers, params={"occurrence_id": occurrence_id})
        )

    def talk(message, headers=buyer, **extra):
        return ok(
            client.post(
                CHAT + "/message",
                headers=headers,
                json={
                    "message": message,
                    **extra,
                },
            )
        )

    def preview(action):
        return ok(
            client.post(
                ACTIONS + "/preview",
                headers=buyer,
                json=request(
                    {
                        "occurrence_id": occurrence_id,
                        **action,
                    }
                ),
            )
        )

    def confirm(preview, headers=buyer):
        return client.post(ACTIONS + "/confirm", headers=headers, json=confirm_body(preview))

    def undo(receipt, headers=buyer):
        return client.post(
            ACTIONS + "/receipts/" + receipt["receipt_id"] + "/undo", headers=headers
        )

    # Check the deterministic front on the same synthetic HTTP server.
    for phrase in ("Add recipient Taylor", "Add Taylor"):
        reply = talk(phrase, occurrence_id=occurrence_id)
        assert reply["preview"] is None and reply["followup"]["kind"] == "target"
    for phrase in ("Save idea puzzle for Robin", "Save idea Robin likes group event for Robin"):
        reply = talk(phrase, occurrence_id=occurrence_id)
        assert reply["preview"]["action"]["type"] == "save_idea"
    event_review = talk("Add event Synthetic Santa on December 20")["preview"]
    assert event_review["action"]["type"] == "create_event"
    assert event_review["occurrence_date"].endswith("-12-20")
    for phrase in ("Add Robin to group Teachers", "Put Robin in Teachers"):
        reply = talk(phrase, occurrence_id=occurrence_id)
        assert reply["preview"]["group_is_new"] is True
    reply = talk("Robin likes puzzles and tea", occurrence_id=occurrence_id)
    assert reply["preview"]["interests_added"] == ["puzzles", "tea"]
    ambiguous_group = talk("Put Lee in Teachers", occurrence_id=occurrence_id)
    assert ambiguous_group["preview"] is None and ambiguous_group["followup"]["kind"] == "recipient"

    from app.core.config import settings

    original_mode = settings.GIFTING_ASSISTANT
    try:
        for mode in ("included", "byo", "off"):
            settings.GIFTING_ASSISTANT = mode
            status = client.post(
                CHAT + "/message", headers=buyer, json={"message": "Who still needs gifts?"}
            ).status_code
            assert status == (200 if mode == "included" else 403)
            assert client.get(CHAT + "/context", headers=auth(paired_buyer)).status_code == (
                403 if mode == "off" else 200
            )
            # Signed-in web previews stay available in every mode.
            ok(
                client.post(
                    ACTIONS + "/preview", headers=buyer, json=request(event_review["action"])
                )
            )
            pairing = client.post(
                CHAT + "/pair/start",
                json={"credential_digest": credential_digest("cfa_" + secrets.token_urlsafe(32))},
            )
            assert pairing.status_code == (403 if mode == "off" else 201)
    finally:
        settings.GIFTING_ASSISTANT = original_mode
    print(
        "Chat: event without selection, group phrases, interests, ambiguity, "
        "old gift phrases; included/byo/off"
    )

    event = talk("Who still needs gifts?")
    assert event["followup"]["kind"] == "occurrence" and event["preview"] is None
    ambiguous = talk("Plan gifts for Lee", occurrence_id=occurrence_id)
    assert ambiguous["followup"]["kind"] == "recipient" and ambiguous["preview"] is None

    creation = talk("Add recipient Alex", occurrence_id=occurrence_id)["followup"]
    assert creation["kind"] == "create_recipient"
    target = talk(
        "", continuation=creation["continuation"], selection=creation["options"][0]["selection"]
    )["followup"]
    assert target["kind"] == "target"
    assert talk("2", recipient, continuation=target["continuation"])["preview"] is None
    new = talk("2", continuation=target["continuation"])["preview"]
    assert new["action"]["target"] == 2 and new["coverage"]["target_before"] is None
    assert all(person["person_name"] != "Alex" for person in context(buyer)["people"])
    new_receipt = ok(confirm(new))
    assert ok(confirm(new)) == new_receipt
    assert undo(new_receipt, recipient).status_code == 404
    assert ok(undo(new_receipt))["status"] == "undone"
    assert ok(undo(new_receipt))["status"] == "undone"

    plan = preview({"type": "plan_recipient", "person_id": candidate, "target": 3})
    stale = preview({"type": "plan_recipient", "person_id": candidate, "target": 4})
    assert confirm(plan, recipient).status_code == 409
    plan_receipt = ok(confirm(plan))
    assert confirm(stale).status_code == 409
    budget = preview({"type": "set_budget", "person_id": candidate, "amount": "24.50"})
    budget_receipt = ok(confirm(budget))
    assert undo(plan_receipt).status_code == 409
    assert ok(undo(budget_receipt))["status"] == "undone"

    receiver_context = context(recipient)
    receiver_reply = talk("Who still needs gifts?", recipient, occurrence_id=occurrence_id)
    idea = talk(f"Save idea {SENTINEL} for Robin", occurrence_id=occurrence_id)["preview"]
    idea_receipt = ok(confirm(idea))
    assert idea["coverage"]["remaining_after"] == idea["coverage"]["remaining_before"]
    purchase = talk(f"Bought {SENTINEL} for Robin for $18", occurrence_id=occurrence_id)["preview"]
    assert purchase["action"]["type"] == "mark_bought"
    assert purchase["coverage"]["remaining_after"] == purchase["coverage"]["remaining_before"] - 1
    purchase_receipt = ok(confirm(purchase))
    assert purchase_receipt["gift_id"] == idea_receipt["gift_id"]
    assert context(recipient) == receiver_context
    direct = PREFIX + "/gifts/" + str(idea_receipt["gift_id"])
    assert client.get(direct, headers=buyer).status_code == 200
    assert client.get(direct, headers=recipient).status_code == 404
    assert undo(purchase_receipt, recipient).status_code == 404
    assert ok(undo(purchase_receipt))["status"] == "undone"
    assert SENTINEL in json.dumps(context(buyer))
    # Compare the same event with and without the concealed gift, including member aggregates.
    assert context(recipient) == receiver_context
    assert talk("Who still needs gifts?", recipient, occurrence_id=occurrence_id) == receiver_reply
    assert (
        client.post(
            ACTIONS + "/preview",
            headers=buyer,
            json=request(
                {
                    "type": "record_purchase",
                    "occurrence_id": occurrence_id,
                    "person_id": buyer_person,
                    "name": "Own gift",
                }
            ),
        ).status_code
        == 404
    )
    print(
        "HTTP: two normal sign-ins, one-time pairing, targets, budget, "
        "same-gift purchase, scope and replay"
    )
    return paired_buyer, paired_recipient, recipient_person


def main():
    # All settings are isolated before app import and the data is synthetic.
    with (
        tempfile.TemporaryDirectory(prefix="confetti-verify-") as temp,
        socket.socket() as listener,
    ):
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{Path(temp) / 'confetti.db'}"
        os.environ["JWT_SECRET_KEY"] = secrets.token_urlsafe(48)
        os.environ["ENVIRONMENT"] = "test"
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        occurrence_id, people = asyncio.run(seed())
        server = uvicorn.Server(uvicorn.Config("app.main:app", log_config=None, access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert server.started
            with httpx.Client(base_url=origin, trust_env=False) as client:
                buyer, recipient, person = http_walk(client, occurrence_id, people)
                chain = asyncio.run(mcp_walk(origin, buyer, recipient, occurrence_id, person))
                web_buyer = auth(
                    ok(
                        client.post(
                            PREFIX + "/auth/login",
                            json={
                                "email": "buyer@example.test",
                                "password": PASSWORD,
                            },
                        )
                    )["token"]["access_token"]
                )
                for receipt in reversed(chain):
                    result = ok(
                        client.post(
                            ACTIONS + "/receipts/" + receipt["receipt_id"] + "/undo",
                            headers=web_buyer,
                        )
                    )
                    assert result["status"] == "undone"
                verify_undone_rows(chain)
                ok(client.post(CHAT + "/pair/revoke", headers=auth(buyer)), 204)
                assert client.get(PREFIX + "/auth/me", headers=auth(buyer)).status_code == 401
                assert client.get(PREFIX + "/auth/me", headers=auth(recipient)).status_code == 200
                print("Revocation: buyer token denied, recipient token still valid")
        finally:
            server.should_exit = True
            thread.join(10)


if __name__ == "__main__":
    main()

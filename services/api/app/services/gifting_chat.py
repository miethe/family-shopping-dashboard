"""Local conversation parsing and resolution. All writes go through reviewed actions."""

import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from jose import JWTError, jwt
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.core.exceptions import AppException
from app.schemas.gifting_action import ActionRequest
from app.schemas.gifting_chat import ChatReply, Followup, Message, Option, Selection
from app.services.gifting import GiftingService
from app.services.gifting_action import GiftingActionService, digest

AUDIENCE = "confetti-local-chat"
PRICE = r"([0-9]{1,8}(?:\.[0-9]{1,2})?)"
HELP = (
    "Ask who still needs gifts, plan gifts for a recipient, save an idea, "
    "record a purchase, or set a recipient budget."
)


class Intent(BaseModel):
    kind: str
    recipient: str | None = None
    gift: str | None = None
    price: str | None = None
    target: int | None = None
    occurrence_id: int | None = None
    event_name: str | None = None
    person_id: int | None = None
    create: bool = False


def parse(message: str) -> Intent | None:
    message = message.strip().rstrip("?.!")
    event = None
    if match := re.fullmatch(r"(.+?)\s+(?:at|during)\s+(.+)", message, re.I):
        message, event = match.groups()
    if match := re.fullmatch(
        r"(?:who (?:still )?needs gifts|who are we missing gifts for|"
        r"what(?: is|'s) left|show (?:me )?(?:the )?gift gaps)(?: for (.+))?",
        message,
        re.I,
    ):
        return Intent(kind="read", event_name=event or match[1])
    if match := re.fullmatch(
        r"(?:set|change) (?:the )?budget for (.+?) to \$?" + PRICE, message, re.I
    ):
        person, amount = match.groups()
        return Intent(kind="set_budget", recipient=person, price=amount, event_name=event)
    if match := re.fullmatch(
        r"(?:plan|set aside|we need)\s+(?:(\d{1,10})\s+)?(?:gifts? )?for\s+(.+)",
        message,
        re.I,
    ):
        target, person = match.groups()
        return Intent(
            kind="plan_recipient",
            recipient=person,
            target=int(target) if target else None,
            event_name=event,
        )
    if match := re.fullmatch(
        r"(?:add (?:a )?(?:recipient\s+)?|create recipient\s+)(.+)", message, re.I
    ):
        return Intent(kind="plan_recipient", recipient=match[1], event_name=event)
    if match := re.fullmatch(
        r"(save idea|save|idea|record purchase|record|bought|i bought|i picked up)"
        r"\s*:?\s+(.+?)\s+for\s+(.+?)(?:\s+(?:for\s+)?\$" + PRICE + r")?",
        message,
        re.I,
    ):
        verb, gift, person, price = match.groups()
        kind = (
            "save_idea" if verb.casefold() in {"save idea", "save", "idea"} else "record_purchase"
        )
        return Intent(kind=kind, recipient=person, gift=gift, price=price, event_name=event)
    return None


def match_name(rows, value, key):
    exact = [row for row in rows if key(row).strip().casefold() == value.casefold()]
    return exact or [row for row in rows if value.casefold() in key(row).casefold()]


class GiftingChatService:
    def __init__(self, session):
        self.actions = GiftingActionService(session)
        self.gifting = GiftingService(session)

    async def binding(self, viewer):
        self.actions.repo.require_viewer(viewer)
        return digest(await self.actions.repo.require_verified_binding(viewer, lock=False))

    async def context(self, viewer, occurrence_id):
        await self.binding(viewer)
        events = [
            {"id": event.id, "name": occasion.name, "date": event.date, "closed": event.closed}
            for event, occasion in await self.actions.repo.occurrences()
        ]
        if occurrence_id is None:
            return {"occurrences": events}
        event = await self.gifting.occurrence(occurrence_id, viewer)
        roll = await self.gifting.roll_call(occurrence_id, viewer)
        visible = {person.person_id for person in roll.people}
        planned = [
            {
                **person.model_dump(
                    include={
                        "person_id",
                        "person_name",
                        "group",
                        "bought",
                        "ideas",
                        "remaining",
                        "target",
                    }
                ),
                "explicit_target": None,
            }
            for person in roll.people
        ]
        envelopes = {env.person_id: env for env in event.envelopes if env.person_id in visible}
        for person in planned:
            envelope = envelopes.get(person["person_id"])
            if envelope:
                person["explicit_target"] = envelope.count_allowance
                if envelope.count_allowance is None:
                    person["target"] = person["remaining"] = None
                person["budget"] = envelope.money_allowance
                person["gifts"] = [
                    gift.model_dump(
                        include={
                            "placement_id",
                            "name",
                            "quantity",
                            "phase",
                            "price",
                        },
                        mode="json",
                    )
                    for gift in envelope.gifts
                ]
        return {
            "occurrence": next(item for item in events if item["id"] == occurrence_id),
            "people": planned,
            "suggested_people": [
                person.model_dump(include={"person_id", "person_name", "group"})
                for person in roll.suggested_people
            ],
        }

    def continuation(self, viewer, binding, intent, kind, reply, options=()):
        token = jwt.encode(
            {
                "aud": AUDIENCE,
                "sub": str(viewer),
                "binding": binding,
                "kind": kind,
                "intent": intent.model_dump(),
                "options": [option.selection.model_dump(exclude_none=True) for option in options],
                "exp": datetime.now(UTC) + timedelta(minutes=10),
            },
            settings.JWT_SECRET_KEY,
            algorithm="HS256",
        )
        return ChatReply(
            reply=reply, followup=Followup(kind=kind, continuation=token, options=options)
        )

    def resume(self, message, viewer, binding):
        try:
            payload = jwt.decode(
                message.continuation,
                settings.JWT_SECRET_KEY,
                algorithms=["HS256"],
                audience=AUDIENCE,
            )
            if payload["sub"] != str(viewer) or payload["binding"] != binding:
                return None
            intent = Intent.model_validate(payload["intent"])
            selection = message.selection.model_dump(exclude_none=True) if message.selection else {}
            if payload["kind"] == "target":
                value = message.message.strip()
                if "target" in selection and len(selection) == 1:
                    intent.target = selection["target"]
                elif re.fullmatch(r"[0-9]{1,10}", value) and int(value) <= 2_147_483_647:
                    intent.target = int(value)
            elif selection in payload["options"]:
                for key, value in selection.items():
                    setattr(intent, key, value)
            return intent
        except (JWTError, ValidationError, KeyError):
            return None

    async def message(self, message: Message, viewer: int) -> ChatReply:
        binding = await self.binding(viewer)
        if message.continuation:
            intent = self.resume(message, viewer, binding)
            if intent is None:
                return ChatReply(reply="That choice expired. Tell me again what you want to do.")
        else:
            intent = parse(message.message)
            if intent is None:
                return ChatReply(reply=HELP)
            intent.occurrence_id = message.occurrence_id
        return await self.resolve(intent, viewer, binding)

    async def resolve(self, intent, viewer, binding):
        def ask(kind, reply, options=()):
            return self.continuation(viewer, binding, intent, kind, reply, options)

        if not intent.occurrence_id or intent.event_name:
            events = [
                (event, occasion)
                for event, occasion in await self.actions.repo.occurrences()
                if intent.kind == "read" or not event.closed
            ]
            if not events:
                return ChatReply(reply="I couldn't find an event for that request.")
            named = (
                match_name(events, intent.event_name, lambda row: row[1].name)
                if intent.event_name
                else events
            )
            if len(named) == 1 and intent.occurrence_id in (None, named[0][0].id):
                events = named
                ask_event = False
            else:
                ask_event = True
                if named and intent.occurrence_id is None:
                    events = named
            intent.event_name = None
            if ask_event:
                intent.occurrence_id = None
                return ask(
                    "occurrence",
                    "Which event do you mean?",
                    [
                        Option(
                            label=f"{occasion.name} ({event.date})",
                            selection=Selection(occurrence_id=event.id),
                        )
                        for event, occasion in events
                    ],
                )
            intent.occurrence_id = events[0][0].id

        data = await self.context(viewer, intent.occurrence_id)
        if intent.kind == "read":
            needs = [
                f"{person['person_name']} ({person['remaining']})"
                for person in data["people"]
                if person["explicit_target"] is not None and person["remaining"]
            ]
            unknown = [p["person_name"] for p in data["people"] if p["explicit_target"] is None]
            reply = (
                "Still need gifts for " + ", ".join(needs) + "."
                if needs
                else "No open gift gaps on explicit targets."
            )
            if unknown:
                reply += " Set a gift target for " + ", ".join(unknown) + "."
            if not data["people"]:
                reply = "Nobody has been planned for this event yet."
            return ChatReply(reply=reply)

        if data["occurrence"]["closed"]:
            return ChatReply(reply="Reopen the event before changing its gift plan.")
        people = data["people"] + data["suggested_people"]
        if not intent.person_id and not intent.create:
            matches = match_name(people, intent.recipient, lambda person: person["person_name"])
            group = []
            if not matches:
                group = [
                    person
                    for person in people
                    if person["group"] and person["group"].casefold() == intent.recipient.casefold()
                ]
                if not group and re.search(r"\band\b|[,;+]", intent.recipient, re.I):
                    return ChatReply(
                        reply=(
                            "Choose one recipient for this change. "
                            "A shared gift can be planned in the event."
                        )
                    )
                matches = group
            if group or len(matches) > 1:
                return ask(
                    "recipient",
                    "Which person in this group should I plan for?"
                    if group
                    else "Which recipient do you mean?",
                    [
                        Option(
                            label=person["person_name"]
                            + (f" ({person['group']})" if person["group"] else "")
                            + f" · #{person['person_id']}",
                            selection=Selection(person_id=person["person_id"]),
                        )
                        for person in matches
                    ],
                )
            if not matches:
                if intent.kind != "plan_recipient":
                    return ChatReply(
                        reply="I couldn't find that recipient. Ask to add them to the event first."
                    )
                return ask(
                    "create_recipient",
                    f"Add {intent.recipient} as a new recipient?",
                    [Option(label=f"Add {intent.recipient}", selection=Selection(create=True))],
                )
            intent.person_id = matches[0]["person_id"]

        action = {"type": intent.kind, "occurrence_id": intent.occurrence_id}
        if intent.create:
            action.update(type="create_recipient", name=intent.recipient)
        else:
            action["person_id"] = intent.person_id
        if intent.kind == "plan_recipient":
            if intent.target is None:
                return ask("target", "How many gifts should the event plan for this recipient?")
            action["target"] = intent.target
        elif intent.kind == "set_budget":
            action["amount"] = intent.price
        else:
            person = next(
                (row for row in data["people"] if row["person_id"] == intent.person_id), None
            )
            if not person:
                intent.kind = "plan_recipient"
                return ask(
                    "target",
                    "How many gifts should I plan for them first? "
                    "You can record the gift after confirming the plan.",
                )
            action.update(name=intent.gift, unit_price=intent.price)
            if intent.kind == "record_purchase":
                ideas = [
                    gift
                    for gift in person.get("gifts", [])
                    if gift["phase"] == "considering"
                    and gift["name"].casefold() == intent.gift.casefold()
                ]
                if len(ideas) == 1:
                    del action["name"]
                    action.update(type="mark_bought", placement_id=ideas[0]["placement_id"])
                elif len(ideas) > 1:
                    return ChatReply(
                        reply="Several ideas match that name. Choose the exact gift in the event."
                    )
        try:
            request = ActionRequest.model_validate({"request_id": uuid4(), "action": action})
            preview = await self.actions.preview(request, viewer)
        except ValidationError:
            return ChatReply(reply="Check the recipient name, gift count, or amount and try again.")
        except AppException as exc:
            return ChatReply(reply=exc.message)
        return ChatReply(reply="Review this change before confirming.", preview=preview)

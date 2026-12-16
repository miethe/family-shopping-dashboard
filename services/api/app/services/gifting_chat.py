"""Local conversation parsing and resolution. All writes go through reviewed actions."""

import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from jose import JWTError, jwt
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.core.exceptions import AppException
from app.schemas.gifting_action import ActionConfirmation, ActionRequest
from app.schemas.gifting_chat import ChatReply, Followup, Message, Option, Selection
from app.services.gifting import GiftingService
from app.services.gifting_action import GiftingActionService, digest
from app.services.gifting_assistant import require_chat

AUDIENCE = "confetti-local-chat"
PRICE = r"([0-9]{1,8}(?:\.[0-9]{1,2})?)"
HELP = (
    "Ask who still needs gifts, plan gifts for a recipient, save an idea, "
    "record a purchase, or set a recipient budget. Add event Secret Santa on December 20; "
    "put Taylor in group Teachers; Taylor likes puzzles and tea. "
    "Dates without a year mean the next such date; every change needs review and confirmation."
)
GIFT_INTENTS = {"record_purchase", "save_idea"}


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
    event_date: date | None = None
    group_name: str | None = None
    interests: list[str] | None = None


def parse(message: str) -> Intent | None:
    message = message.strip().rstrip("?.!").replace("’", "'")
    # An event's own name may contain "at" or "during", so read it before that split.
    if match := re.fullmatch(r"(?:add|create) (?:an? )?(?:new )?event:? (.+)", message, re.I):
        named = re.fullmatch(r"(.+) on (.+)", match[1], re.I)
        try:
            return Intent(
                kind="create_event", event_name=named[1], event_date=parse_event_date(named[2])
            )
        except (TypeError, ValueError):
            return Intent(kind="invalid_date")
    whole = message
    event = None
    if match := re.fullmatch(r"(.+?)\s+(?:at|during)\s+(.+)", message, re.I):
        message, event = match.groups()
    if match := re.fullmatch(
        r"(?:who (?:still )?needs (?:gifts?|a gift|a present|something)|"
        r"who (?:else )?(?:do we|should we) (?:still )?need (?:a gift|gifts|to shop) for|"
        r"who are we missing gifts for|"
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
        r"(save (?:a )?(?:gift )?idea|add (?:a )?(?:gift )?idea|gift idea|save|idea|"
        r"record purchase|record|bought|i bought|we bought|i picked up|we picked up)"
        r"\s*:?\s+(.+?)\s+for\s+(.+?)(?:\s+(?:for\s+)?\$" + PRICE + r")?",
        message,
        re.I,
    ):
        verb, gift, person, price = match.groups()
        kind = (
            "save_idea"
            if "idea" in verb.casefold() or verb.casefold() == "save"
            else "record_purchase"
        )
        return Intent(kind=kind, recipient=person, gift=gift, price=price, event_name=event)
    if match := re.fullmatch(
        r"add (.+?) to (?:the )?(?:group (.+)|(.+) group)", message, re.I
    ) or re.fullmatch(
        r"put (.+?) in(?:to)? (?:the )?(?:group (.+)|(.+?)(?: group)?)", message, re.I
    ):
        person, after, before = match.groups()
        return Intent(
            kind="add_to_group",
            recipient=person,
            group_name=after or before,
            event_name=event,
        )
    if match := re.fullmatch(
        r"(?:add (?:a )?(?:recipient\s+)?|create recipient\s+)(.+)", message, re.I
    ):
        return Intent(kind="plan_recipient", recipient=match[1], event_name=event)
    if match := re.fullmatch(r"(?:we|i) need (?:to (?:get|buy) )?(.+?) gifts?", message, re.I):
        return Intent(kind="plan_recipient", recipient=match[1], event_name=event)
    # "likes looking at birds" is an interest, not an event called birds.
    if match := re.fullmatch(r"(.+?) likes (.+)", whole, re.I):
        return Intent(
            kind="add_interests",
            recipient=match[1],
            interests=re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", match[2]),
        )
    return None


def parse_event_date(value: str, today: date | None = None) -> date:
    today = today or date.today()
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        pass
    for fmt in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            pass
    for fmt in ("%B %d", "%b %d"):
        try:
            # Leap-year template lets February 29 resolve to its next valid occurrence.
            parsed = datetime.strptime(value.strip() + " 2000", fmt + " %Y").date()
        except ValueError:
            continue
        for year in range(today.year, today.year + 9):
            try:
                candidate = date(year, parsed.month, parsed.day)
            except ValueError:
                continue
            if candidate >= today:
                return candidate
    raise ValueError("Use a full date or a month and day")


def match_name(rows, value, key):
    name = name_key(value)
    exact = [row for row in rows if name_key(key(row)) == name]
    return exact or [row for row in rows if name in name_key(key(row))]


def name_key(value):
    return value.strip().casefold()


def group_name_matches(label, requested):
    name = name_key(label).removeprefix("the ")
    requested = name_key(requested).removeprefix("the ")
    return name == requested or name + "s" == requested or name == requested + "s"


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
        token = self.sign_continuation(
            viewer,
            binding,
            intent,
            kind,
            options=[option.selection.model_dump(exclude_none=True) for option in options],
        )
        return ChatReply(
            reply=reply, followup=Followup(kind=kind, continuation=token, options=options)
        )

    def sign_continuation(self, viewer, binding, intent, kind, **claims):
        return jwt.encode(
            {
                "aud": AUDIENCE,
                "sub": str(viewer),
                "binding": binding,
                "kind": kind,
                "intent": intent.model_dump(),
                "exp": datetime.now(UTC) + timedelta(minutes=10),
                **claims,
            },
            settings.JWT_SECRET_KEY,
            algorithm="HS256",
        )

    def decode_continuation(self, token, viewer, binding):
        try:
            payload = jwt.decode(
                token,
                settings.JWT_SECRET_KEY,
                algorithms=["HS256"],
                audience=AUDIENCE,
            )
            if payload["sub"] != str(viewer) or payload["binding"] != binding:
                return None
            return payload
        except (JWTError, KeyError):
            return None

    def resume(self, message, payload):
        try:
            intent = Intent.model_validate(payload["intent"])
            if intent.occurrence_id and message.occurrence_id not in (None, intent.occurrence_id):
                return None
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
        except (ValidationError, KeyError):
            return None

    async def continue_gift(self, message, payload, viewer, binding):
        intent = Intent.model_validate(payload["intent"])
        unavailable = ChatReply(
            reply="This gift can only continue from its confirmed target in the same event."
        )
        if message.occurrence_id != intent.occurrence_id or message.message or message.selection:
            return unavailable
        receipt = await self.actions.repo.receipt(viewer, request_id=UUID(payload["plan_request"]))
        if (
            receipt is None
            or receipt.undone_at is not None
            or receipt.occurrence_id != intent.occurrence_id
            or receipt.confirmation_digest != payload["plan_confirmation"]
        ):
            return unavailable
        intent.person_id = receipt.person_id
        intent.create = False
        return await self.resolve(intent, viewer, binding, continuing_gift=True)

    async def message(self, message: Message, viewer: int) -> ChatReply:
        require_chat()
        binding = await self.binding(viewer)
        if message.continuation:
            payload = self.decode_continuation(message.continuation, viewer, binding)
            if payload and payload["kind"] == "gift":
                return await self.continue_gift(message, payload, viewer, binding)
            intent = self.resume(message, payload) if payload else None
            if intent is None:
                return ChatReply(reply="That choice expired. Tell me again what you want to do.")
        else:
            intent = parse(message.message)
            if intent is None:
                return ChatReply(reply=HELP)
            intent.occurrence_id = message.occurrence_id
        return await self.resolve(intent, viewer, binding)

    async def resolve(self, intent, viewer, binding, *, continuing_gift=False):
        def ask(kind, reply, options=()):
            return self.continuation(viewer, binding, intent, kind, reply, options)

        if intent.kind == "invalid_date":
            return ChatReply(reply="Which date? Use a month and day, or YYYY-MM-DD, and ask again.")
        if intent.kind == "create_event":
            try:
                request = ActionRequest.model_validate(
                    {
                        "request_id": uuid4(),
                        "action": {
                            "type": "create_event",
                            "name": intent.event_name,
                            "date": intent.event_date,
                        },
                    }
                )
                preview = await self.actions.preview(request, viewer)
                return ChatReply(
                    reply="Review the event name and full date before confirming.", preview=preview
                )
            except ValidationError:
                return ChatReply(reply="Check the event name and date and try again.")
            except AppException as exc:
                return ChatReply(reply=exc.message)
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
            if not any(person["explicit_target"] is not None for person in data["people"]):
                return ChatReply(
                    reply=(
                        "No gift targets are set for this event yet. "
                        "Tell me who you’re shopping for, for example “Plan gifts for [name]”, "
                        "and I’ll ask how many."
                    )
                )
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
            return ChatReply(reply=reply)

        if data["occurrence"]["closed"]:
            return ChatReply(reply="Reopen the event before changing its gift plan.")
        people = data["people"] + data["suggested_people"]
        if not intent.person_id and not intent.create:
            recipient_key = name_key(intent.recipient)
            groups = await self.gifting.recipient_groups(intent.occurrence_id, viewer)
            members_by_group = defaultdict(set)
            for group in groups.groups:
                members_by_group[name_key(group.name)].update(
                    member.person_id for member in group.people if not member.is_own
                )
            # Legacy roll-call labels can include candidates who have not joined the event.
            for person in people:
                if person["group"]:
                    members_by_group[name_key(person["group"])].add(person["person_id"])
            if recipient_key in members_by_group:
                matched_groups = [recipient_key]
            else:
                matched_groups = [
                    label for label in members_by_group if group_name_matches(label, recipient_key)
                ]
            if matched_groups:
                eligible = set().union(*(members_by_group[label] for label in matched_groups))
                matches = [
                    person
                    for person in people
                    if person["person_id"] in eligible
                    or name_key(person["person_name"]) == recipient_key
                ]
                if not matches:
                    return ChatReply(reply="That group has no eligible recipients for this change.")
            else:
                matches = match_name(people, intent.recipient, lambda person: person["person_name"])
            confirm_single = False
            if len(matches) == 1:
                candidate = matches[0]
                confirm_single = name_key(candidate["person_name"]) != recipient_key or (
                    intent.kind in GIFT_INTENTS and candidate.get("explicit_target") is None
                )
            if matched_groups or len(matches) > 1 or confirm_single:
                return ask(
                    "recipient",
                    "Which recipient do you mean?",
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
                if re.search(r"\band\b|[,;+]", intent.recipient, re.I):
                    return ChatReply(
                        reply=(
                            "Choose one recipient for this change. "
                            "A shared gift can be planned in the event."
                        )
                    )
                if intent.kind not in GIFT_INTENTS | {"plan_recipient"}:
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
        review_reply = "Review this change before confirming."
        plan_first = False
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
        elif intent.kind == "add_to_group":
            action["group_name"] = intent.group_name
        elif intent.kind == "add_interests":
            action["interests"] = intent.interests
        else:
            person = next(
                (row for row in data["people"] if row["person_id"] == intent.person_id), None
            )
            explicit_target = person["explicit_target"] if person else None
            if continuing_gift and (not person or explicit_target != intent.target):
                return ChatReply(reply="The gift target changed. Ask again for a fresh review.")
            if not continuing_gift and (explicit_target is None or intent.target is not None):
                if intent.target is None:
                    return ask("target", "How many gifts should I plan for this recipient first?")
                action.update(
                    type="create_recipient" if intent.create else "plan_recipient",
                    target=intent.target,
                )
                plan_first = True
                review_reply = (
                    "Review and confirm the gift target. Then tap Continue with gift "
                    "to review the gift separately."
                )
            else:
                action.update(name=intent.gift, unit_price=intent.price)
            if action["type"] == "record_purchase":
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
            return ChatReply(
                reply=(
                    "Check the names, gift count, amount, or interests "
                    "(1 to 10 short entries) and try again."
                )
            )
        except AppException as exc:
            return ChatReply(reply=exc.message)
        if continuing_gift and preview.coverage.target_before != intent.target:
            return ChatReply(reply="The gift target changed. Ask again for a fresh review.")
        gift_continuation = None
        if plan_first:
            confirmation = ActionConfirmation(
                **request.model_dump(), preview_token=preview.preview_token
            )
            gift_continuation = self.sign_continuation(
                viewer,
                binding,
                intent,
                "gift",
                plan_request=str(request.request_id),
                plan_confirmation=digest(confirmation.model_dump(mode="json")),
            )
        return ChatReply(reply=review_reply, preview=preview, gift_continuation=gift_continuation)

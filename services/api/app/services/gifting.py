"""Allowance rules and DTO assembly. Null allowances mean unset; zero is a real cap."""

import hmac
from collections import defaultdict
from datetime import date
from decimal import Decimal

from app.core.config import settings
from app.core.exceptions import AppException, NotFoundError, ValidationError
from app.models.gift import GiftStatus
from app.models.occurrence import Occurrence
from app.models.person import Person
from app.repositories.gifting import GiftingRepository
from app.schemas.gifting import (
    ClosetGift,
    ClosetShelf,
    ClosetState,
    ClosetView,
    EnvelopeView,
    EventRollup,
    GiftCard,
    MatchReceipt,
    OccurrenceView,
    PersonView,
    PlacementCreate,
    RollCallPerson,
    RollCallView,
    Totals,
    UnmatchedIdea,
    YearRollup,
)


def sum_totals(rows) -> Totals:
    result = Totals()
    for row in rows:
        for field in ("spent", "planned", "purchased_count", "unknown_prices"):
            setattr(result, field, getattr(result, field) + getattr(row, field))
        for phase, count in row.phases.items():
            result.phases[phase] += count
    return result


def closet_state(phase: str, status: GiftStatus) -> ClosetState:
    if phase == "given":
        return "given"
    if phase == "wrapped":
        return "wrapped"
    if phase in ("bought", "in_hand"):
        return "bought"
    return "to_buy" if status == GiftStatus.SELECTED else "idea"


def is_child(birthdate: date | None, event_date: date) -> bool:
    if birthdate is None or birthdate > event_date:
        return False
    age = event_date.year - birthdate.year
    age -= (event_date.month, event_date.day) < (birthdate.month, birthdate.day)
    return age < 18


def match_undo_token(item, occurrence_id: int, user_id: int) -> str:
    # Scope the receipt to this match and its actor without storing a new column.
    payload = f"roll-call:{user_id}:{occurrence_id}:{item.id}:{item.gift_id}:{item.created_at}"
    return hmac.digest(settings.JWT_SECRET_KEY.encode(), payload.encode(), "sha256").hex()


class GiftingService:
    def __init__(self, session):
        self.repo = GiftingRepository(session)

    async def occurrences(self, user_id: int) -> list[OccurrenceView]:
        placements = await self.repo.placements(user_id)
        envelope_rows = await self.repo.envelopes(user_id)
        views = []
        for occurrence, occasion in await self.repo.occurrences():
            envelopes = []
            for envelope, person, own in envelope_rows:
                if envelope.occurrence_id != occurrence.id:
                    continue
                gifts = [
                    GiftCard(
                        id=gift.id,
                        name=gift.name,
                        url=gift.url,
                        price=item.unit_price,
                        placement_id=item.id,
                        phase=item.phase,
                        quantity=item.quantity,
                    )
                    for item, gift in placements
                    if item.envelope_id == envelope.id
                ]
                totals = Totals()
                for gift in gifts:
                    totals.phases[gift.phase] += gift.quantity
                    cost = (gift.price or Decimal("0")) * gift.quantity
                    totals.planned += cost
                    if gift.price is None:
                        totals.unknown_prices += gift.quantity
                    if gift.phase != "considering":
                        totals.spent += cost
                        totals.purchased_count += gift.quantity
                envelopes.append(
                    EnvelopeView(
                        id=envelope.id,
                        person_id=person.id,
                        person_name=person.display_name,
                        is_own=own,
                        money_allowance=None if own else envelope.money_allowance,
                        count_allowance=None if own else envelope.count_allowance,
                        remaining_money=None
                        if own or envelope.money_allowance is None
                        else envelope.money_allowance - totals.spent,
                        remaining_count=None
                        if own or envelope.count_allowance is None
                        else envelope.count_allowance - totals.purchased_count,
                        gifts=gifts,
                        **({} if own else totals.model_dump()),
                    )
                )
            totals = sum_totals(e for e in envelopes if not e.is_own)
            views.append(
                OccurrenceView(
                    id=occurrence.id,
                    occasion_id=occasion.id,
                    name=occasion.name,
                    date=occurrence.date,
                    closed=occurrence.closed,
                    budget_total=occurrence.budget_total,
                    allocated=sum(
                        (e.money_allowance or Decimal("0") for e in envelopes), Decimal("0")
                    ),
                    remaining_money=None
                    if occurrence.budget_total is None
                    else occurrence.budget_total - totals.spent,
                    envelopes=envelopes,
                    **totals.model_dump(),
                )
            )
        return views

    async def occurrence(self, identifier, user_id) -> OccurrenceView:
        await self.repo.require(Occurrence, identifier)
        return next(row for row in await self.occurrences(user_id) if row.id == identifier)

    async def closet(self, identifier: int, user_id: int) -> ClosetView:
        occurrence, name = await self.repo.closet_event(identifier)
        gifts_by_envelope: dict[int, list[ClosetGift]] = defaultdict(list)
        for item, gift in await self.repo.placements(user_id, occurrence_id=identifier):
            gifts_by_envelope[item.envelope_id].append(
                ClosetGift(
                    id=item.id,
                    name=gift.name,
                    url=gift.url,
                    image_url=gift.image_url,
                    price=item.unit_price,
                    quantity=item.quantity,
                    state=closet_state(item.phase, gift.status),
                )
            )

        shelves = []
        for person, envelope_id, own, linked, money, count in await self.repo.closet_recipients(
            occurrence, user_id
        ):
            gifts = gifts_by_envelope.get(envelope_id, [])
            # Capture can create a blank envelope as a side effect. An empty shelf
            # needs evidence of participation independent of that capture.
            if not (own or linked or money is not None or count is not None or gifts):
                continue
            shelves.append(
                (
                    (
                        not is_child(person.birthdate, occurrence.date),
                        person.display_name.casefold(),
                        person.id,
                    ),
                    ClosetShelf(
                        person_id=person.id,
                        person_name=person.display_name,
                        photo_url=person.photo_url,
                        is_own=own,
                        gifts=gifts,
                    ),
                )
            )
        return ClosetView(
            name=name,
            date=occurrence.date,
            shelves=[shelf for _, shelf in sorted(shelves, key=lambda row: row[0])],
        )

    async def roll_call_people(self, occurrence, user_id):
        placements = defaultdict(list)
        for item, _ in await self.repo.placements(user_id, occurrence_id=occurrence.id):
            placements[item.envelope_id].append(item)
        people = []
        for person, envelope_id, own, linked, money, count in await self.repo.closet_recipients(
            occurrence, user_id
        ):
            items = placements[envelope_id]
            # Match the Closet's participation rule. A hidden capture can leave
            # an incidental envelope, which alone must never add a row.
            if own or not (linked or money is not None or count is not None or items):
                continue
            bought = sum(item.quantity for item in items if item.phase != "considering")
            ideas = sum(item.quantity for item in items if item.phase == "considering")
            target = count if count is not None else 1
            row = RollCallPerson(
                person_id=person.id,
                person_name=person.display_name,
                photo_url=person.photo_url,
                is_child=is_child(person.birthdate, occurrence.date),
                bought=bought,
                ideas=ideas,
                remaining=max(0, target - bought),
                target=target,
            )
            people.append((envelope_id, row))
        return sorted(
            people,
            key=lambda pair: (
                -pair[1].remaining,
                not pair[1].is_child,
                pair[1].bought,
                pair[1].person_name.casefold(),
                pair[1].person_id,
            ),
        )

    async def roll_call(self, identifier, user_id):
        occurrence, name = await self.repo.closet_event(identifier)
        return RollCallView(
            name=name,
            date=occurrence.date,
            closed=occurrence.closed,
            people=[row for _, row in await self.roll_call_people(occurrence, user_id)],
            ideas=[
                UnmatchedIdea(
                    id=gift.id,
                    name=gift.name,
                    image_url=gift.image_url,
                    price=gift.sale_price if gift.sale_price is not None else gift.price,
                )
                for gift in await self.repo.unmatched_ideas(user_id)
            ],
        )

    async def match_idea(self, identifier, data, user_id):
        occurrence, _ = await self.repo.closet_event(identifier)
        if occurrence.closed:
            raise AppException("CONFLICT", "Reopen the event to match ideas", 409)
        gift = await self.repo.lock_gift(data.gift_id)
        if not await self.repo.unmatched_ideas(user_id, gift_id=gift.id):
            raise NotFoundError(message="Unmatched idea not found")
        for envelope, row in await self.roll_call_people(occurrence, user_id):
            if row.person_id == data.person_id and row.remaining > 0:
                item = await self.repo.save_placement(
                    envelope, PlacementCreate(gift_id=gift.id), gift
                )
                return MatchReceipt(
                    placement_id=item.id, undo_token=match_undo_token(item, identifier, user_id)
                )
        raise NotFoundError(message="Recipient still needing a gift not found")

    async def undo_match(self, identifier, placement_id, data, user_id):
        occurrence, _ = await self.repo.closet_event(identifier)
        if occurrence.closed:
            raise AppException("CONFLICT", "Reopen the event to undo a match", 409)
        recipients = {envelope for envelope, _ in await self.roll_call_people(occurrence, user_id)}
        for item, _ in await self.repo.placements(user_id, occurrence_id=identifier):
            if (
                item.id == placement_id
                and item.envelope_id in recipients
                and hmac.compare_digest(
                    data.undo_token, match_undo_token(item, identifier, user_id)
                )
            ):
                if await self.repo.remove_considering_placement(placement_id):
                    return
                raise AppException("CONFLICT", "This gift has moved on from the ideas stage", 409)
        raise NotFoundError(message="Matched idea not found")

    async def create(self, data, user_id):
        row = await self.repo.create_occurrence(data)
        return await self.occurrence(row.id, user_id)

    async def close(self, identifier, data, user_id):
        row = await self.repo.require(Occurrence, identifier)
        row.closed = data.closed
        await self.repo.save(row)
        return await self.occurrence(identifier, user_id)

    async def allowance(self, identifier, person_id, data, user_id):
        await self.repo.allowance(identifier, person_id, data)
        return await self.occurrence(identifier, user_id)

    async def place(self, envelope_id, data, user_id):
        item, gift = await self.repo.place(envelope_id, data)
        return GiftCard(
            id=gift.id,
            name=gift.name,
            url=gift.url,
            price=item.unit_price,
            placement_id=item.id,
            quantity=item.quantity,
            phase=item.phase,
        )

    async def phase(self, identifier, data, user_id):
        # Checking visible placements also protects private legacy list items.
        visible = {item.id for item, _ in await self.repo.placements(user_id)}
        if identifier not in visible:
            raise NotFoundError()
        item = await self.repo.lock_placement(identifier)
        if item is None:
            raise NotFoundError()
        # All phases are directly selectable, allowing corrections and returns.
        item.phase = data.phase
        await self.repo.save(item)
        return {"id": item.id, "phase": item.phase}

    async def capture(self, data, user_id):
        if not data.name.strip():
            raise ValidationError(message="Give the idea a name")
        if data.occurrence_id is not None and data.person_id is None:
            raise ValidationError(message="Choose a recipient for an event gift")
        row = await self.repo.capture(data, user_id)
        return GiftCard(id=row.id, name=row.name, url=row.url, price=row.price)

    async def ideas(self, user_id):
        return [
            GiftCard(id=g.id, name=g.name, url=g.url, price=g.price)
            for g in await self.repo.idea_cards(user_id)
        ]

    async def person(self, identifier, user_id):
        person = await self.repo.require(Person, identifier)
        groups = {"ideas": {}, "wishlist": {}}
        for gift, kind in await self.repo.person_lists(identifier, user_id):
            groups[kind.value][gift.id] = GiftCard(
                id=gift.id, name=gift.name, url=gift.url, price=gift.price
            )
        for gift in await self.repo.floating_ideas(identifier):
            groups["ideas"][gift.id] = GiftCard(
                id=gift.id, name=gift.name, url=gift.url, price=gift.price
            )
        occurrences = [
            o
            for o in await self.occurrences(user_id)
            if any(e.person_id == identifier for e in o.envelopes)
        ]
        past = [
            g
            for o in occurrences
            for e in o.envelopes
            if e.person_id == identifier
            for g in e.gifts
            if g.phase == "given"
        ]
        return PersonView(
            id=person.id,
            name=person.display_name,
            interests=person.interests or [],
            ideas=list(groups["ideas"].values()),
            wishlist=list(groups["wishlist"].values()),
            past_gifts=past,
            occasions=occurrences,
        )

    async def rollup(self, year, user_id):
        occurrences = [o for o in await self.occurrences(user_id) if o.date.year == year]
        groups = {}
        for row in occurrences:
            groups.setdefault(row.occasion_id, []).append(row)
        events = []
        for occasion_id, rows in groups.items():
            budgets = [r.budget_total for r in rows]
            events.append(
                EventRollup(
                    occasion_id=occasion_id,
                    name=rows[0].name,
                    budget_total=sum(budgets, Decimal("0"))
                    if all(b is not None for b in budgets)
                    else None,
                    allocated=sum((r.allocated for r in rows), Decimal("0")),
                    occurrences=rows,
                    **sum_totals(rows).model_dump(),
                )
            )
        budgets = [e.budget_total for e in events]
        return YearRollup(
            year=year,
            events=events,
            allocated=sum((e.allocated for e in events), Decimal("0")),
            budget_total=sum(budgets, Decimal("0"))
            if budgets and all(b is not None for b in budgets)
            else None,
            **sum_totals(events).model_dump(),
        )

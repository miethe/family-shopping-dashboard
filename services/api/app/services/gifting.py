"""Allowance rules and DTO assembly. Null allowances mean unset; zero is a real cap."""

import hmac
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal

from app.core.config import settings
from app.core.exceptions import AppException, NotFoundError, ValidationError
from app.family_record.repository import FamilyRecordRepository
from app.models.gift import GiftStatus
from app.models.occurrence import Occurrence
from app.models.person import Person
from app.repositories.gift_visibility import masked_wish_ids
from app.repositories.gifting import GiftingRepository
from app.repositories.placement_status import STANDALONE_STATUS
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
from app.schemas.recipient_groups import (
    BudgetSegment,
    GroupCandidate,
    GroupPerson,
    RecipientGroupsView,
)
from app.services.catalog import catalog_entry
from app.services.recipient_groups import group_card, is_covered, person_progress, sum_progress


def sum_totals(rows) -> Totals:
    result = Totals()
    for row in rows:
        for field in ("spent", "planned", "purchased_count", "unknown_prices"):
            setattr(result, field, getattr(result, field) + getattr(row, field))
        for phase, count in row.phases.items():
            result.phases[phase] += count
    return result


def roll_call_counts(items, count_allowance: int | None) -> tuple[int, int, int]:
    bought = sum(item.quantity for item in items if item.phase != "considering")
    ideas = sum(item.quantity for item in items if item.phase == "considering")
    target = count_allowance if count_allowance is not None else 1
    return bought, ideas, target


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
        self.session = session
        self.repo = GiftingRepository(session)
        self.family = FamilyRecordRepository(session)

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
                if not (gifts or envelope.planned or envelope.money_allowance is not None
                        or envelope.count_allowance is not None):
                    continue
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
                        id=envelope.public_id,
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
            visible_envelopes = [e for e in envelopes if not e.is_own]
            totals = sum_totals(visible_envelopes)
            # The viewer's own allowance is hidden and excluded from the warning.
            allocated = sum(
                (e.money_allowance or Decimal("0") for e in visible_envelopes), Decimal("0")
            )
            budget = occurrence.budget_total
            views.append(
                OccurrenceView(
                    id=occurrence.id,
                    occasion_id=occasion.id,
                    name=occasion.name,
                    date=occurrence.date,
                    closed=occurrence.closed,
                    budget_total=occurrence.budget_total,
                    allocated=allocated,
                    allowance_over_budget=allocated - budget
                    if budget is not None and allocated > budget else None,
                    gifts_not_given=sum(totals.phases.values()) - totals.phases["given"],
                    people_without_bought_gifts=sum(
                        e.purchased_count == 0 for e in visible_envelopes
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

    async def closet_gifts(self, identifier: int, user_id: int):
        gifts_by_envelope: dict[int, list[ClosetGift]] = defaultdict(list)
        for item, gift in await self.repo.placements(user_id, occurrence_id=identifier):
            gifts_by_envelope[item.envelope_id].append(
                ClosetGift(
                    id=item.id,
                    name=gift.name,
                    url=gift.url,
                    image_url=gift.image_url,
                    brand=catalog_entry(gift.brand) if gift.brand is not None else None,
                    price=item.unit_price,
                    quantity=item.quantity,
                    state=closet_state(
                        item.phase, (gift.extra_data or {}).get(STANDALONE_STATUS, gift.status)
                    ),
                )
            )

        return gifts_by_envelope

    async def closet(self, identifier: int, user_id: int) -> ClosetView:
        occurrence, name = await self.repo.closet_event(identifier)
        gifts_by_envelope = await self.closet_gifts(identifier, user_id)
        shelves = []
        for person, envelope_id, own, _linked, money, count, planned in await self.repo.closet_recipients(
            occurrence, user_id
        ):
            gifts = gifts_by_envelope.get(envelope_id, [])
            # Capture can create a blank envelope as a side effect. An empty shelf
            # needs evidence of participation independent of that capture.
            if not (own or planned or money is not None or count is not None or gifts):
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

    async def recipient_groups(self, identifier: int, user_id: int) -> RecipientGroupsView:
        occurrence, name = await self.repo.closet_event(identifier)
        gifts_by_envelope = await self.closet_gifts(identifier, user_id)
        people = {}
        children = set()
        participants = set()
        for person, envelope, own, linked, money, count, planned in sorted(
            await self.repo.closet_recipients(occurrence, user_id, include_candidates=True),
            key=lambda row: (row[0].display_name.casefold(), row[0].id),
        ):
            gifts = [] if own else gifts_by_envelope.get(envelope, [])
            progress = None if own else person_progress(gifts)
            people[person.id] = GroupPerson(
                person_id=person.id,
                person_name=person.display_name,
                photo_url=person.photo_url,
                is_own=own,
                gifts=gifts,
                progress=progress,
                count_target=None if own else count,
                money_target=None if own else money,
                covered=None if own else is_covered(progress, count, money),
            )
            if own or linked or planned or money is not None or count is not None or gifts:
                participants.add(person.id)
            if is_child(person.birthdate, occurrence.date):
                children.add(person.id)

        configured = {}
        explicit_members = defaultdict(set)
        for group, person_id in await self.repo.occurrence_groups(identifier):
            configured[group.name_key] = group
            if person_id is not None:
                explicit_members[group.name_key].add(person_id)

        legacy = {}
        legacy_members = defaultdict(set)
        for group, person_id in await self.repo.legacy_groups():
            key = group.name.casefold()
            if key not in configured and person_id in participants:
                legacy.setdefault(key, group)
                legacy_members[key].add(person_id)

        # Event membership can replace the default Kids membership. Remaining
        # participating children start in Kids even on plans created before groups.
        if "kids" not in configured:
            legacy_members["kids"].update(children & participants)

        groups = []
        for key in dict.fromkeys(("kids", *legacy, *configured)):
            saved = configured.get(key)
            shape = saved.shape if saved else "per_person"
            is_kids = key == "kids" and shape == "per_person"
            members = explicit_members[key] if saved else legacy_members[key]
            if not saved and not members:
                continue
            rows = []
            for person_id, row in people.items():
                if person_id not in members:
                    continue
                if row.is_own or not saved or shape != "per_person":
                    rows.append(row)
                    continue
                count = saved.count_target if saved.count_target is not None else row.count_target
                money = saved.money_target if saved.money_target is not None else row.money_target
                rows.append(
                    row.model_copy(
                        update={
                            "count_target": count,
                            "money_target": money,
                            "covered": is_covered(row.progress, count, money),
                        }
                    )
                )
            groups.append(
                group_card(
                    f"event-{saved.id}"
                    if saved
                    else f"legacy-{legacy[key].id}"
                    if key in legacy
                    else "kids",
                    saved.name if saved else legacy[key].name if key in legacy else "Kids",
                    shape,
                    rows,
                    is_kids=is_kids,
                    count=saved.count_target if saved else None,
                    money=saved.money_target if saved else None,
                )
            )

        # Membership can overlap. Split the holiday bar once per person, in
        # displayed group order, while preserving every group's own rollup.
        placed = set()
        segments = []
        for group in groups:
            rows = [row for row in group.people if row.person_id not in placed and not row.is_own]
            placed.update(row.person_id for row in group.people)
            if rows:
                progress = sum_progress(rows)
                segments.append(
                    BudgetSegment(
                        id=group.id,
                        name=group.name,
                        spent=progress.spent,
                        planned=progress.planned,
                    )
                )
        ungrouped = [row for key, row in people.items() if key in participants - placed]
        visible_ungrouped = [row for row in ungrouped if not row.is_own]
        if visible_ungrouped:
            progress = sum_progress(visible_ungrouped)
            segments.append(
                BudgetSegment(
                    id="ungrouped",
                    name="Ungrouped",
                    spent=progress.spent,
                    planned=progress.planned,
                )
            )
        return RecipientGroupsView(
            name=name,
            date=occurrence.date,
            closed=occurrence.closed,
            budget_total=occurrence.budget_total,
            total=sum_progress(
                [row for key, row in people.items() if key in participants | placed]
            ),
            segments=segments,
            groups=groups,
            ungrouped=ungrouped,
            candidates=[
                GroupCandidate(id=row.person_id, name=row.person_name, photo_url=row.photo_url)
                for row in people.values()
            ],
        )

    async def create_recipient_group(self, identifier, data, user_id):
        await self.repo.create_occurrence_group(identifier, data)
        return await self.recipient_groups(identifier, user_id)

    async def roll_call_people(self, occurrence, user_id, recipients):
        placements = defaultdict(list)
        for item, _ in await self.repo.placements(user_id, occurrence_id=occurrence.id):
            placements[item.envelope_id].append(item)
        people = []
        suggestions = []
        for person, envelope, own, linked, money, count, planned in recipients:
            if own:
                continue
            items = placements[envelope]
            bought, ideas, target = roll_call_counts(items, count)
            row = RollCallPerson(
                person_id=person.id,
                person_name=person.display_name,
                photo_url=person.photo_url,
                is_child=is_child(person.birthdate, occurrence.date),
                linked=linked,
                bought=bought,
                ideas=ideas,
                remaining=max(0, target - bought),
                target=target,
            )
            # A hidden gift can create an incidental envelope. Treat it as absent
            # until participation is established independently or a placement is visible.
            if planned or money is not None or count is not None or items:
                people.append((envelope, row))
            else:
                suggestions.append((None, row))
        for rows in (people, suggestions):
            rows.sort(key=lambda pair: (
                -pair[1].remaining,
                not pair[1].is_child,
                pair[1].bought,
                pair[1].person_name.casefold(),
                pair[1].person_id,
            ))
        suggestions.sort(key=lambda pair: not pair[1].linked)
        return people, suggestions

    async def roll_call_groups(self, identifier, people):
        configured = await self.repo.occurrence_groups(identifier)
        overridden = {group.name_key for group, _ in configured}
        members = defaultdict(dict)
        for group, person_id in await self.repo.legacy_groups():
            key = group.name.casefold()
            if key not in overridden:
                members[person_id][key] = group.name
        for group, person_id in configured:
            members[person_id][group.name_key] = group.name
        priority = {"kids": 0, "us": 1, "extended family": 2}
        for person in people:
            groups = members[person.person_id]
            if person.is_child and "kids" not in overridden:
                groups.setdefault("kids", "Kids")
            if groups:
                key = min(groups, key=lambda key: (priority.get(key, 3), key))
                person.group = groups[key]

    async def roll_call(self, identifier, user_id):
        occurrence, name = await self.repo.closet_event(identifier)
        recipients = await self.repo.closet_recipients(occurrence, user_id, include_candidates=True)
        rows, suggestions = await self.roll_call_people(occurrence, user_id, recipients)
        people = [row for _, row in rows]
        suggested_people = [row for _, row in suggestions]
        await self.roll_call_groups(identifier, people + suggested_people)
        return RollCallView(
            name=name,
            date=occurrence.date,
            closed=occurrence.closed,
            roster="planned" if people else "suggested",
            people=people,
            suggested_people=suggested_people,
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

    async def plan_everyone(self, identifier, user_id):
        occurrence = await self.repo.lock_occurrence(identifier)
        if occurrence.closed:
            raise AppException("CONFLICT", "Reopen the event to add recipients", 409)
        recipients = await self.repo.closet_recipients(occurrence, user_id, include_candidates=True)
        for person, _, _, _, money, count, planned in recipients:
            if not planned and money is None and count is None:
                await self.repo.start_planning(identifier, person.id)
        await self.session.commit()
        return await self.roll_call(identifier, user_id)

    async def match_idea(self, identifier, data, user_id):
        occurrence = await self.repo.lock_occurrence(identifier)
        if occurrence.closed:
            raise AppException("CONFLICT", "Reopen the event to match ideas", 409)
        gift = await self.repo.lock_gift(data.gift_id)
        if not await self.repo.unmatched_ideas(user_id, gift_id=gift.id):
            raise NotFoundError(message="Unmatched idea not found")
        recipients = await self.repo.closet_recipients(occurrence, user_id, include_candidates=True)
        people, suggestions = await self.roll_call_people(occurrence, user_id, recipients)
        for _, row in people + suggestions:
            if row.person_id == data.person_id and row.remaining > 0:
                envelope = await self.repo.ensure_envelope(identifier, row.person_id)
                await self.session.flush()
                item = await self.repo.save_placement(
                    envelope.id, PlacementCreate(gift_id=gift.id), gift
                )
                return MatchReceipt(
                    placement_id=item.id, undo_token=match_undo_token(item, identifier, user_id)
                )
        raise NotFoundError(message="Recipient still needing a gift not found")

    async def undo_match(self, identifier, placement_id, data, user_id):
        occurrence, _ = await self.repo.closet_event(identifier)
        if occurrence.closed:
            raise AppException("CONFLICT", "Reopen the event to undo a match", 409)
        candidates = await self.repo.closet_recipients(occurrence, user_id)
        people, _ = await self.roll_call_people(occurrence, user_id, candidates)
        recipients = {envelope for envelope, _ in people}
        for item, gift in await self.repo.placements(user_id, occurrence_id=identifier):
            if (
                item.id == placement_id
                and item.envelope_id in recipients
                and hmac.compare_digest(
                    data.undo_token, match_undo_token(item, identifier, user_id)
                )
            ):
                if await self.repo.remove_considering_placement(
                    placement_id, gift.id, envelope_id=item.envelope_id
                ):
                    return
                raise AppException("CONFLICT", "This gift has moved on from the ideas stage", 409)
        raise NotFoundError(message="Matched idea not found")

    async def create(self, data, user_id):
        row = await self.repo.create_occurrence(data)
        return await self.occurrence(row.id, user_id)

    async def close(self, identifier, data, user_id):
        row = await self.repo.lock_occurrence(identifier)
        if row.closed != data.closed:
            row.closed = data.closed
            row.updated_at = datetime.now(UTC)
        await self.repo.save(row)
        return await self.occurrence(identifier, user_id)

    async def allowance(self, identifier, person_id, data, user_id):
        await self.repo.allowance(identifier, person_id, data)
        return await self.occurrence(identifier, user_id)

    async def place(self, public_id, data, user_id):
        item, gift = await self.repo.place(public_id, data, user_id)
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
        item = await self.repo.set_phase(identifier, data.phase, user_id)
        return {"id": item.id, "phase": item.phase}

    async def capture(self, data, user_id):
        if not data.name.strip():
            raise ValidationError(message="Give the idea a name")
        if data.occurrence_id is not None and data.person_id is None:
            raise ValidationError(message="Choose a recipient for an event gift")
        row = await self.repo.capture(data, user_id)
        return GiftCard(id=row.id, name=row.name, url=row.url, price=row.price)

    @staticmethod
    def idea_card(gift, masked):
        if gift.id in masked:
            wish = gift.creator_wish
            return GiftCard(id=gift.id, name=wish["name"], url=wish["url"], price=wish["price"])
        return GiftCard(id=gift.id, name=gift.name, url=gift.url, price=gift.price)

    async def ideas(self, user_id):
        gifts = await self.repo.idea_cards(user_id)
        masked = await masked_wish_ids(self.session, [gift.id for gift in gifts])
        return [self.idea_card(gift, masked) for gift in gifts]

    async def person(self, identifier, user_id):
        person = await self.repo.require(Person, identifier)
        if settings.FAMILY_RECORD_INTERESTS_ENABLED:
            interests = (await self.family.visible_interests([person.id], user_id)).get(person.id)
        else:
            interests = person.interests
        groups = {"ideas": {}, "wishlist": {}}
        listed = await self.repo.person_lists(identifier, user_id)
        floating = await self.repo.floating_ideas(identifier)
        masked = await masked_wish_ids(
            self.session, [gift.id for gift, _ in listed] + [gift.id for gift in floating]
        )
        for gift, kind in listed:
            groups[kind.value][gift.id] = self.idea_card(gift, masked)
        for gift in floating:
            groups["ideas"][gift.id] = self.idea_card(gift, masked)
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
            interests=interests or [],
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

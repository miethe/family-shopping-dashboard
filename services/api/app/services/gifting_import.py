"""Preview and commit a reviewed batch of recipients, groups and gifts in one transaction.

The page parses and the reviewer corrects; nothing here interprets free text. The same
planner runs for the preview and the commit, so the preview is exactly what commit does
against the state it finds, and commit refuses whatever the planner flags.
"""

import hmac
from dataclasses import dataclass, field
from uuid import UUID

from app.core.exceptions import AppException, NotFoundError
from app.models.person import Person
from app.repositories.gifting_import import IMPORT_ACTION, GiftingImportRepository
from app.schemas.gifting_import import (
    ImportGift,
    ImportPreview,
    ImportProblem,
    ImportReceipt,
    ImportRequest,
    ImportRow,
    ImportRowResult,
    ImportSkippedGift,
    ImportSummary,
    NewPerson,
)
from app.services.gifting import GiftingService
from app.services.gifting_action import conflict, digest, require_open


@dataclass
class RowPlan:
    row: ImportRow
    person: Person | None
    envelope: object | None
    planned_now: bool
    gifts: list[ImportGift] = field(default_factory=list)
    skipped: list[ImportSkippedGift] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.person.display_name if self.person else self.row.person.name


@dataclass
class GroupPlan:
    name: str
    existing_id: int | None
    seed: set[int]
    rows: list[RowPlan] = field(default_factory=list)


@dataclass
class Plan:
    occurrence: object
    occurrence_name: str
    rows: list[RowPlan]
    groups: dict[str, GroupPlan]
    problems: list[ImportProblem]


def blocked(problems: list[ImportProblem]) -> AppException:
    head = "; ".join(
        f"{problem.key}: {problem.message}" if problem.key else problem.message
        for problem in problems[:3]
    )
    more = f" (and {len(problems) - 3} more)" if len(problems) > 3 else ""
    return AppException("IMPORT_BLOCKED", f"The import needs changes. {head}{more}", 422)


class GiftingImportService:
    def __init__(self, session):
        self.session = session
        self.repo = GiftingImportRepository(session)

    async def plan(self, request: ImportRequest, actor_id: int, *, lock: bool) -> Plan:
        if lock:
            occurrence = await self.repo.lock_occurrence(request.occurrence_id)
            name = (await self.repo.closet_event(request.occurrence_id))[1]
        else:
            occurrence, name = await self.repo.closet_event(request.occurrence_id)
        require_open(occurrence)

        problems: list[ImportProblem] = []

        def problem(row: ImportRow | None, message: str) -> None:
            problems.append(ImportProblem(key=row.key if row else None, message=message))

        keys = [row.key for row in request.rows]
        for key in sorted({key for key in keys if keys.count(key) > 1}):
            problem(None, f"Row key {key} is used more than once")

        own = await self.repo.own_person_ids(actor_id)
        existing_ids = {
            row.person.person_id for row in request.rows if row.person.mode == "existing"
        }
        known = await self.repo.people_by_id(existing_ids)
        everyone = await self.repo.all_people()
        taken = {}
        for person_id, display_name in everyone:
            taken.setdefault(display_name.strip().casefold(), []).append(person_id)
        if lock and any(row.person.mode == "new" for row in request.rows):
            await self.repo.lock_recipient_names()
            taken = {}
            for person_id, display_name in await self.repo.all_people():
                taken.setdefault(display_name.strip().casefold(), []).append(person_id)

        envelopes = await self.repo.event_envelopes(request.occurrence_id, lock=lock)
        placed = await self.repo.placed_names(actor_id, request.occurrence_id)

        used_people: dict[int, str] = {}
        new_names: dict[str, list[ImportRow]] = {}
        plans: list[RowPlan] = []
        for row in request.rows:
            person = None
            if row.person.mode == "existing":
                person = known.get(row.person.person_id)
                if person is None:
                    problem(row, "That person no longer exists. Choose someone else.")
                elif person.id in own:
                    problem(row, "This is your own profile. Gifts for you stay off your list.")
                elif person.id in used_people:
                    problem(
                        row,
                        f"{person.display_name} is already in row {used_people[person.id]}. "
                        "Merge the rows.",
                    )
                else:
                    used_people[person.id] = row.key
            else:
                key = row.person.name.strip().casefold()
                new_names.setdefault(key, []).append(row)
                if key in taken and not row.person.allow_duplicate:
                    problem(
                        row,
                        f"A person named {row.person.name} already exists. "
                        "Use them, or choose to create a second one.",
                    )
            envelope = envelopes.get(person.id) if person else None
            planned_now = envelope is None or not (
                envelope.planned
                or envelope.money_allowance is not None
                or envelope.count_allowance is not None
            )
            plans.append(RowPlan(row, person, envelope, planned_now))
        for rows in new_names.values():
            if len(rows) > 1 and not all(
                isinstance(row.person, NewPerson) and row.person.allow_duplicate for row in rows
            ):
                for row in rows:
                    problem(
                        row,
                        f"{row.person.name} appears more than once as a new person. "
                        "Merge the rows.",
                    )

        for item in plans:
            seen = set(placed[item.envelope.id]) if item.envelope is not None else set()
            for gift in item.row.gifts:
                key = gift.name.strip().casefold()
                if key in seen:
                    item.skipped.append(
                        ImportSkippedGift(
                            key=item.row.key,
                            person_name=item.name,
                            gift_name=gift.name,
                            reason="Already recorded for this person",
                        )
                    )
                else:
                    seen.add(key)
                    item.gifts.append(gift)

        groups = await self.plan_groups(request, plans, actor_id)
        return Plan(occurrence, name, plans, groups, problems)

    async def plan_groups(self, request, plans, actor_id) -> dict[str, GroupPlan]:
        wanted = {item.row.group.casefold() for item in plans if item.row.group}
        if not wanted:
            return {}
        view = await GiftingService(self.session).recipient_groups(request.occurrence_id, actor_id)
        cards = {card.name.casefold(): card for card in view.groups}
        groups: dict[str, GroupPlan] = {}
        for item in plans:
            label = item.row.group
            if not label:
                continue
            key = label.casefold()
            if key not in groups:
                card = cards.get(key)
                if card is not None and card.id.startswith("event-"):
                    groups[key] = GroupPlan(card.name, int(card.id.removeprefix("event-")), set())
                elif card is not None:
                    # A household-wide group shows its current members. An event group of the
                    # same name replaces that list, so carry the members over.
                    groups[key] = GroupPlan(
                        card.name, None, {person.person_id for person in card.people}
                    )
                else:
                    groups[key] = GroupPlan(label, None, set())
            groups[key].rows.append(item)
        return groups

    def summarize(self, plan: Plan, created: dict[str, Person] | None = None) -> ImportSummary:
        results = []
        for item in plan.rows:
            person = item.person or (created or {}).get(item.row.key)
            results.append(
                ImportRowResult(
                    key=item.row.key,
                    person_id=person.id if person is not None else None,
                    person_name=item.name,
                    person="matched" if item.person is not None else "created",
                    group=item.row.group,
                    planned=item.planned_now,
                    gifts_created=len(item.gifts),
                    gifts_skipped=len(item.skipped),
                )
            )
        extended = []
        made = []
        for group in plan.groups.values():
            if group.existing_id is not None or group.seed:
                extended.append(group.name)
            else:
                made.append(group.name)
        return ImportSummary(
            occurrence_id=plan.occurrence.id,
            occurrence_name=plan.occurrence_name,
            people_created=sum(item.person is None for item in plan.rows),
            people_matched=sum(item.person is not None for item in plan.rows),
            recipients_planned=sum(item.planned_now for item in plan.rows),
            gifts_created=sum(len(item.gifts) for item in plan.rows),
            gifts_skipped=sum(len(item.skipped) for item in plan.rows),
            groups_created=made,
            groups_extended=extended,
            rows=results,
            skipped=[skip for item in plan.rows for skip in item.skipped],
        )

    async def preview(self, request: ImportRequest, actor_id: int) -> ImportPreview:
        self.repo.require_viewer(actor_id)
        await self.repo.require_verified_binding(actor_id, lock=False)
        plan = await self.plan(request, actor_id, lock=False)
        if plan.problems:
            return ImportPreview(ok=False, problems=plan.problems, summary=None)
        return ImportPreview(ok=True, problems=[], summary=self.summarize(plan))

    async def confirm(self, request: ImportRequest, actor_id: int) -> ImportReceipt:
        request_digest = digest(request.model_dump(mode="json"))
        async with self.repo.transaction(actor_id):
            # Two submits of one batch queue on this lock; the second finds the receipt.
            await self.repo.lock_occurrence(request.occurrence_id)
            if receipt := await self.repo.receipt(actor_id, request_id=request.request_id):
                if receipt.action_type != IMPORT_ACTION or not hmac.compare_digest(
                    request_digest, receipt.confirmation_digest
                ):
                    raise conflict("This request ID has already been used")
                return self.replay(receipt)

            plan = await self.plan(request, actor_id, lock=True)
            if plan.problems:
                raise blocked(plan.problems)

            created: dict[str, Person] = {}
            for item in plan.rows:
                person = item.person
                if person is None:
                    person = await self.repo.add_plan_person(item.row.person.name)
                    created[item.row.key] = person
                envelope = await self.repo.start_planning(plan.occurrence.id, person.id)
                for gift in item.gifts:
                    await self.repo.create_import_gift(actor_id, envelope, gift)
            await self.apply_groups(plan, created)
            await self.repo.flush_plan()
            summary = self.summarize(plan, created)
            receipt = self.repo.add_import_receipt(
                actor_id, request, request_digest, summary.model_dump(mode="json")
            )
            return ImportReceipt(
                receipt_id=receipt.id,
                request_id=request.request_id,
                replayed=False,
                summary=summary,
            )

    async def apply_groups(self, plan: Plan, created: dict[str, Person]) -> None:
        for group in plan.groups.values():
            members = {(item.person or created[item.row.key]).id for item in group.rows}
            if group.existing_id is not None:
                have = await self.repo.event_group_members(group.existing_id)
                await self.repo.add_group_members(group.existing_id, members - have)
            else:
                row = await self.repo.add_event_group(plan.occurrence.id, group.name)
                await self.repo.add_group_members(row.id, members | group.seed)

    @staticmethod
    def replay(receipt) -> ImportReceipt:
        return ImportReceipt(
            receipt_id=receipt.id,
            request_id=receipt.request_id,
            replayed=True,
            summary=ImportSummary.model_validate(receipt.previous),
        )

    async def inspect(self, receipt_id: UUID, actor_id: int) -> ImportReceipt:
        self.repo.require_viewer(actor_id)
        await self.repo.require_verified_binding(actor_id, lock=False)
        receipt = await self.repo.receipt(actor_id, receipt_id=receipt_id)
        if receipt is None or receipt.action_type != IMPORT_ACTION:
            raise NotFoundError(message="Import receipt not found")
        return self.replay(receipt)

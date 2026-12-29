"""Preview, confirm and compensate a structured gifting action."""

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import inspect

from app.core.config import settings
from app.core.exceptions import AppException, NotFoundError
from app.repositories.gifting_action import GiftingActionRepository
from app.schemas.gifting_action import (
    ActionConfirmation,
    ActionCoverage,
    ActionPreview,
    ActionReceipt,
    ActionRequest,
    AddInterests,
    AddToGroup,
    CreateEvent,
    CreateRecipient,
    GiftAction,
    MarkBought,
    PlanRecipient,
)
from app.services.gifting import GiftingService, roll_call_counts

INTAKE_ACTIONS = (CreateEvent, AddToGroup, AddInterests)

PREVIEW_LIFETIME = timedelta(minutes=10)


def canonical_bytes(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


def digest(value) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def signed_preview(actor_id, request, state, expiry: int) -> str:
    payload = canonical_bytes(
        [
            "gifting-action-v1",
            actor_id,
            request.model_dump(mode="json", exclude={"preview_token"}),
            state,
            expiry,
        ]
    )
    signature = hmac.digest(settings.JWT_SECRET_KEY.encode(), payload, "sha256").hex()
    return f"{expiry}.{signature}"


def conflict(message: str) -> AppException:
    return AppException("CONFLICT", message, 409)


def require_open(occurrence) -> None:
    if occurrence.closed:
        raise conflict("Reopen the event to change its gifts")


def reject_duplicate(action, placements) -> None:
    name = action.name.casefold()
    if any(gift.name.strip().casefold() == name for _, gift, _, _ in placements):
        raise conflict("That gift is already recorded for this recipient")


def placement_snapshot(row) -> list:
    item, gift, item_revision, gift_revision = row
    return [
        item_revision,
        gift_revision,
        {prop.key: getattr(item, prop.key) for prop in inspect(item).mapper.column_attrs},
        {prop.key: getattr(gift, prop.key) for prop in inspect(gift).mapper.column_attrs},
    ]


def receipt_view(row) -> ActionReceipt:
    return ActionReceipt(
        receipt_id=row.id,
        request_id=row.request_id,
        type=row.action_type,
        occurrence_id=row.occurrence_id,
        person_id=row.person_id,
        gift_id=row.gift_id,
        placement_id=row.placement_id,
        status="undone" if row.undone_at is not None else "applied",
    )


class GiftingActionService:
    def __init__(self, session):
        self.repo = GiftingActionRepository(session)

    async def preview_state(self, actor_id, action, binding, *, lock: bool):
        if lock:
            await self.repo.lock_occurrence(action.occurrence_id)
        target = await self.repo.target(action.occurrence_id, action.person_id, actor_id, lock=lock)
        occurrence, occurrence_name, envelope, recipient_name, event_rev, envelope_rev = target
        require_open(occurrence)
        placements = await self.repo.action_placements(actor_id, envelope_id=envelope.id, lock=lock)
        state = [
            binding,
            event_rev,
            envelope_rev,
            occurrence.date,
            occurrence_name,
            recipient_name,
            envelope.id,
            envelope.planned,
            envelope.count_allowance,
            envelope.money_allowance,
            [
                (item.id, item_revision, item.phase, item.quantity, item.unit_price, gift.name)
                for item, gift, item_revision, _ in placements
            ],
        ]
        return state, target, placements

    async def plan_state(self, action, actor_id, binding, *, lock: bool):
        if lock:
            await self.repo.lock_occurrence(action.occurrence_id)
        occurrence, name, event_revision = await self.repo.plan_event(action.occurrence_id)
        require_open(occurrence)
        person_row = envelope_row = None
        if isinstance(action, CreateRecipient):
            if lock:
                await self.repo.lock_recipient_names()
            if await self.repo.matching_people(action.name):
                raise conflict("A recipient has that name. Choose the existing person.")
        else:
            person_row, envelope_row = await self.repo.plan_person(
                occurrence.id, action.person_id, actor_id, lock=lock
            )
        envelope = envelope_row[0] if envelope_row else None
        envelope_state = self.envelope_state(envelope) if envelope else None
        placements = (
            await self.repo.plan_placements(actor_id, envelope.id if envelope else None)
            if person_row
            else []
        )
        state = [
            binding,
            event_revision,
            occurrence.date,
            name,
            [person_row[0].display_name, person_row[1]] if person_row else None,
            [envelope_row[1], envelope_state] if envelope_row else None,
            [(item.id, item.phase, item.quantity) for item, *_ in placements],
        ]
        return state, (occurrence, name, person_row, envelope_row, placements)

    @staticmethod
    def envelope_state(envelope):
        return {
            "planned": envelope.planned,
            "count": envelope.count_allowance,
            "money": str(envelope.money_allowance)
            if envelope.money_allowance is not None
            else None,
        }

    @staticmethod
    def is_planned(envelope):
        return (
            envelope.planned
            or envelope.money_allowance is not None
            or envelope.count_allowance is not None
        )

    @staticmethod
    def plan_revision(person_row, envelope_row):
        person, person_revision = person_row
        envelope, envelope_revision = envelope_row
        return digest(
            [
                person_revision,
                person.display_name,
                envelope.id,
                envelope_revision,
                GiftingActionService.envelope_state(envelope),
            ]
        )

    def validate_preview(self, actor_id, request, state):
        expiry = int(request.preview_token.partition(".")[0])
        if expiry <= datetime.now(UTC).timestamp() or not hmac.compare_digest(
            request.preview_token, signed_preview(actor_id, request, state, expiry)
        ):
            raise conflict("The preview expired or changed. Preview again.")

    async def mark_state(self, actor_id, action, binding, *, lock):
        rows = await self.repo.action_placements(actor_id, placement_id=action.placement_id)
        if not rows:
            raise NotFoundError(message="Idea not found")
        if lock:
            # Catalog editors and undo take this lock before the occurrence lock.
            await self.repo.lock_gift(rows[0][1].id)
        state, target, placements = await self.preview_state(actor_id, action, binding, lock=lock)
        row = next((row for row in placements if row[0].id == action.placement_id), None)
        if row is None:
            raise NotFoundError(message="Idea not found")
        if row[0].phase != "considering":
            raise conflict("That gift is already bought or has changed")
        return [state, placement_snapshot(row)], target, placements, row

    async def preview_plan(self, request, actor_id, binding):
        action = request.action
        state, (event, event_name, person_row, envelope_row, rows) = await self.plan_state(
            action, actor_id, binding, lock=False
        )
        envelope = envelope_row[0] if envelope_row else None
        before = envelope.count_allowance if envelope else None
        if isinstance(action, (CreateRecipient, PlanRecipient)):
            after = action.target
        else:
            if envelope is None or not self.is_planned(envelope):
                raise conflict("Plan this recipient before setting their budget")
            after = before
        bought, ideas, _ = roll_call_counts([row[0] for row in rows], before)
        expiry = int((datetime.now(UTC) + PREVIEW_LIFETIME).timestamp())
        return ActionPreview(
            request_id=request.request_id,
            action=action,
            preview_token=signed_preview(actor_id, request, state, expiry),
            expires_at=datetime.fromtimestamp(expiry, UTC),
            occurrence_name=event_name,
            occurrence_date=event.date,
            recipient_name=person_row[0].display_name if person_row else action.name,
            phase=None,
            budget_before=envelope.money_allowance if envelope else None,
            coverage=ActionCoverage(
                target=after,
                target_before=before,
                bought_before=bought,
                bought_after=bought,
                ideas_before=ideas,
                ideas_after=ideas,
                remaining_before=max(0, (before or 0) - bought),
                remaining_after=max(0, (after or 0) - bought),
            ),
        )

    async def confirm_plan(self, request, actor_id, binding, request_digest):
        action = request.action
        state, (event, _, person_row, envelope_row, _) = await self.plan_state(
            action, actor_id, binding, lock=True
        )
        self.validate_preview(actor_id, request, state)
        person = person_row[0] if person_row else await self.repo.add_plan_person(action.name)
        envelope = envelope_row[0] if envelope_row else None
        previous = self.envelope_state(envelope) if envelope else {}
        if isinstance(action, (CreateRecipient, PlanRecipient)):
            await self.repo.write_plan_envelope(event.id, person.id, action.target)
        else:
            if envelope is None or not self.is_planned(envelope):
                raise conflict("Plan this recipient before setting their budget")
            envelope.money_allowance = action.amount
        await self.repo.flush_plan()
        current = await self.repo.plan_person(event.id, person.id, actor_id, lock=True)
        receipt = self.repo.add_receipt(
            actor_id,
            request,
            None,
            request_digest,
            self.plan_revision(*current),
            person_id=person.id,
            previous=previous,
        )
        return receipt_view(receipt)

    async def undo_plan(self, receipt, actor_id):
        await self.repo.lock_occurrence(receipt.occurrence_id)
        event, _, _ = await self.repo.plan_event(receipt.occurrence_id)
        require_open(event)
        person_row, envelope_row = await self.repo.plan_person(
            event.id, receipt.person_id, actor_id, lock=True
        )
        if (
            envelope_row is None
            or self.plan_revision(person_row, envelope_row) != receipt.applied_revision
        ):
            raise conflict("This plan changed after the action and could not be undone")
        envelope = envelope_row[0]
        if receipt.action_type == "create_recipient":
            await self.repo.remove_plan_person(person_row[0], envelope)
        elif not receipt.previous:
            await self.repo.remove_plan_envelope(envelope, actor_id)
        else:
            envelope.planned = receipt.previous["planned"]
            envelope.count_allowance = receipt.previous["count"]
            money = receipt.previous["money"]
            envelope.money_allowance = Decimal(money) if money is not None else None
        receipt.undone_at = datetime.now(UTC)
        return receipt_view(receipt)

    async def preview(self, request: ActionRequest, actor_id: int) -> ActionPreview:
        self.repo.require_viewer(actor_id)
        binding = await self.repo.require_verified_binding(actor_id, lock=False)
        if receipt := await self.repo.receipt(actor_id, request_id=request.request_id):
            await self.check_receipt_scope(receipt, actor_id, lock=False)
            raise conflict("This request ID has already been used")
        action = request.action
        if isinstance(action, INTAKE_ACTIONS):
            return await self.preview_intake(request, actor_id, binding)
        if not isinstance(action, (GiftAction, MarkBought)):
            return await self.preview_plan(request, actor_id, binding)
        row = None
        if isinstance(action, MarkBought):
            state, target, placements, row = await self.mark_state(
                actor_id, action, binding, lock=False
            )
        else:
            state, target, placements = await self.preview_state(
                actor_id, action, binding, lock=False
            )
            reject_duplicate(action, placements)
        occurrence, occurrence_name, envelope, recipient_name, _, _ = target
        bought, ideas, count = roll_call_counts(
            [item for item, _, _, _ in placements], envelope.count_allowance
        )
        phase = "bought" if row else action.phase
        quantity = row[0].quantity if row else action.quantity
        bought_after = bought + (quantity if phase == "bought" else 0)
        ideas_after = (
            ideas - quantity if row else ideas + (quantity if phase == "considering" else 0)
        )
        expiry = int((datetime.now(UTC) + PREVIEW_LIFETIME).timestamp())
        return ActionPreview(
            request_id=request.request_id,
            action=action,
            preview_token=signed_preview(actor_id, request, state, expiry),
            expires_at=datetime.fromtimestamp(expiry, UTC),
            occurrence_name=occurrence_name,
            occurrence_date=occurrence.date,
            recipient_name=recipient_name,
            phase=phase,
            gift_name=row[1].name if row else None,
            gift_quantity=quantity if row else None,
            unit_price_before=row[0].unit_price if row else None,
            coverage=ActionCoverage(
                target=count,
                target_before=envelope.count_allowance,
                bought_before=bought,
                bought_after=bought_after,
                ideas_before=ideas,
                ideas_after=ideas_after,
                remaining_before=max(0, count - bought),
                remaining_after=max(0, count - bought_after),
            ),
        )

    async def confirm(self, request: ActionConfirmation, actor_id: int) -> ActionReceipt:
        request_digest = digest(request.model_dump(mode="json"))
        async with self.repo.transaction(actor_id) as binding:
            if receipt := await self.repo.receipt(actor_id, request_id=request.request_id):
                target, rows = await self.check_receipt_scope(receipt, actor_id, lock=True)
                if rows and rows[0][0].envelope_id != target[2].id:
                    raise NotFoundError(message="Action receipt not found")
                if not hmac.compare_digest(request_digest, receipt.confirmation_digest):
                    raise conflict("This request ID has already been used")
                return receipt_view(receipt)

            action = request.action
            if isinstance(action, INTAKE_ACTIONS):
                return await self.confirm_intake(request, actor_id, binding, request_digest)
            if not isinstance(action, (GiftAction, MarkBought)):
                return await self.confirm_plan(request, actor_id, binding, request_digest)
            previous = None
            if isinstance(action, MarkBought):
                state, target, _, row = await self.mark_state(actor_id, action, binding, lock=True)
                self.validate_preview(actor_id, request, state)
                item, gift, *_ = row
                _, accounts = await self.repo.owned_relationships(
                    gift.id, action.person_id, actor_id, lock=True
                )
                previous = {
                    "price": str(item.unit_price) if item.unit_price is not None else None,
                    "status": gift.status.value,
                    "metadata": gift.extra_data,
                    "was_purchaser": bool(accounts),
                }
                await self.repo.mark_action_bought(row, actor_id, action.unit_price)
            else:
                state, target, placements = await self.preview_state(
                    actor_id, action, binding, lock=True
                )
                self.validate_preview(actor_id, request, state)
                reject_duplicate(action, placements)
                item = await self.repo.create_action_gift(actor_id, target[2], action)
            rows = await self.repo.action_placements(actor_id, placement_id=item.id)
            if not rows:
                raise NotFoundError(message="Planned recipient not found")
            applied_revision = await self.applied_revision(rows[0], action.person_id, actor_id)
            receipt = self.repo.add_receipt(
                actor_id, request, item, request_digest, applied_revision, previous=previous
            )
            return receipt_view(receipt)

    async def inspect(self, receipt_id: UUID, actor_id: int) -> ActionReceipt:
        self.repo.require_viewer(actor_id)
        await self.repo.require_verified_binding(actor_id, lock=False)
        receipt = await self.repo.receipt(actor_id, receipt_id=receipt_id)
        if receipt is None:
            raise NotFoundError(message="Action receipt not found")
        await self.check_receipt_scope(receipt, actor_id, lock=False)
        return receipt_view(receipt)

    async def applied_revision(
        self, row, person_id: int, actor_id: int, *, lock: bool = False
    ) -> str:
        relationships = await self.repo.owned_relationships(
            row[1].id, person_id, actor_id, lock=lock
        )
        return digest([placement_snapshot(row), relationships])

    async def check_receipt_scope(self, receipt, actor_id, *, lock: bool):
        if receipt.action_type == "create_event":
            if receipt.undone_at is None:
                if lock:
                    await self.repo.lock_occurrence(receipt.occurrence_id)
                await self.repo.plan_event(receipt.occurrence_id)
            return None, []
        if receipt.gift_id is None:
            if lock:
                await self.repo.lock_occurrence(receipt.occurrence_id)
            await self.repo.plan_event(receipt.occurrence_id)
            if receipt.action_type != "create_recipient" or receipt.undone_at is None:
                await self.repo.plan_person(
                    receipt.occurrence_id, receipt.person_id, actor_id, lock=lock
                )
            return None, []
        # When compensating, lock the gift first to match the catalog edit order.
        # Check visibility before touching a row that may now be concealed.
        rows = []
        if receipt.undone_at is None:
            rows = await self.repo.action_placements(actor_id, placement_id=receipt.placement_id)
            if not rows or rows[0][1].id != receipt.gift_id:
                raise NotFoundError(message="Action receipt not found")
            if lock:
                await self.repo.lock_gift(receipt.gift_id)
        try:
            if lock:
                await self.repo.lock_occurrence(receipt.occurrence_id)
            target = await self.repo.target(
                receipt.occurrence_id, receipt.person_id, actor_id, lock=lock
            )
        except NotFoundError:
            raise NotFoundError(message="Action receipt not found") from None
        if rows and lock:
            rows = await self.repo.action_placements(
                actor_id, placement_id=receipt.placement_id, lock=True
            )
            if not rows or rows[0][1].id != receipt.gift_id:
                raise NotFoundError(message="Action receipt not found")
        return target, rows

    async def undo(self, receipt_id: UUID, actor_id: int) -> ActionReceipt:
        async with self.repo.transaction(actor_id):
            receipt = await self.repo.receipt(actor_id, receipt_id=receipt_id)
            if receipt is None:
                raise NotFoundError(message="Action receipt not found")
            target, rows = await self.check_receipt_scope(receipt, actor_id, lock=True)
            if receipt.undone_at is not None:
                return receipt_view(receipt)
            if receipt.action_type in {"create_event", "add_to_group", "add_interests"}:
                return await self.undo_intake(receipt, actor_id)
            if receipt.gift_id is None:
                return await self.undo_plan(receipt, actor_id)
            require_open(target[0])
            item, _, _, _ = rows[0]
            if (
                item.envelope_id != target[2].id
                or await self.applied_revision(rows[0], receipt.person_id, actor_id, lock=True)
                != receipt.applied_revision
            ):
                raise conflict("This gift changed after the action and could not be undone")
            if receipt.action_type == "mark_bought":
                await self.repo.restore_action_idea(rows[0], actor_id, receipt.previous)
                receipt.undone_at = datetime.now(UTC)
            else:
                if not await self.repo.undo_safe(receipt):
                    raise conflict("This gift changed after the action and could not be undone")
                await self.repo.compensate(receipt)
            return receipt_view(receipt)

    @staticmethod
    def row_snapshot(row):
        model, revision = row
        return [
            revision,
            {prop.key: getattr(model, prop.key) for prop in inspect(model).mapper.column_attrs},
        ]

    def event_revision(self, row):
        event, occasion, event_rev, occasion_rev = row
        return digest(
            [self.row_snapshot((event, event_rev)), self.row_snapshot((occasion, occasion_rev))]
        )

    async def intake_state(self, action, actor_id, binding, *, lock):
        if isinstance(action, CreateEvent):
            if lock:
                await self.repo.lock_event_names()
            if await self.repo.matching_events(action.name, action.date):
                raise conflict("An event with that name and date already exists.")
            return [binding], None, None, None, None
        if isinstance(action, AddInterests) and settings.FAMILY_RECORD_INTERESTS_ENABLED:
            raise conflict(
                "Add interests in the person's profile while family-record interests are enabled."
            )
        if lock:
            await self.repo.lock_occurrence(action.occurrence_id)
        event = await self.repo.plan_event(action.occurrence_id)
        require_open(event[0])
        person, _ = await self.repo.plan_person(
            action.occurrence_id, action.person_id, actor_id, lock=lock
        )
        state = [binding, event[2], event[1], event[0].date, person[0].display_name]
        group = None
        added = None
        if isinstance(action, AddToGroup):
            group = await self.repo.action_group(action.occurrence_id, action.group_name, lock=lock)
            seed, card = [], None
            if group is None:
                # An event group overrides the legacy/default card. Preserve its
                # current visible membership, exactly as the reviewed import does.
                view = await GiftingService(self.repo.session).recipient_groups(
                    action.occurrence_id, actor_id
                )
                card = next(
                    (
                        card
                        for card in view.groups
                        if card.name.casefold() == action.group_name.casefold()
                    ),
                    None,
                )
                seed = sorted(person.person_id for person in card.people) if card else []
            if action.person_id in seed or (
                group and await self.repo.group_member(group[0].id, action.person_id, lock=lock)
            ):
                raise conflict("This recipient is already in that group.")
            state.append(
                [self.row_snapshot(group) if group else None, seed, card.name if card else None]
            )
        else:
            previous = person[0].interests or []
            known = {value.strip().casefold() for value in previous}
            added = []
            for value in action.interests:
                if value.casefold() not in known:
                    added.append(value)
                    known.add(value.casefold())
            if not added:
                raise conflict("Those interests are already recorded.")
            state.append([person[1], person[0].interests, added])
        return state, event, person, group, added

    async def preview_intake(self, request, actor_id, binding):
        action = request.action
        state, event, person, group, added = await self.intake_state(
            action, actor_id, binding, lock=False
        )
        expiry = int((datetime.now(UTC) + PREVIEW_LIFETIME).timestamp())
        return ActionPreview(
            request_id=request.request_id,
            action=action,
            preview_token=signed_preview(actor_id, request, state, expiry),
            expires_at=datetime.fromtimestamp(expiry, UTC),
            occurrence_name=event[1] if event else action.name,
            occurrence_date=event[0].date if event else action.date,
            recipient_name=person[0].display_name if person else "",
            phase=None,
            coverage=ActionCoverage(
                target=None,
                bought_before=0,
                bought_after=0,
                ideas_before=0,
                ideas_after=0,
                remaining_before=0,
                remaining_after=0,
            ),
            group_is_new=(group is None and state[-1][2] is None)
            if isinstance(action, AddToGroup)
            else None,
            interests_added=added,
        )

    async def confirm_intake(self, request, actor_id, binding, request_digest):
        action = request.action
        state, event, person, group, added = await self.intake_state(
            action, actor_id, binding, lock=True
        )
        self.validate_preview(actor_id, request, state)
        if isinstance(action, CreateEvent):
            created = await self.repo.add_action_event(action)
            revision = self.event_revision(await self.repo.event_snapshot(created.id))
            previous = {}
            occurrence_id, person_id = created.id, 0
        elif isinstance(action, AddToGroup):
            previous = {"created_group": group is None}
            saved = (
                group[0]
                if group
                else await self.repo.add_event_group(
                    action.occurrence_id, state[-1][2] or action.group_name
                )
            )
            await self.repo.add_group_members(saved.id, {action.person_id, *state[-1][1]})
            current = await self.repo.action_group(action.occurrence_id, action.group_name)
            member = await self.repo.group_member(saved.id, action.person_id)
            previous.update(
                group_id=saved.id,
                group_name=saved.name,
                group_revision=digest(self.row_snapshot(current)),
            )
            revision = digest(self.row_snapshot(member))
            occurrence_id, person_id = action.occurrence_id, action.person_id
        else:
            _, envelope = await self.repo.plan_person(
                action.occurrence_id, action.person_id, actor_id, lock=True
            )
            previous = {
                "interests": person[0].interests,
                "envelope": digest(self.row_snapshot(envelope)) if envelope else None,
                "plan_revision": self.plan_revision(person, envelope) if envelope else None,
            }
            person[0].interests = [*(person[0].interests or []), *added]
            await self.repo.flush_plan()
            current, _ = await self.repo.plan_person(
                action.occurrence_id, action.person_id, actor_id, lock=True
            )
            revision = digest([current[1], current[0].interests])
            occurrence_id, person_id = action.occurrence_id, action.person_id
        receipt = self.repo.add_receipt(
            actor_id,
            request,
            None,
            request_digest,
            revision,
            occurrence_id=occurrence_id,
            person_id=person_id,
            previous=previous,
        )
        return receipt_view(receipt)

    async def undo_intake(self, receipt, actor_id):
        message = "This change was edited or is now in use and could not be undone."
        if receipt.action_type == "create_event":
            row = await self.repo.event_snapshot(receipt.occurrence_id, lock=True)
            if (
                row is None
                or self.event_revision(row) != receipt.applied_revision
                or not await self.repo.event_is_empty(row[0], row[1])
            ):
                raise conflict(message)
            await self.repo.remove_action_event(row[0], row[1])
        else:
            event, _, _ = await self.repo.plan_event(receipt.occurrence_id)
            require_open(event)
            person, _ = await self.repo.plan_person(
                event.id, receipt.person_id, actor_id, lock=True
            )
            if receipt.action_type == "add_interests":
                if settings.FAMILY_RECORD_INTERESTS_ENABLED:
                    raise conflict(
                        "Undo interests in the person's profile "
                        "while family-record interests are enabled."
                    )
                if digest([person[1], person[0].interests]) != receipt.applied_revision:
                    raise conflict(message)
                person[0].interests = receipt.previous["interests"]
                await self.repo.flush_plan()
                current, envelope = await self.repo.plan_person(
                    event.id, receipt.person_id, actor_id, lock=True
                )
                old = receipt.previous
                if (
                    envelope
                    and old.get("plan_revision")
                    and digest(self.row_snapshot(envelope)) == old["envelope"]
                ):
                    await self.repo.restore_prior_plan_revision(
                        receipt, old["plan_revision"], self.plan_revision(current, envelope)
                    )
            else:
                old = receipt.previous
                member = await self.repo.group_member(old["group_id"], receipt.person_id, lock=True)
                if member is None or digest(self.row_snapshot(member)) != receipt.applied_revision:
                    raise conflict(message)
                group = await self.repo.action_group(event.id, old["group_name"], lock=True)
                await self.repo.remove_action_member(old["group_id"], receipt.person_id)
                if (
                    old["created_group"]
                    and group
                    and digest(self.row_snapshot(group)) == old["group_revision"]
                ):
                    await self.repo.remove_empty_action_group(old["group_id"])
        receipt.undone_at = datetime.now(UTC)
        return receipt_view(receipt)

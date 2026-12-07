"""Preview, confirm and compensate a structured gifting action."""

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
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
)
from app.services.gifting import roll_call_counts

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

    async def preview(self, request: ActionRequest, actor_id: int) -> ActionPreview:
        self.repo.require_viewer(actor_id)
        binding = await self.repo.require_verified_binding(actor_id, lock=False)
        if receipt := await self.repo.receipt(actor_id, request_id=request.request_id):
            await self.check_receipt_scope(receipt, actor_id, lock=False)
            raise conflict("This request ID has already been used")
        action = request.action
        state, target, placements = await self.preview_state(actor_id, action, binding, lock=False)
        reject_duplicate(action, placements)
        occurrence, occurrence_name, envelope, recipient_name, _, _ = target
        bought, ideas, count = roll_call_counts(
            [item for item, _, _, _ in placements], envelope.count_allowance
        )
        bought_after = bought + (action.quantity if action.phase == "bought" else 0)
        ideas_after = ideas + (action.quantity if action.phase == "considering" else 0)
        expiry = int((datetime.now(UTC) + PREVIEW_LIFETIME).timestamp())
        return ActionPreview(
            request_id=request.request_id,
            action=action,
            preview_token=signed_preview(actor_id, request, state, expiry),
            expires_at=datetime.fromtimestamp(expiry, UTC),
            occurrence_name=occurrence_name,
            occurrence_date=occurrence.date,
            recipient_name=recipient_name,
            phase=action.phase,
            coverage=ActionCoverage(
                target=count,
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
            state, target, placements = await self.preview_state(
                actor_id, action, binding, lock=True
            )
            expiry = int(request.preview_token.partition(".")[0])
            if expiry <= datetime.now(UTC).timestamp() or not hmac.compare_digest(
                request.preview_token, signed_preview(actor_id, request, state, expiry)
            ):
                raise conflict("The preview expired or changed. Preview again.")
            reject_duplicate(action, placements)
            envelope = target[2]
            item = await self.repo.create_action_gift(actor_id, envelope, action)
            rows = await self.repo.action_placements(actor_id, placement_id=item.id)
            if not rows:
                raise NotFoundError(message="Planned recipient not found")
            applied_revision = await self.applied_revision(rows[0], action.person_id, actor_id)
            receipt = self.repo.add_receipt(
                actor_id, request, item, request_digest, applied_revision
            )
            return receipt_view(receipt)

    async def applied_revision(
        self, row, person_id: int, actor_id: int, *, lock: bool = False
    ) -> str:
        relationships = await self.repo.owned_relationships(
            row[1].id, person_id, actor_id, lock=lock
        )
        return digest([placement_snapshot(row), relationships])

    async def check_receipt_scope(self, receipt, actor_id, *, lock: bool):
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
            require_open(target[0])
            item, _, _, _ = rows[0]
            if (
                item.envelope_id != target[2].id
                or await self.applied_revision(rows[0], receipt.person_id, actor_id, lock=True)
                != receipt.applied_revision
                or not await self.repo.undo_safe(receipt)
            ):
                raise conflict("This gift changed after the action and could not be undone")
            await self.repo.compensate(receipt)
            return receipt_view(receipt)

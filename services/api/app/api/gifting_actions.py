"""Human-authenticated preview, confirmation, and undo for gifting actions."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_gift_db
from app.schemas.gifting_action import (
    ActionConfirmation,
    ActionPreview,
    ActionReceipt,
    ActionRequest,
    GiftAction,
    GiftActionPreview,
)
from app.services.gifting_action import GiftingActionService
from app.services.gifting_assistant import require_connector

router = APIRouter(
    prefix="/gifting/actions", tags=["gifting actions"], dependencies=[Depends(require_connector)]
)


def service(session: AsyncSession = Depends(get_gift_db)) -> GiftingActionService:
    return GiftingActionService(session)


@router.post("/preview", response_model=GiftActionPreview | ActionPreview)
async def preview(data: ActionRequest, svc=Depends(service), user=Depends(get_current_user)):
    action_preview = await svc.preview(data, user)
    if isinstance(data.action, GiftAction):
        return GiftActionPreview.model_validate(action_preview, from_attributes=True)
    return action_preview


@router.post("/confirm", response_model=ActionReceipt)
async def confirm(data: ActionConfirmation, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.confirm(data, user)


@router.post("/receipts/{receipt_id}/undo", response_model=ActionReceipt)
async def undo(receipt_id: UUID, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.undo(receipt_id, user)


@router.get("/receipts/{receipt_id}", response_model=ActionReceipt)
async def inspect_receipt(receipt_id: UUID, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.inspect(receipt_id, user)

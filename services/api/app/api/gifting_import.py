"""Human-authenticated preview and one-step commit of a reviewed bulk import."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_gift_db
from app.schemas.gifting_import import ImportPreview, ImportReceipt, ImportRequest
from app.services.gifting_import import GiftingImportService

router = APIRouter(prefix="/gifting/import", tags=["gifting import"])


def service(session: AsyncSession = Depends(get_gift_db)) -> GiftingImportService:
    return GiftingImportService(session)


@router.post("/preview", response_model=ImportPreview)
async def preview(data: ImportRequest, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.preview(data, user)


@router.post("/confirm", response_model=ImportReceipt)
async def confirm(data: ImportRequest, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.confirm(data, user)


@router.get("/receipts/{receipt_id}", response_model=ImportReceipt)
async def inspect_receipt(receipt_id: UUID, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.inspect(receipt_id, user)

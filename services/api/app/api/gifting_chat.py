"""Same-origin local chat and current-viewer agent context."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_gift_db
from app.schemas.gifting_chat import ChatReply, Message
from app.services.gifting_assistant import require_connector
from app.services.gifting_chat import GiftingChatService

router = APIRouter(
    prefix="/gifting/chat", tags=["gifting chat"], dependencies=[Depends(require_connector)]
)


def service(session: AsyncSession = Depends(get_gift_db)) -> GiftingChatService:
    return GiftingChatService(session)


@router.post("/message", response_model=ChatReply)
async def message(data: Message, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.message(data, user)


@router.get("/context")
async def context(
    occurrence_id: int | None = Query(default=None, gt=0, le=2_147_483_647),
    svc=Depends(service),
    user=Depends(get_current_user),
):
    return await svc.context(user, occurrence_id)

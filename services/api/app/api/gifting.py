"""Authenticated, surface-independent event gifting endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_gift_db
from app.schemas.gifting import (
    CaptureCreate,
    ClosetView,
    GiftCard,
    MatchReceipt,
    OccurrenceCreate,
    OccurrenceUpdate,
    OccurrenceView,
    PersonView,
    PlacementCreate,
    PlacementReceipt,
    PlacementUpdate,
    QuickMatch,
    RecipientPlanUpdate,
    RollCallView,
    UndoMatch,
    YearRollup,
)
from app.schemas.recipient_groups import RecipientGroupCreate, RecipientGroupsView
from app.services.gifting import GiftingService

router = APIRouter(prefix="/gifting", tags=["gifting"], dependencies=[Depends(get_current_user)])


def service(session: AsyncSession = Depends(get_gift_db)):
    return GiftingService(session)


@router.get("/occurrences", response_model=list[OccurrenceView])
async def occurrences(svc=Depends(service), user=Depends(get_current_user)):
    return await svc.occurrences(user)


@router.post("/occurrences", response_model=OccurrenceView, status_code=201)
async def create(data: OccurrenceCreate, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.create(data, user)


@router.get("/occurrences/{identifier}", response_model=OccurrenceView)
async def occurrence(identifier: int, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.occurrence(identifier, user)


@router.get("/occurrences/{identifier}/closet", response_model=ClosetView)
async def closet(identifier: int, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.closet(identifier, user)


@router.get("/occurrences/{identifier}/groups", response_model=RecipientGroupsView)
@router.get("/occurrences/{identifier}/budgets", response_model=RecipientGroupsView)
async def recipient_groups(identifier: int, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.recipient_groups(identifier, user)


@router.post(
    "/occurrences/{identifier}/groups", response_model=RecipientGroupsView, status_code=201
)
async def create_recipient_group(
    identifier: int,
    data: RecipientGroupCreate,
    svc=Depends(service),
    user=Depends(get_current_user),
):
    return await svc.create_recipient_group(identifier, data, user)


@router.get("/occurrences/{identifier}/roll-call", response_model=RollCallView)
async def roll_call(identifier: int, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.roll_call(identifier, user)


@router.post("/occurrences/{identifier}/roll-call/plan-everyone", response_model=RollCallView)
async def plan_everyone(identifier: int, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.plan_everyone(identifier, user)


@router.post(
    "/occurrences/{identifier}/roll-call/matches", response_model=MatchReceipt, status_code=201
)
async def quick_match(
    identifier: int, data: QuickMatch, svc=Depends(service), user=Depends(get_current_user)
):
    return await svc.match_idea(identifier, data, user)


@router.post(
    "/occurrences/{identifier}/roll-call/matches/{placement_id}/undo",
    response_model=PlacementReceipt,
)
async def undo_match(
    identifier: int,
    placement_id: int,
    data: UndoMatch,
    svc=Depends(service),
    user=Depends(get_current_user),
):
    await svc.undo_match(identifier, placement_id, data, user)
    return PlacementReceipt(placement_id=placement_id)


@router.patch("/occurrences/{identifier}", response_model=OccurrenceView)
async def close(
    identifier: int, data: OccurrenceUpdate, svc=Depends(service), user=Depends(get_current_user)
):
    return await svc.close(identifier, data, user)


@router.put("/occurrences/{identifier}/people/{person_id}", response_model=OccurrenceView)
async def allowance(
    identifier: int,
    person_id: int,
    data: RecipientPlanUpdate,
    svc=Depends(service),
    user=Depends(get_current_user),
):
    return await svc.allowance(identifier, person_id, data, user)


@router.post("/envelopes/{identifier}/gifts", response_model=GiftCard, status_code=201)
async def place(
    identifier: str, data: PlacementCreate, svc=Depends(service), user=Depends(get_current_user)
):
    return await svc.place(identifier, data, user)


@router.patch("/gifts/{identifier}")
async def phase(
    identifier: int, data: PlacementUpdate, svc=Depends(service), user=Depends(get_current_user)
):
    return await svc.phase(identifier, data, user)


@router.post("/ideas", response_model=GiftCard, status_code=201)
async def capture(data: CaptureCreate, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.capture(data, user)


@router.get("/ideas", response_model=list[GiftCard])
async def ideas(svc=Depends(service), user=Depends(get_current_user)):
    return await svc.ideas(user)


@router.get("/people/{identifier}", response_model=PersonView)
async def person(identifier: int, svc=Depends(service), user=Depends(get_current_user)):
    return await svc.person(identifier, user)


@router.get("/budgets", response_model=YearRollup)
async def budgets(
    year: int = Query(ge=1900, le=9999), svc=Depends(service), user=Depends(get_current_user)
):
    return await svc.rollup(year, user)

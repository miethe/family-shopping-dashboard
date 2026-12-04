"""Brand directory and installation-local catalog mark delivery."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user, get_gift_db
from app.core.marks import marks_root, valid_mark_ref
from app.schemas.base import PaginatedResponse
from app.schemas.catalog import CatalogCreate, CatalogEntry
from app.services.catalog import BrandService

router = APIRouter(tags=["catalog"])


@router.get("/brands", response_model=PaginatedResponse[CatalogEntry])
async def list_brands(
    cursor: int | None = None,
    limit: int = Query(50, ge=1, le=100),
    q: str = Query("", max_length=255),
    db: AsyncSession = Depends(get_gift_db),
) -> PaginatedResponse[CatalogEntry]:
    return await BrandService(db).list(cursor, limit, q)


@router.post("/brands", status_code=201, response_model=CatalogEntry)
async def create_brand(
    data: CatalogCreate, db: AsyncSession = Depends(get_gift_db)
) -> CatalogEntry:
    return await BrandService(db).create(data)


@router.get("/brands/recents", response_model=list[CatalogEntry])
async def recent_brands(
    response: Response,
    limit: int = Query(8, ge=1, le=50),
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_gift_db),
) -> list[CatalogEntry]:
    response.headers["Cache-Control"] = "private, no-store"
    return await BrandService(db).recents(user_id, limit)


@router.get("/brands/guess", response_model=list[CatalogEntry])
async def guess_brands(
    gift_name: str = Query(min_length=1, max_length=255),
    db: AsyncSession = Depends(get_gift_db),
) -> list[CatalogEntry]:
    return await BrandService(db).guess(gift_name)


@router.api_route("/catalog-marks/{ref}", methods=["GET", "HEAD"])
async def read_mark(ref: str, request: Request) -> Response:
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if not settings.CATALOG_MARKS_ENABLED or not valid_mark_ref(ref):
        raise HTTPException(404, "Mark not found", headers=headers)
    path = marks_root() / ref
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404, "Mark not found", headers=headers)
    # Revalidate before reuse so disabling the flag also disables cached marks.
    headers["Cache-Control"] = "public, no-cache"
    headers["ETag"] = f'"{ref[:-4]}"'
    if request.headers.get("If-None-Match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type="image/png", headers=headers)

"""Media upload endpoints for entity images."""

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user, get_db, get_gift_db
from app.core.storage import ALLOWED_CONTENT_TYPES, resolve_upload, save_image_file
from app.repositories.media import can_read_upload, record_upload
from app.schemas.upload import ImageUploadResponse

router = APIRouter(prefix="/upload", tags=["upload"])


@router.post(
    "/image",
    response_model=ImageUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Upload or ingest an image",
    description="Accepts a multipart file upload or an image URL.",
)
async def upload_image(
    file: UploadFile | None = File(default=None),
    url: str | None = Form(default=None),
    current_user_id: int = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> ImageUploadResponse:
    if file is None and (url is None or not url.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide either a file upload or an image URL.",
        )

    if file is not None:
        try:
            filename, image_path = await save_image_file(file)
            await record_upload(session, filename, current_user_id)
            return ImageUploadResponse(image_url=image_path, filename=filename)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    assert url is not None
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL must start with http:// or https://",
        )

    # No storage for URL ingestion; we rely on external hosting
    return ImageUploadResponse(image_url=url.strip(), filename=None)


@router.get(
    "/image/config",
    summary="Get upload configuration",
    description="Returns client configuration for uploads (max size and allowed content types).",
)
async def upload_config(
    current_user_id: int = Depends(get_current_user),
) -> dict:
    return {
        "max_mb": settings.MAX_UPLOAD_MB,
        "allowed_content_types": list(ALLOWED_CONTENT_TYPES.keys()),
    }


media_router = APIRouter(tags=["upload"])


@media_router.api_route("/uploads/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
async def read_upload(
    filename: str,
    user_id: int = Depends(get_current_user),
    session: AsyncSession = Depends(get_gift_db),
) -> FileResponse:
    path = resolve_upload(filename)
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if path is None or not await can_read_upload(session, filename, user_id):
        raise HTTPException(status_code=404, detail="Image not found", headers=headers)
    return FileResponse(path, headers=headers)

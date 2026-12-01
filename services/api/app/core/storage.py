"""Lightweight image storage helpers for upload endpoints."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Tuple
from uuid import uuid4

from fastapi import UploadFile

from app.core.config import settings

ALLOWED_CONTENT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/heic": "heic",
    "image/heif": "heif",
}


def _ensure_upload_dir() -> Path:
    upload_dir = Path(settings.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)
    return upload_dir


async def save_image_file(upload: UploadFile) -> Tuple[str, str]:
    """
    Persist an uploaded image to the configured upload directory.

    Returns:
        Tuple of (filename, authenticated_path)
    Raises:
        ValueError for invalid content type or size.
    """
    if upload.content_type not in ALLOWED_CONTENT_TYPES:
        raise ValueError(
            f"Unsupported file type '{upload.content_type}'. "
            f"Allowed: {', '.join(ALLOWED_CONTENT_TYPES)}"
        )

    content = await upload.read()
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if len(content) > max_bytes:
        raise ValueError(f"File exceeds {settings.MAX_UPLOAD_MB}MB limit.")

    ext = ALLOWED_CONTENT_TYPES[upload.content_type]
    filename = f"{uuid4().hex}.{ext}"
    upload_dir = _ensure_upload_dir()
    destination = upload_dir / filename
    destination.write_bytes(content)

    return filename, f"/uploads/{filename}"


def resolve_upload(filename: str) -> Path | None:
    """Resolve a single image file inside the configured upload directory."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|gif|webp|heic|heif)", filename):
        return None
    root = Path(settings.UPLOAD_DIR).resolve()
    path = (root / filename).resolve()
    return path if path.parent == root and path.is_file() else None

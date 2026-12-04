"""Instance storage for imported catalog marks."""

import re
from pathlib import Path

from app.core.config import settings


def valid_mark_ref(ref: str | None) -> bool:
    return bool(ref and re.fullmatch(r"[0-9a-f]{64}\.png", ref))


def marks_root() -> Path:
    configured = Path(settings.CATALOG_MARKS_DIR)
    if not configured.is_absolute():
        raise ValueError("CATALOG_MARKS_DIR must be an absolute directory outside the repository")
    root = configured.resolve()
    source = Path(__file__).resolve()
    for parent in source.parents:
        if (parent / ".git").exists() and source.is_relative_to(parent / "services/api"):
            if root.is_relative_to(parent):
                raise ValueError("CATALOG_MARKS_DIR must be outside the repository")
            break
    return root

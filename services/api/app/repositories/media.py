"""Check whether a stored file is associated with any hidden gift."""

from posixpath import normpath
from urllib.parse import unquote, urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.gift import Gift
from app.repositories import gift_visibility


def upload_key(image_url: str) -> str | None:
    """Recognize relative, absolute and percent-encoded legacy media paths."""
    try:
        path = normpath("/" + unquote(urlsplit(image_url.strip()).path).lstrip("/"))
    except ValueError:
        return None
    directory, _, filename = path.rpartition("/")
    return filename if directory == "/uploads" else None


async def is_hidden_gift_media(session: AsyncSession, filename: str, user_id: int) -> bool:
    stmt = select(Gift.image_url).where(
        Gift.image_url.is_not(None),
        ~gift_visibility.visible_gift_predicate(gift_visibility.recipient_ids_for(user_id)),
    )
    image_urls = await session.scalars(stmt)
    return any(upload_key(url) == filename for url in image_urls)

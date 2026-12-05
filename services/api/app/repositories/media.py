"""Authorize stored bytes through visible references or upload ownership."""

from posixpath import normpath
from urllib.parse import unquote, urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.gift import Gift
from app.models.media_upload import MediaUpload
from app.models.person import Person
from app.repositories.gift_visibility import visible_gift_predicate
from app.repositories.person_binding import recipient_ids_for


def upload_key(image_url: str) -> str | None:
    """Recognize relative, absolute and percent-encoded legacy media paths."""
    try:
        path = normpath("/" + unquote(urlsplit(image_url.strip()).path).lstrip("/"))
    except ValueError:
        return None
    directory, _, filename = path.rpartition("/")
    return filename if directory == "/uploads" else None


async def record_upload(session: AsyncSession, filename: str, user_id: int) -> None:
    session.add(MediaUpload(key=filename, user_id=user_id))
    await session.commit()


async def can_read_upload(session: AsyncSession, filename: str, user_id: int) -> bool:
    # Adding a second reference cannot make the bytes of a hidden gift readable.
    gift = aliased(Gift)
    recipients = recipient_ids_for(user_id, session.info.get("gift_viewer_person_id"))
    hidden_urls = await session.scalars(
        select(gift.image_url).where(
            gift.image_url.is_not(None), ~visible_gift_predicate(recipients, gift)
        )
    )
    if any(upload_key(url) == filename for url in hidden_urls):
        return False

    upload_owner = await session.scalar(select(MediaUpload.user_id).where(MediaUpload.key == filename))
    if upload_owner == user_id:
        return True

    # Gift references inherit the request's visibility criteria and are checked alongside
    # shared profile photos. Legacy URLs may be absolute or encoded.
    gift_urls = await session.scalars(select(Gift.image_url).where(Gift.image_url.is_not(None)))
    if any(upload_key(url) == filename for url in gift_urls):
        return True
    photos = await session.scalars(select(Person.photo_url).where(Person.photo_url.is_not(None)))
    return any(upload_key(url) == filename for url in photos)

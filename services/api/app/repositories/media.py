"""Authorize stored bytes through visible references or upload ownership."""

from posixpath import normpath
from urllib.parse import unquote, urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.gift import Gift
from app.models.media_upload import MediaUpload
from app.models.person import Person
from app.repositories.gift_visibility import creator_wish_visible, viewer_gift_predicate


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


async def owns_upload(session: AsyncSession, filename: str, user_id: int) -> bool:
    owner_id = await session.scalar(select(MediaUpload.user_id).where(MediaUpload.key == filename))
    return owner_id == user_id


async def can_read_upload(session: AsyncSession, filename: str, user_id: int) -> bool:
    # Adding a second reference cannot make the bytes of a hidden gift readable.
    gift = aliased(Gift)
    person_id = session.info.get("gift_viewer_person_id")
    wish_image = gift.creator_wish["image_url"].as_string()
    hidden = await session.execute(
        select(gift.image_url, wish_image, creator_wish_visible(user_id, person_id, gift))
        .where(~viewer_gift_predicate(user_id, person_id, gift))
    )
    known_wish_image = False
    for live_url, wish_url, own_wish in hidden:
        known_url = own_wish and wish_url and upload_key(wish_url) == filename
        if live_url and upload_key(live_url) == filename and not known_url:
            return False
        known_wish_image |= bool(known_url)
    if known_wish_image:
        return True

    if await owns_upload(session, filename, user_id):
        return True

    # Gift references inherit the request's visibility criteria and are checked alongside
    # shared profile photos. Legacy URLs may be absolute or encoded.
    gift_urls = await session.scalars(select(Gift.image_url).where(Gift.image_url.is_not(None)))
    if any(upload_key(url) == filename for url in gift_urls):
        return True
    photos = await session.scalars(select(Person.photo_url).where(Person.photo_url.is_not(None)))
    return any(upload_key(url) == filename for url in photos)

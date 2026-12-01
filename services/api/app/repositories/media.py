"""Check whether a stored file is associated with any hidden gift."""

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.gift import Gift
from app.repositories.gift_visibility import recipient_ids_for, visible_gift_predicate


async def is_hidden_gift_media(session: AsyncSession, filename: str, user_id: int) -> bool:
    # Match the saved relative form and older absolute API/CDN URLs.
    path = f"/uploads/{filename}"
    image_url = Gift.__table__.c.image_url
    matches = or_(
        image_url.endswith(path, autoescape=True),
        image_url.contains(f"{path}?", autoescape=True),
        image_url.contains(f"{path}#", autoescape=True),
    )
    hidden = select(1).where(matches, ~visible_gift_predicate(recipient_ids_for(user_id)))
    return bool(await session.scalar(select(exists(hidden))))

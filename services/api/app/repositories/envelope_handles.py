"""Insert recipient envelopes, retrying only a public-handle collision with a fresh handle."""

from sqlalchemy.exc import IntegrityError

from app.models.occurrence import RecipientEnvelope

# A collision needs two equal 128-bit random values, so a second attempt is already
# vanishingly unlikely to be needed; the bound only stops a broken generator looping.
PUBLIC_ID_ATTEMPTS = 3


def is_public_id_conflict(error: IntegrityError) -> bool:
    message = str(getattr(error, "orig", error))
    # PostgreSQL names the constraint; SQLite names the column.
    return "uq_envelope_public_id" in message or "recipient_envelopes.public_id" in message


async def insert_envelope(session, **values) -> RecipientEnvelope:
    """Flush a new envelope in a savepoint; any conflict other than its handle propagates."""
    for attempt in range(1, PUBLIC_ID_ATTEMPTS + 1):
        row = RecipientEnvelope(**values)
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush([row])
        except IntegrityError as error:
            if attempt < PUBLIC_ID_ATTEMPTS and is_public_id_conflict(error):
                continue
            raise
        return row
    raise AssertionError("unreachable")

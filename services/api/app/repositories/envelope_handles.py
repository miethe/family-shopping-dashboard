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

    async def insert():
        row = RecipientEnvelope(**values)
        session.add(row)
        await session.flush([row])
        return row

    return await write_envelope(session, insert)


async def write_envelope(session, write):
    """Retry only public handle collisions, keeping each attempt in the caller's transaction."""
    if session.get_bind().dialect.name == "sqlite":
        connection = await session.connection()
        driver = (await connection.get_raw_connection()).driver_connection
        # In SQLite's legacy mode a SELECT does not send BEGIN. Releasing a savepoint
        # without a real outer transaction would commit the write before the caller does.
        if not driver.in_transaction:
            await connection.exec_driver_sql("BEGIN")

    for attempt in range(1, PUBLIC_ID_ATTEMPTS + 1):
        try:
            async with session.begin_nested():
                return await write()
        except IntegrityError as error:
            if attempt == PUBLIC_ID_ATTEMPTS or not is_public_id_conflict(error):
                raise
    raise AssertionError("unreachable")

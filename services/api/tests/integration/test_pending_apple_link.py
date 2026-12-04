"""Exercise operator Apple grants with disposable databases."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from app.core.config import settings
from app.core.database import Base
from app.models.pending_apple_link import PendingAppleLink
from app.models.user import User
from app.repositories.pending_apple_link import PendingAppleLinkRepository


@pytest.mark.asyncio
async def test_expiry_cancel_and_ambiguity(async_session: AsyncSession, test_user: User) -> None:
    repo = PendingAppleLinkRepository(async_session)
    with pytest.raises(ValueError, match="1 to 15"):
        await repo.create(test_user.id, 16, token_urlsafe(32))
    code = token_urlsafe(32)
    first = await repo.create(test_user.id, 15, code)
    second = await repo.create(test_user.id, 1, token_urlsafe(32))
    with patch("app.repositories.pending_apple_link.logger.warning") as warning:
        assert await repo.consume("private-subject", code) is None
    warning.assert_called_once()
    message, user_ids, timestamp = warning.call_args.args
    audit = message % (user_ids, timestamp)
    assert "outcome=ambiguous" in audit
    assert "private-subject" not in audit
    assert user_ids == [test_user.id, test_user.id]
    assert [row.id for row in await repo.list_active()] == [first.id, second.id]

    assert await repo.cancel(second.id)
    assert not await repo.cancel(second.id)
    await async_session.refresh(second)
    assert second.outcome == "canceled"
    assert second.resolved_at is not None
    assert second.code_hash is None

    first.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await async_session.flush()
    assert await repo.consume("private-subject", code) is None
    await async_session.refresh(first)
    assert first.outcome == "expired"
    assert first.resolved_at is not None
    assert first.code_hash is None


@pytest.mark.asyncio
async def test_concurrent_claims_use_one_grant(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'pending.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    code = token_urlsafe(32)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions.begin() as session:
            session.add(User(id=1, email="claim@example.invalid", password_hash="!"))
            await session.flush()
            await PendingAppleLinkRepository(session).create(1, 15, code)

        async def claim(subject: str) -> bool:
            async with sessions.begin() as session:
                return await PendingAppleLinkRepository(session).consume(subject, code) is not None

        assert sorted(await asyncio.gather(claim("one"), claim("two"))) == [False, True]
        async with sessions() as session:
            grant = await session.scalar(sa.select(PendingAppleLink))
            assert grant is not None and grant.outcome == "consumed"
            assert await session.scalar(sa.select(User.apple_subject)) in {"one", "two"}
    finally:
        await engine.dispose()


def test_pending_apple_link_migration_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "migration.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    engine = sa.create_engine(f"sqlite:///{path}")
    api_dir = Path(__file__).parents[2]
    config = Config(str(api_dir / "alembic.ini"))
    config.set_main_option("script_location", str(api_dir / "alembic"))
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, apple_subject VARCHAR(255))"
            )
            conn.exec_driver_sql("INSERT INTO users VALUES (1, 'existing-subject')")
        command.stamp(config, "cf04_family_record")
        command.upgrade(config, "cf05_apple_linking")
        with engine.begin() as conn:
            assert "pending_apple_links" in sa.inspect(conn).get_table_names()
            assert conn.exec_driver_sql(
                "SELECT apple_subject, apple_email_link_disabled FROM users"
            ).one() == ("existing-subject", 0)
        command.downgrade(config, "cf04_family_record")
        with engine.begin() as conn:
            assert "pending_apple_links" not in sa.inspect(conn).get_table_names()
            assert conn.exec_driver_sql("SELECT * FROM users").one() == (1, "existing-subject")
    finally:
        engine.dispose()

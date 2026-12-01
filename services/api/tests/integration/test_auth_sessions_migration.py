"""Real Alembic upgrade/downgrade/upgrade on a disposable, populated SQLite DB."""

import importlib.util
import io
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, inspect, text

from alembic import command
from app.core.config import settings
from app.core.database import Base
from app.models.auth_session import AuthSession

API_DIR = Path(__file__).parents[2]


def columns(connection, name):
    return [
        dict(column, type=str(column["type"])) for column in inspect(connection).get_columns(name)
    ]


def test_auth_sessions_migration_round_trip(tmp_path, monkeypatch):
    database = tmp_path / "migration.db"
    engine = create_engine(f"sqlite:///{database}")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        # Copy schema shape only, never live data. Simulate the parent revision.
        Base.metadata.create_all(
            engine,
            tables=[
                table for table in Base.metadata.sorted_tables if table.name not in {"auth_sessions", "person_bindings"}
            ],
        )
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (email, password_hash) "
                    "VALUES ('avery@example.invalid', 'invented-placeholder')"
                )
            )
            before_columns = {
                name: columns(connection, name) for name in inspect(connection).get_table_names()
            }
            before_user = connection.execute(text("SELECT * FROM users")).all()
        monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{database}")
        config = Config(str(API_DIR / "alembic.ini"))
        config.set_main_option("script_location", str(API_DIR / "alembic"))
        command.stamp(config, "b49_apple_subject")
        command.upgrade(config, "b91_auth_sessions")
        with engine.begin() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == "b91_auth_sessions"
            )
            after_tables = set(inspect(connection).get_table_names())
            assert after_tables == set(before_columns) | {"auth_sessions", "alembic_version"}
            assert connection.execute(text("SELECT * FROM users")).all() == before_user
            for table, original_columns in before_columns.items():
                assert columns(connection, table) == original_columns
            actual = inspect(connection).get_columns("auth_sessions")
            assert {column["name"] for column in actual} == set(
                AuthSession.__table__.columns.keys()
            )
            indexes = {
                index["name"]: index for index in inspect(connection).get_indexes("auth_sessions")
            }
            assert indexes["ix_auth_sessions_token_hash"]["unique"]
            assert indexes["ix_auth_sessions_token_hash"]["column_names"] == ["token_hash"]
            now = "2026-01-01 00:00:00"
            values = {"family": uuid4().hex, "now": now}
            connection.execute(
                text(
                    "INSERT INTO auth_sessions "
                    "(id, user_id, token_hash, family_id, created_at, last_used_at, expires_at) "
                    "VALUES (1, 1, 'hash-one', :family, :now, :now, :now), "
                    "(2, 1, 'hash-two', :family, :now, :now, :now)"
                ),
                values,
            )
            connection.execute(text("UPDATE auth_sessions SET replaced_by_id=2 WHERE id=1"))
        # Downgrade with real rows and a self-reference, not just an empty table.
        command.downgrade(config, "b49_apple_subject")
        with engine.connect() as connection:
            assert "auth_sessions" not in inspect(connection).get_table_names()
            assert connection.execute(text("SELECT * FROM users")).all() == before_user
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version")) == "b49_apple_subject"
            )
        command.upgrade(config, "b91_auth_sessions")
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT COUNT(*) FROM auth_sessions")) == 0
            connection.execute(
                text(
                    "INSERT INTO auth_sessions "
                    "(user_id, token_hash, family_id, created_at, last_used_at, expires_at) "
                    "VALUES (1, 'hash-three', :family, :now, :now, :now)"
                ),
                values,
            )
            # Database-level cascade, with FK enforcement actually on.
            connection.execute(text("DELETE FROM users WHERE id=1"))
            assert connection.scalar(text("SELECT COUNT(*) FROM auth_sessions")) == 0
    finally:
        engine.dispose()


def test_auth_sessions_postgres_ddl(monkeypatch):
    path = API_DIR / "alembic/versions/b91_auth_sessions.py"
    spec = importlib.util.spec_from_file_location("session_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
    )
    monkeypatch.setattr(migration, "op", Operations(context))
    migration.upgrade()
    migration.downgrade()
    sql = output.getvalue()
    assert "family_id UUID NOT NULL" in sql
    assert "ON DELETE CASCADE" in sql and "ON DELETE SET NULL" in sql
    assert "CREATE UNIQUE INDEX ix_auth_sessions_token_hash" in sql
    assert "DROP TABLE auth_sessions" in sql
    assert "ALTER TABLE" not in sql

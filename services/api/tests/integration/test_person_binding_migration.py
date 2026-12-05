"""Verify that adding person bindings preserves existing rows and leaves claims empty."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import settings
from app.core.database import Base
from app.models.gift import Gift
from app.models.gift_reveal import GiftReveal
from app.models.media_upload import MediaUpload
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User

API_DIR = Path(__file__).parents[2]


def test_person_binding_migration_is_additive(tmp_path, monkeypatch):
    database = tmp_path / "bindings.db"
    engine = create_engine(f"sqlite:///{database}")
    try:
        original_tables = [
            table for table in Base.metadata.sorted_tables if table not in {PersonBinding.__table__, GiftReveal.__table__, MediaUpload.__table__}
        ]
        Base.metadata.create_all(engine, tables=original_tables)
        with Session(engine) as session:
            session.add_all(
                [
                    User(email="buyer@example.test", password_hash="synthetic"),
                    Person(display_name="Synthetic recipient"),
                    Gift(name="Synthetic gift"),
                ]
            )
            session.commit()

        with engine.connect() as connection:
            original_rows = {
                table.name: connection.execute(table.select()).all() for table in original_tables
            }

        monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{database}")
        config = Config(str(API_DIR / "alembic.ini"))
        config.set_main_option("script_location", str(API_DIR / "alembic"))
        command.stamp(config, "b91_auth_sessions")
        command.upgrade(config, "cf01_person_bindings")

        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == "cf01_person_bindings"
            )
            assert connection.scalar(text("SELECT COUNT(*) FROM person_bindings")) == 0
            assert {
                tuple(key["column_names"])
                for key in inspect(connection).get_unique_constraints("person_bindings")
            } == {("person_id",)}
            assert inspect(connection).get_pk_constraint("person_bindings")[
                "constrained_columns"
            ] == ["user_id"]
            assert {
                table.name: connection.execute(table.select()).all() for table in original_tables
            } == original_rows
    finally:
        engine.dispose()


def test_verified_viewer_migration_upgrade_and_downgrade(tmp_path, monkeypatch):
    database = tmp_path / "verified-viewers.db"
    engine = create_engine(f"sqlite:///{database}")
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            MediaUpload.__table__.drop(connection)
            GiftReveal.__table__.drop(connection)
            connection.execute(text("ALTER TABLE person_bindings DROP COLUMN verified"))
            connection.execute(text("ALTER TABLE recipient_envelopes DROP COLUMN planned"))
        with Session(engine) as session:
            session.add_all([
                User(id=11, email="account@example.test", password_hash="synthetic"),
                Person(id=22, display_name="Synthetic recipient"),
                Gift(id=33, name="Legacy gift", status="received"),
            ])
            session.commit()
            session.execute(text("INSERT INTO person_bindings VALUES (11, 22)"))
            session.commit()

        monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{database}")
        config = Config(str(API_DIR / "alembic.ini"))
        config.set_main_option("script_location", str(API_DIR / "alembic"))
        command.stamp(config, "cf07_lookup_premium")
        command.upgrade(config, "cf08_verified_viewers")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT * FROM person_bindings")).one() == (11, 22, 0)
            assert connection.scalar(text("SELECT COUNT(*) FROM gift_reveals")) == 0
            assert connection.scalar(text("SELECT COUNT(*) FROM media_uploads")) == 0
        command.downgrade(config, "cf07_lookup_premium")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT * FROM person_bindings")).one() == (11, 22)
            assert not inspect(connection).has_table("gift_reveals")
            assert not inspect(connection).has_table("media_uploads")
            assert "planned" not in {
                column["name"] for column in inspect(connection).get_columns("recipient_envelopes")
            }
    finally:
        engine.dispose()

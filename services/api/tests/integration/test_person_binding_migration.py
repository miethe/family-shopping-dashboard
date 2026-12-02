"""Verify that adding person bindings preserves existing rows and leaves claims empty."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import settings
from app.core.database import Base
from app.models.gift import Gift
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.user import User

API_DIR = Path(__file__).parents[2]


def test_person_binding_migration_is_additive(tmp_path, monkeypatch):
    database = tmp_path / "bindings.db"
    engine = create_engine(f"sqlite:///{database}")
    try:
        original_tables = [
            table for table in Base.metadata.sorted_tables if table != PersonBinding.__table__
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

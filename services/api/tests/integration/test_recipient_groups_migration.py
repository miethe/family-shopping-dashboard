"""Rehearse upgrade and rollback against an isolated pre-group schema."""

import os
from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import settings
from app.core.database import Base
from app.models.occurrence import OccurrenceGroup, OccurrenceGroupMember
from app.models.person import Person

API_DIR = Path(__file__).parents[2]


def test_occurrence_groups_upgrade_and_downgrade(tmp_path, monkeypatch):
    url = os.environ.get("TEST_RECIPIENT_GROUPS_POSTGRES_URL")
    if url:
        assert url.startswith("postgresql+psycopg://")
    else:
        url = f"sqlite+aiosqlite:///{tmp_path / 'groups.db'}"
    synchronous_url = make_url(url)
    if synchronous_url.get_backend_name() == "sqlite":
        synchronous_url = synchronous_url.set(drivername="sqlite")
    engine = create_engine(synchronous_url)
    added = {OccurrenceGroup.__table__, OccurrenceGroupMember.__table__}
    original = [table for table in Base.metadata.sorted_tables if table not in added]
    try:
        assert not inspect(engine).get_table_names(), "The rehearsal requires an empty database"
        Base.metadata.create_all(engine, tables=original)
        with Session(engine) as session:
            session.add(Person(display_name="Synthetic pre-migration person"))
            session.commit()

        monkeypatch.setattr(settings, "DATABASE_URL", url)
        config = Config(str(API_DIR / "alembic.ini"))
        config.set_main_option("script_location", str(API_DIR / "alembic"))
        command.stamp(config, "cf02_wrapped_phase")
        command.upgrade(config, "cf03_occurrence_groups")
        assert {table.name for table in added} <= set(inspect(engine).get_table_names())

        command.downgrade(config, "cf02_wrapped_phase")
        assert set(inspect(engine).get_table_names()) == {table.name for table in original} | {
            "alembic_version"
        }
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == "cf02_wrapped_phase"
            )
            assert (
                connection.scalar(text("SELECT display_name FROM persons"))
                == "Synthetic pre-migration person"
            )
    finally:
        engine.dispose()

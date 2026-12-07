"""Apply and reverse only the action migration on a disposable synthetic schema."""

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError


def test_action_receipt_migration_preserves_existing_rows_and_enforces_actor_key():
    path = Path(__file__).parents[2] / "alembic/versions/cf10_gifting_action_receipts.py"
    spec = importlib.util.spec_from_file_location("gifting_action_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as conn:
            conn.execute(text("PRAGMA foreign_keys=ON"))
            conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO users (id) VALUES (1), (2)"))
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
                insert = text(
                    "INSERT INTO gifting_action_receipts"
                    " (id, actor_id, request_id, action_type, confirmation_digest,"
                    " occurrence_id, person_id, gift_id, placement_id, applied_revision)"
                    " VALUES (:receipt, :actor, :key, 'save_idea', :digest, 1, 1, 1, 1, :digest)"
                )
                key = uuid4().hex

                def store(actor):
                    conn.execute(
                        insert,
                        {
                            "receipt": uuid4().hex,
                            "actor": actor,
                            "key": key,
                            "digest": "a" * 64,
                        },
                    )

                store(1)
                store(2)
                with pytest.raises(IntegrityError), conn.begin_nested():
                    store(1)
                with pytest.raises(IntegrityError), conn.begin_nested():
                    store(3)
                assert conn.scalar(text("SELECT count(*) FROM gifting_action_receipts")) == 2
                migration.downgrade()
            assert "gifting_action_receipts" not in inspect(conn).get_table_names()
            assert list(conn.scalars(text("SELECT id FROM users ORDER BY id"))) == [1, 2]
    finally:
        engine.dispose()

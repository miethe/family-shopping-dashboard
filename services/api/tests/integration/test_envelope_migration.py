"""Verify PostgreSQL migration SQL and retry boundaries without a database."""

import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import DBAPIError

API = Path(__file__).parents[2]
CF13 = "cf14_legacy_reveal_keeps"  # cf14 is the parent of the envelope migration
CF14 = "cf14_envelope_public_ids"


def test_envelope_migration_exports_offline_sql():
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "--sql", f"{CF13}:{CF14}"],
        cwd=API,
        env={**os.environ, "DATABASE_URL": "postgresql+psycopg://localhost/synthetic"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    sql = result.stdout
    steps = [
        "SET LOCAL lock_timeout",
        "ADD COLUMN",
        "SET DEFAULT",
        "COMMIT;",
        "SET lock_timeout",
        "UPDATE recipient_envelopes",
        "CREATE UNIQUE INDEX CONCURRENTLY",
        "RESET lock_timeout",
        "BEGIN;",
        "SET LOCAL lock_timeout",
        "UNIQUE USING INDEX",
        "SET NOT NULL",
        "UPDATE alembic_version",
        "COMMIT;",
    ]
    position = 0
    for step in steps:
        position = sql.index(step, position) + len(step)
    timeouts = re.findall(r"SET (?:LOCAL )?lock_timeout = '([1-3])s'", sql)
    assert len(timeouts) == 3


@pytest.mark.parametrize("ddl", ["SET DEFAULT", "CREATE UNIQUE INDEX CONCURRENTLY", "SET NOT NULL"])
def test_envelope_migration_retries_lock_timeout(ddl, monkeypatch):
    scripts = ScriptDirectory.from_config(Config(str(API / "alembic.ini")))
    migration = scripts.get_revision(CF14).module
    op = MagicMock()
    op.get_context.return_value.as_sql = False
    bind = op.get_bind.return_value
    bind.execute.return_value.first.return_value = None
    commands = []

    @contextmanager
    def savepoint():
        commands.append("SAVEPOINT")
        try:
            yield
        except DBAPIError:
            commands.append("ROLLBACK TO SAVEPOINT")
            raise

    class LockTimeoutError(Exception):
        sqlstate = "55P03"

    def execute(sql):
        commands.append(sql)
        if ddl in sql:
            raise DBAPIError(sql, None, LockTimeoutError())

    bind.begin_nested.side_effect = savepoint
    op.execute.side_effect = execute
    monkeypatch.setattr(migration, "op", op)

    with pytest.raises(DBAPIError):
        migration.upgrade_postgresql()

    attempts = [index for index, sql in enumerate(commands) if ddl in sql]
    assert len(attempts) == 2
    if ddl == "CREATE UNIQUE INDEX CONCURRENTLY":
        assert commands.index("SET lock_timeout = '2s'") < attempts[0]
        assert commands[-1] == "RESET lock_timeout"
    else:
        assert any(sql.startswith("SET LOCAL lock_timeout") for sql in commands[:attempts[0]])
        assert commands[attempts[0] + 1] == "ROLLBACK TO SAVEPOINT"
        assert commands[-1] == "ROLLBACK TO SAVEPOINT"

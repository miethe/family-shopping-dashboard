"""Give recipient envelopes an opaque public id so viewers never see the sequence key."""

import secrets
from contextlib import nullcontext
from time import sleep

import sqlalchemy as sa

from alembic import op

revision = "cf14_envelope_public_ids"
down_revision = "cf13_revoke_changed_pairings"
branch_labels = None
depends_on = None

# 16 uniformly random bytes as unpadded base64url (22 characters): the same distribution and
# encoding as the ORM default (secrets.token_urlsafe(16)), so a handle cannot reveal which
# path created it. Core PostgreSQL 13+ has no random-bytes function without pgcrypto, so the
# bytes come from gen_random_uuid() (pg_strong_random): the first 8 hex digits of a v4 UUID
# carry no version or variant bits, and four independent calls give 32 random hex digits.
PG_RANDOM_HEX = " || ".join(["left(gen_random_uuid()::text, 8)"] * 4)
PG_PUBLIC_ID = (
    f"rtrim(translate(encode(decode({PG_RANDOM_HEX}, 'hex'), 'base64'), '+/', '-_'), '=')"
)

INDEX_STATE = sa.text("""
    SELECT i.indisvalid,
           EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.indexrelid) AS adopted
    FROM pg_index i
    WHERE i.indexrelid = to_regclass('uq_envelope_public_id')
""")
LOCK_TIMEOUT = "2s"
LOCK_ATTEMPTS = 2


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        upgrade_postgresql()
        return
    # SQLite (tests, local files): the table is rebuilt anyway; the ORM default covers inserts.
    with op.batch_alter_table("recipient_envelopes") as batch:
        batch.add_column(sa.Column("public_id", sa.String(32), nullable=True))
    bind = op.get_bind()
    envelopes = sa.table(
        "recipient_envelopes", sa.column("id", sa.Integer), sa.column("public_id", sa.String)
    )
    for (identifier,) in bind.execute(sa.select(envelopes.c.id)).all():
        bind.execute(
            envelopes.update()
            .where(envelopes.c.id == identifier)
            .values(public_id=secrets.token_urlsafe(16))
        )
    with op.batch_alter_table("recipient_envelopes") as batch:
        batch.alter_column("public_id", existing_type=sa.String(32), nullable=False)
        batch.create_unique_constraint("uq_envelope_public_id", ["public_id"])


def retry_lock(operation):
    for attempt in range(LOCK_ATTEMPTS):
        try:
            return operation()
        except sa.exc.DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "55P03" or attempt == LOCK_ATTEMPTS - 1:
                raise
            sleep(0.1)


def run_ddl(*statements: str) -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")

    def execute():
        savepoint = nullcontext() if op.get_context().as_sql else op.get_bind().begin_nested()
        with savepoint:
            for statement in statements:
                op.execute(statement)

    # Roll back the entire DDL group before retrying or propagating a lock timeout.
    retry_lock(execute)


def build_index() -> bool:
    # Offline SQL starts from the preceding revision and has no catalog to query.
    state = None if op.get_context().as_sql else op.get_bind().execute(INDEX_STATE).first()
    if state is not None and not state.indisvalid:
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS uq_envelope_public_id")
        state = None
    if state is None:
        op.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY uq_envelope_public_id"
            " ON recipient_envelopes (public_id)"
        )
    return state is not None and state.adopted


def upgrade_postgresql() -> None:
    # Every step can be re-run after an interruption at any point (the revision is stamped
    # only in the last transaction; env.py runs one transaction per revision).
    # 1. Metadata-only DDL (brief ACCESS EXCLUSIVE, no rewrite), committed at once: a nullable
    #    column and a database default, so a writer that never sets public_id still gets one.
    run_ddl(
        "ALTER TABLE recipient_envelopes ADD COLUMN IF NOT EXISTS public_id VARCHAR(32)",
        f"ALTER TABLE recipient_envelopes ALTER COLUMN public_id SET DEFAULT {PG_PUBLIC_ID}",
    )
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        try:
            # 2. Null-only backfill (ROW EXCLUSIVE; reads and inserts go on).
            retry_lock(lambda: op.execute(
                f"UPDATE recipient_envelopes SET public_id = {PG_PUBLIC_ID} WHERE public_id IS NULL"
            ))
            # 3. Build the index without blocking writes. Each attempt checks for an invalid
            #    index left by a previous attempt and drops it before building again.
            adopted = retry_lock(build_index)
        finally:
            op.execute("RESET lock_timeout")
    # 4. Short ACCESS EXCLUSIVE steps: adopt the built index as the constraint (no rebuild),
    #    then SET NOT NULL (one verifying scan; a no-op when already set).
    final_ddl = []
    if not adopted:
        final_ddl.append(
            "ALTER TABLE recipient_envelopes ADD CONSTRAINT uq_envelope_public_id"
            " UNIQUE USING INDEX uq_envelope_public_id"
        )
    final_ddl.append("ALTER TABLE recipient_envelopes ALTER COLUMN public_id SET NOT NULL")
    run_ddl(*final_ddl)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        # Structural reversal, safe to re-run; dropping the column drops its default.
        run_ddl(
            "ALTER TABLE recipient_envelopes DROP CONSTRAINT IF EXISTS uq_envelope_public_id",
            "DROP INDEX IF EXISTS uq_envelope_public_id",
            "ALTER TABLE recipient_envelopes DROP COLUMN IF EXISTS public_id",
        )
        return
    with op.batch_alter_table("recipient_envelopes") as batch:
        batch.drop_constraint("uq_envelope_public_id", type_="unique")
        batch.drop_column("public_id")

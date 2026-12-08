"""Give recipient envelopes an opaque public id so viewers never see the sequence key."""

import secrets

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


def upgrade_postgresql() -> None:
    # Every step can be re-run after an interruption at any point (the revision is stamped
    # only in the last transaction; env.py runs one transaction per revision).
    # 1. Metadata-only DDL (brief ACCESS EXCLUSIVE, no rewrite), committed at once: a nullable
    #    column and a database default, so a writer that never sets public_id still gets one.
    op.execute("ALTER TABLE recipient_envelopes ADD COLUMN IF NOT EXISTS public_id VARCHAR(32)")
    op.execute(f"ALTER TABLE recipient_envelopes ALTER COLUMN public_id SET DEFAULT {PG_PUBLIC_ID}")
    with op.get_context().autocommit_block():
        bind = op.get_bind()
        # 2. Null-only backfill in one statement (ROW EXCLUSIVE; reads and inserts go on).
        op.execute(f"UPDATE recipient_envelopes SET public_id = {PG_PUBLIC_ID} WHERE public_id IS NULL")
        # 3. Unique index without blocking writes. An interrupted CONCURRENTLY build leaves an
        #    INVALID index behind, which IF NOT EXISTS would silently keep: drop and rebuild it.
        state = bind.execute(INDEX_STATE).first()
        if state is not None and not state.indisvalid:
            op.execute("DROP INDEX CONCURRENTLY IF EXISTS uq_envelope_public_id")
            state = None
        if state is None:
            op.execute(
                "CREATE UNIQUE INDEX CONCURRENTLY uq_envelope_public_id"
                " ON recipient_envelopes (public_id)"
            )
        adopted = state is not None and state.adopted
    # 4. Short ACCESS EXCLUSIVE steps: adopt the built index as the constraint (no rebuild),
    #    then SET NOT NULL (one verifying scan; a no-op when already set).
    if not adopted:
        op.execute(
            "ALTER TABLE recipient_envelopes ADD CONSTRAINT uq_envelope_public_id"
            " UNIQUE USING INDEX uq_envelope_public_id"
        )
    op.execute("ALTER TABLE recipient_envelopes ALTER COLUMN public_id SET NOT NULL")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        # Structural reversal, safe to re-run; dropping the column drops its default.
        op.execute("ALTER TABLE recipient_envelopes DROP CONSTRAINT IF EXISTS uq_envelope_public_id")
        op.execute("DROP INDEX IF EXISTS uq_envelope_public_id")
        op.execute("ALTER TABLE recipient_envelopes DROP COLUMN IF EXISTS public_id")
        return
    with op.batch_alter_table("recipient_envelopes") as batch:
        batch.drop_constraint("uq_envelope_public_id", type_="unique")
        batch.drop_column("public_id")

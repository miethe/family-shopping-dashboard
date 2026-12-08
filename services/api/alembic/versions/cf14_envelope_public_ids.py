"""Give recipient envelopes an opaque public id so viewers never see the sequence key."""

import secrets

import sqlalchemy as sa

from alembic import op

revision = "cf14_envelope_public_ids"
down_revision = "cf13_revoke_changed_pairings"
branch_labels = None
depends_on = None

# Same text shape as the ORM default (secrets.token_urlsafe(16)): 16 random bytes, base64url,
# no padding, 22 characters. gen_random_uuid() is core PostgreSQL from 13 on (no extension);
# a v4 UUID carries 122 random bits.
PG_PUBLIC_ID = (
    "rtrim(translate(encode(decode(replace(gen_random_uuid()::text, '-', ''), 'hex'),"
    " 'base64'), '+/', '-_'), '=')"
)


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
    # 1. Metadata-only DDL (ACCESS EXCLUSIVE, no rewrite): a nullable column, then a database
    #    default so any writer that does not set public_id (an older app build, raw SQL) still
    #    gets a valid handle. Committed before the backfill so the lock is released at once.
    op.add_column("recipient_envelopes", sa.Column("public_id", sa.String(32), nullable=True))
    op.execute(f"ALTER TABLE recipient_envelopes ALTER COLUMN public_id SET DEFAULT {PG_PUBLIC_ID}")
    with op.get_context().autocommit_block():
        # 2. One-statement backfill under ROW EXCLUSIVE (row locks only; reads and inserts go on).
        op.execute(f"UPDATE recipient_envelopes SET public_id = {PG_PUBLIC_ID} WHERE public_id IS NULL")
        # 3. Build the unique index without blocking writes (SHARE UPDATE EXCLUSIVE).
        op.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_envelope_public_id"
            " ON recipient_envelopes (public_id)"
        )
    # 4. Short ACCESS EXCLUSIVE steps: adopt the built index as the constraint (no rebuild), and
    #    SET NOT NULL (one scan to verify; milliseconds at ~1k rows).
    op.execute(
        "ALTER TABLE recipient_envelopes ADD CONSTRAINT uq_envelope_public_id"
        " UNIQUE USING INDEX uq_envelope_public_id"
    )
    op.alter_column(
        "recipient_envelopes", "public_id", existing_type=sa.String(32), nullable=False
    )


def downgrade() -> None:
    # Structural reversal; dropping the column also drops its database default.
    with op.batch_alter_table("recipient_envelopes") as batch:
        batch.drop_constraint("uq_envelope_public_id", type_="unique")
        batch.drop_column("public_id")

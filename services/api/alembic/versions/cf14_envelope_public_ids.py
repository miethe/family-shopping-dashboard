"""Give recipient envelopes an opaque public id so viewers never see the sequence key."""

import secrets

import sqlalchemy as sa

from alembic import op

revision = "cf14_envelope_public_ids"
down_revision = "cf13_revoke_changed_pairings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Additive: a nullable column first, a random backfill, then the constraints.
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


def downgrade() -> None:
    with op.batch_alter_table("recipient_envelopes") as batch:
        batch.drop_constraint("uq_envelope_public_id", type_="unique")
        batch.drop_column("public_id")

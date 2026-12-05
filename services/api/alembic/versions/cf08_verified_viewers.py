"""Require owner verification of legacy claims and record explicit reveals."""

import sqlalchemy as sa

from alembic import op

revision = "cf08_verified_viewers"
down_revision = "cf07_lookup_premium"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "person_bindings",
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "recipient_envelopes",
        sa.Column("planned", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "media_uploads",
        sa.Column("key", sa.String(255), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
    )
    op.create_table(
        "gift_reveals",
        sa.Column("gift_id", sa.Integer(), sa.ForeignKey("gifts.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"),
                  primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("gift_reveals")
    op.drop_table("media_uploads")
    op.drop_column("recipient_envelopes", "planned")
    op.drop_column("person_bindings", "verified")

"""Record an owner's decision to keep a legacy reveal candidate hidden."""

import sqlalchemy as sa

from alembic import op

revision = "cf14_legacy_reveal_keeps"
down_revision = "cf13_revoke_changed_pairings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gift_reveal_keeps",
        sa.Column("gift_id", sa.Integer(), sa.ForeignKey("gifts.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"),
                  primary_key=True),
    )


def downgrade() -> None:
    # Dropping the table returns undecided pairs to the owner's review list; nothing is revealed.
    op.drop_table("gift_reveal_keeps")

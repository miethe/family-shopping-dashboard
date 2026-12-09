"""Record owner decisions on legacy reveal candidates, outside the activity feed."""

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
    # Audit with its own key: never shares the household activity sequence.
    op.create_table(
        "legacy_reveal_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("gift_id", sa.Integer(), sa.ForeignKey("gifts.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.CheckConstraint(
            "decision IN ('reveal', 'keep_hidden')", name="ck_legacy_reveal_reviews_decision"
        ),
    )
    op.create_index("ix_legacy_reveal_reviews_gift_id", "legacy_reveal_reviews", ["gift_id"])


def downgrade() -> None:
    # Dropping these returns undecided pairs to the owner's review list; nothing is revealed.
    op.drop_index("ix_legacy_reveal_reviews_gift_id", table_name="legacy_reveal_reviews")
    op.drop_table("legacy_reveal_reviews")
    op.drop_table("gift_reveal_keeps")

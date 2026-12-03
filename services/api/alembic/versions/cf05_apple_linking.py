"""Add operator Apple grants and preserve explicit unlink decisions."""

import sqlalchemy as sa

from alembic import op

revision = "cf05_apple_linking"
down_revision = "cf04_family_record"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "apple_email_link_disabled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.create_table(
        "pending_apple_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("code_hash", sa.String(64)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("outcome", sa.String(12)),
    )


def downgrade() -> None:
    op.drop_table("pending_apple_links")
    op.drop_column("users", "apple_email_link_disabled")

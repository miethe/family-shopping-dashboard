"""Add short-lived local gifting pairings.

Revision ID: cf12_gifting_agent_pairings
Revises: cf11_gifting_plan_actions
"""

import sqlalchemy as sa

from alembic import op

revision = "cf12_gifting_agent_pairings"
down_revision = "cf11_gifting_plan_actions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gifting_agent_pairings",
        sa.Column("credential_digest", sa.String(64), primary_key=True),
        sa.Column("code_digest", sa.String(64), unique=True),
        sa.Column("viewer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_gifting_agent_pairings_expires_at", "gifting_agent_pairings", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_table("gifting_agent_pairings")

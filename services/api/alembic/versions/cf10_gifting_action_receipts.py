"""Add durable actor-scoped gifting action receipts.

Revision ID: cf10_gifting_action_receipts
Revises: cf09_visibility_rollout
"""

import sqlalchemy as sa

from alembic import op

revision = "cf10_gifting_action_receipts"
down_revision = "cf09_visibility_rollout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gifting_action_receipts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("action_type", sa.String(32), nullable=False),
        sa.Column("confirmation_digest", sa.String(64), nullable=False),
        sa.Column("occurrence_id", sa.Integer(), nullable=False),
        sa.Column("person_id", sa.Integer(), nullable=False),
        sa.Column("gift_id", sa.Integer(), nullable=False),
        sa.Column("placement_id", sa.Integer(), nullable=False),
        sa.Column("applied_revision", sa.String(64), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("actor_id", "request_id", name="uq_gifting_action_request"),
    )


def downgrade() -> None:
    op.drop_table("gifting_action_receipts")

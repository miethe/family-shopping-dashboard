"""Add revocable refresh-token rotation families; existing tables are untouched.

Revision ID: b91_auth_sessions
Revises: b49_apple_subject
"""

import sqlalchemy as sa

from alembic import op

revision = "b91_auth_sessions"
down_revision = "b49_apple_subject"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("family_id", sa.Uuid, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "replaced_by_id", sa.Integer, sa.ForeignKey("auth_sessions.id", ondelete="SET NULL")
        ),
        sa.Column("client_label", sa.String(64)),
    )
    op.create_index("ix_auth_sessions_token_hash", "auth_sessions", ["token_hash"], unique=True)
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_index("ix_auth_sessions_family_id", "auth_sessions", ["family_id"])


def downgrade():
    op.drop_table("auth_sessions")

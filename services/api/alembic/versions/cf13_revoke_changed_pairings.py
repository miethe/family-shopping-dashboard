"""Withdraw gifting pairings when an approved account's binding changes."""

from alembic import op

revision = "cf13_revoke_changed_pairings"
down_revision = "cf12_gifting_agent_pairings"
branch_labels = None
depends_on = None

WITHDRAW = "UPDATE gifting_agent_pairings SET viewer_id = NULL WHERE viewer_id = OLD.user_id"


def upgrade() -> None:
    dialect = op.get_context().dialect.name
    if dialect == "postgresql":
        op.execute(f"""
            CREATE FUNCTION withdraw_gifting_pairings() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF NOT OLD.verified THEN
                    RETURN NULL;
                END IF;
                IF TG_OP = 'UPDATE' AND NEW.verified
                    AND NEW.user_id = OLD.user_id AND NEW.person_id = OLD.person_id THEN
                    RETURN NULL;
                END IF;
                {WITHDRAW};
                RETURN NULL;
            END;
            $$
        """)
        op.execute("""
            CREATE TRIGGER withdraw_gifting_pairings
            AFTER UPDATE OR DELETE ON person_bindings
            FOR EACH ROW EXECUTE FUNCTION withdraw_gifting_pairings()
        """)
    elif dialect == "sqlite":
        op.execute(f"""
            CREATE TRIGGER withdraw_gifting_pairings_on_update AFTER UPDATE ON person_bindings
            WHEN OLD.verified AND (NOT NEW.verified
                OR NEW.user_id <> OLD.user_id OR NEW.person_id <> OLD.person_id)
            BEGIN
                {WITHDRAW};
            END
        """)
        op.execute(f"""
            CREATE TRIGGER withdraw_gifting_pairings_on_delete AFTER DELETE ON person_bindings
            WHEN OLD.verified
            BEGIN
                {WITHDRAW};
            END
        """)

    # Approved rows have no code digest. Clear the viewer for any already-invalid
    # approval so a later bind cannot bring it back.
    op.execute("""
        UPDATE gifting_agent_pairings SET viewer_id = NULL
        WHERE viewer_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM person_bindings
            WHERE user_id = gifting_agent_pairings.viewer_id AND verified
        )
    """)


def downgrade() -> None:
    dialect = op.get_context().dialect.name
    if dialect == "postgresql":
        op.execute("DROP TRIGGER withdraw_gifting_pairings ON person_bindings")
        op.execute("DROP FUNCTION withdraw_gifting_pairings()")
    elif dialect == "sqlite":
        op.execute("DROP TRIGGER withdraw_gifting_pairings_on_update")
        op.execute("DROP TRIGGER withdraw_gifting_pairings_on_delete")

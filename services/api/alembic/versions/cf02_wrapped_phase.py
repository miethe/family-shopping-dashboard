"""Allow a wrapped phase on occurrence gifts."""

from alembic import op

revision = "cf02_wrapped_phase"
down_revision = "cf01_person_bindings"
branch_labels = None
depends_on = None


def _replace_check(phases: str) -> None:
    with op.batch_alter_table("occurrence_gifts") as table:
        table.drop_constraint("ck_occurrence_phase", type_="check")
        table.create_check_constraint("ck_occurrence_phase", f"phase IN ({phases})")


def upgrade() -> None:
    _replace_check("'considering', 'bought', 'in_hand', 'wrapped', 'given'")


def downgrade() -> None:
    op.execute("UPDATE occurrence_gifts SET phase = 'in_hand' WHERE phase = 'wrapped'")
    _replace_check("'considering', 'bought', 'in_hand', 'given'")

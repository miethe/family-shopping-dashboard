"""Add brands, catalog domains and mark references.

Revision ID: cf06_catalog_marks
Revises: cf05_apple_linking
"""

import sqlalchemy as sa

from alembic import op

revision = "cf06_catalog_marks"
down_revision = "cf05_apple_linking"
branch_labels = None
depends_on = None

STORES = (
    ("Amazon", "amazon.com"),
    ("Target", "target.com"),
    ("Walmart", "walmart.com"),
    ("Etsy", "etsy.com"),
    ("Best Buy", "bestbuy.com"),
    ("Costco", "costco.com"),
    ("IKEA", "ikea.com"),
    ("Barnes & Noble", "barnesandnoble.com"),
    ("Kohl's", "kohls.com"),
    ("Macy's", "macys.com"),
    ("REI", "rei.com"),
    ("Nordstrom", "nordstrom.com"),
    ("The Home Depot", "homedepot.com"),
    ("Apple", "apple.com"),
    ("Nike", "nike.com"),
    ("Sephora", "sephora.com"),
    ("Ulta", "ulta.com"),
    ("Michaels", "michaels.com"),
    ("GameStop", "gamestop.com"),
    ("Uncommon Goods", "uncommongoods.com"),
    ("Crate & Barrel", "crateandbarrel.com"),
    ("Williams Sonoma", "williams-sonoma.com"),
    ("Dick's Sporting Goods", "dickssportinggoods.com"),
    ("LEGO", "lego.com"),
)
BRANDS = (
    ("Crayola", "crayola.com"),
    ("LEGO", "lego.com"),
    ("Melissa & Doug", "melissaanddoug.com"),
    ("Nintendo", "nintendo.com"),
    ("Fisher-Price", "fisher-price.com"),
    ("Hasbro", "hasbro.com"),
    ("Jellycat", "jellycat.com"),
    ("Nike", "nike.com"),
)


def seed_catalog(table_name: str, entries: tuple[tuple[str, str], ...]) -> None:
    table = sa.table(table_name, sa.column("name"), sa.column("name_key"), sa.column("domain"))
    for name, domain in entries:
        key = name.casefold()
        match = sa.func.lower(sa.func.trim(table.c.name)) == op.inline_literal(key)
        op.execute(
            table.update()
            .where(match, table.c.domain.is_(None))
            .values(domain=op.inline_literal(domain))
        )
        op.execute(
            table.insert().from_select(
                ["name", "name_key", "domain"],
                sa.select(
                    op.inline_literal(name), op.inline_literal(key), op.inline_literal(domain)
                ).where(~sa.exists(sa.select(1).where(match))),
            )
        )


def upgrade() -> None:
    op.create_table(
        "brands",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("name_key", sa.String(768), nullable=False, unique=True),
        sa.Column("domain", sa.String(255)),
        sa.Column("mark_ref", sa.String(68)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.add_column("stores", sa.Column("domain", sa.String(255)))
    op.add_column("stores", sa.Column("mark_ref", sa.String(68)))
    op.add_column("stores", sa.Column("name_key", sa.String(768)))
    op.create_index("uq_stores_name_key", "stores", ["name_key"], unique=True)
    # Inline FK keeps SQLite upgrades additive as well.
    op.execute(
        "ALTER TABLE gifts ADD COLUMN brand_id INTEGER "
        "CONSTRAINT fk_gifts_brand_id REFERENCES brands(id) ON DELETE SET NULL"
    )
    op.create_index("ix_gifts_brand_id", "gifts", ["brand_id"])
    seed_catalog("stores", STORES)
    seed_catalog("brands", BRANDS)


def downgrade() -> None:
    op.drop_index("ix_gifts_brand_id", table_name="gifts")
    op.drop_column("gifts", "brand_id")
    op.drop_table("brands")
    op.drop_index("uq_stores_name_key", table_name="stores")
    op.drop_column("stores", "name_key")
    op.drop_column("stores", "mark_ref")
    op.drop_column("stores", "domain")
    # Keep store rows, since gifts may now refer to seeded stores.

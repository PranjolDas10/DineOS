"""menu_items.category and channel_fees.fixed_fee_cents

Revision ID: 0024
Revises: 0023

category: free text the owner groups dishes by ("Mains", "Drinks"); null = none.
fixed_fee_cents: a flat charge per order on top of the commission (a delivery platform's
per-order fee). Applies to sales posted from now on, like the commission: the ledger is
append-only, so earlier sales keep the fee they were posted with.
"""

from alembic import op

revision = "0024"
down_revision = "0023"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE menu_items ADD COLUMN category text CHECK (char_length(category) <= 50)"
    )
    op.execute(
        "ALTER TABLE channel_fees ADD COLUMN fixed_fee_cents integer NOT NULL DEFAULT 0"
        " CHECK (fixed_fee_cents BETWEEN 0 AND 100000)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE channel_fees DROP COLUMN fixed_fee_cents")
    op.execute("ALTER TABLE menu_items DROP COLUMN category")

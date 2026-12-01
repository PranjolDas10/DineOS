"""ingredient storage area, shift role, supplier contact, and archiving for ingredients/suppliers

Revision ID: 0022
Revises: 0021

storage_area is text + CHECK, not a Postgres enum: a new area (a "bar fridge") is a one-line
constraint swap, while ALTER TYPE ... ADD VALUE can't run inside the migration transaction
and a value can never be removed. 'other' is the default, so every existing row is valid and
clients never see a null area.

archived_at: ingredients and suppliers are referenced by recipes, prices and history, so they
are never deleted. Archived rows drop out of lists, stock and purchase orders but still cost
the dishes that use them.
"""

from alembic import op

revision = "0022"
down_revision = "0021"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE ingredients
            ADD COLUMN storage_area text NOT NULL DEFAULT 'other'
                CHECK (storage_area IN ('walk_in', 'freezer', 'dry', 'bar', 'other')),
            ADD COLUMN archived_at timestamptz
    """)
    op.execute("""
        ALTER TABLE suppliers
            ADD COLUMN contact_name text,
            ADD COLUMN email text,
            ADD COLUMN archived_at timestamptz
    """)
    op.execute("ALTER TABLE shifts ADD COLUMN role text")


def downgrade() -> None:
    op.execute("ALTER TABLE shifts DROP COLUMN role")
    op.execute(
        "ALTER TABLE suppliers DROP COLUMN contact_name, DROP COLUMN email, DROP COLUMN archived_at"
    )
    op.execute("ALTER TABLE ingredients DROP COLUMN storage_area, DROP COLUMN archived_at")

"""receipts.parses: model calls a receipt has used, so retries count against the month's budget

Revision ID: 0030
Revises: 0029
"""

from alembic import op

revision = "0030"
down_revision = "0029"


def upgrade() -> None:
    op.execute("ALTER TABLE receipts ADD COLUMN parses integer NOT NULL DEFAULT 1")


def downgrade() -> None:
    op.execute("ALTER TABLE receipts DROP COLUMN parses")

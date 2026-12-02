"""ledger_daily: the books summed per business day, written with every posting

Revision ID: 0031
Revises: 0030

Reports read one row per (day, channel, account, dish) instead of joining every entry in the
window. The ledger is the truth: `python -m app.ledger.rollup` rebuilds this table from it.
"""

from alembic import op

revision = "0031"
down_revision = "0030"

# Same statement as app.ledger.rollup.REBUILD (migrations never import app code).
BACKFILL = """
INSERT INTO ledger_daily (tenant_id, business_date, channel, account, menu_item_id, amount_cents)
SELECT t.tenant_id, t.business_date, e.channel, e.account, e.menu_item_id, sum(e.amount_cents)
FROM ledger_entries e JOIN ledger_transactions t ON t.id = e.transaction_id
GROUP BY 1, 2, 3, 4, 5
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ledger_daily (
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            business_date date NOT NULL,
            channel text,
            account text NOT NULL,
            menu_item_id uuid,
            amount_cents bigint NOT NULL,
            CONSTRAINT ledger_daily_key
                UNIQUE NULLS NOT DISTINCT (tenant_id, business_date, channel, account, menu_item_id)
        )
    """)
    op.execute("ALTER TABLE ledger_daily ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE ledger_daily FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON ledger_daily USING (tenant_id = current_tenant_id())"
    )
    # Postings add to it; only the owner role (the rebuild) deletes.
    op.execute("REVOKE DELETE, TRUNCATE ON ledger_daily FROM dineos_app")
    op.execute(BACKFILL)


def downgrade() -> None:
    op.execute("DROP TABLE ledger_daily")

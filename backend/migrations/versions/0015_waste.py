"""waste log: reason and photo on waste movements, waste as a ledger expense

Revision ID: 0015
Revises: 0014

A waste entry is a stock movement (kind 'waste') with a reason and an optional photo, so on
hand needs no second source. Its cost, at the ingredient's price when it happened, is posted to
the ledger as its own balanced transaction: waste (expense) +cost, inventory -cost. Waste
belongs to no sales channel, so ledger_entries.channel becomes nullable for it.
"""

from alembic import op

revision = "0015"
down_revision = "0014"

REASONS = ("spoiled", "dropped", "overcooked", "expired", "other")


def upgrade() -> None:
    reasons = ", ".join(f"'{r}'" for r in REASONS)
    op.execute(f"""
        ALTER TABLE stock_movements
            ADD COLUMN reason text CHECK (reason IN ({reasons})),
            ADD COLUMN photo_key text
    """)
    # Waste logged before this migration (through /v1/stock/movements) had no reason.
    op.execute("UPDATE stock_movements SET reason = 'other' WHERE kind = 'waste'")
    op.execute("""
        ALTER TABLE stock_movements
            ADD CONSTRAINT stock_movements_waste_reason
                CHECK ((kind = 'waste') = (reason IS NOT NULL)),
            ADD CONSTRAINT stock_movements_waste_photo CHECK (photo_key IS NULL OR kind = 'waste')
    """)
    # The waste log pages most recent first.
    op.execute("""
        CREATE INDEX stock_movements_waste_idx
        ON stock_movements (tenant_id, occurred_at DESC, id DESC)
        WHERE kind = 'waste'
    """)

    op.execute("ALTER TABLE ledger_transactions DROP CONSTRAINT ledger_transactions_kind_check")
    op.execute("""
        ALTER TABLE ledger_transactions ADD CONSTRAINT ledger_transactions_kind_check
        CHECK (kind IN ('sale', 'reversal', 'waste'))
    """)
    op.execute("ALTER TABLE ledger_entries DROP CONSTRAINT ledger_entries_account_check")
    op.execute("""
        ALTER TABLE ledger_entries ADD CONSTRAINT ledger_entries_account_check
        CHECK (account IN ('cash', 'revenue', 'tax_payable', 'tips_payable',
            'platform_commission', 'food_cost', 'inventory', 'waste'))
    """)
    op.execute("ALTER TABLE ledger_entries ALTER COLUMN channel DROP NOT NULL")


def downgrade() -> None:
    op.execute("DELETE FROM ledger_entries WHERE channel IS NULL")
    op.execute("DELETE FROM ledger_transactions WHERE kind = 'waste'")
    op.execute("ALTER TABLE ledger_entries ALTER COLUMN channel SET NOT NULL")
    op.execute("ALTER TABLE ledger_entries DROP CONSTRAINT ledger_entries_account_check")
    op.execute("""
        ALTER TABLE ledger_entries ADD CONSTRAINT ledger_entries_account_check
        CHECK (account IN ('cash', 'revenue', 'tax_payable', 'tips_payable',
            'platform_commission', 'food_cost', 'inventory'))
    """)
    op.execute("ALTER TABLE ledger_transactions DROP CONSTRAINT ledger_transactions_kind_check")
    op.execute("""
        ALTER TABLE ledger_transactions ADD CONSTRAINT ledger_transactions_kind_check
        CHECK (kind IN ('sale', 'reversal'))
    """)
    op.execute("DROP INDEX stock_movements_waste_idx")
    op.execute("""
        ALTER TABLE stock_movements DROP COLUMN photo_key, DROP COLUMN reason
    """)

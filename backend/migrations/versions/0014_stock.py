"""stock: append-only stock movements, par levels, low-stock alert state

Revision ID: 0014
Revises: 0013

Stock on hand is not stored anywhere. It is computed from stock_movements: the latest count
is the anchor, plus every non-count movement after it. A count is the physical truth at its
moment, so a movement that happened before it (an offline phone syncing late) is already in
it and must not be added again. See docs/decisions.md.

stock_alerts holds one row per ingredient that is currently below its reorder point and was
already alerted. Inserting that row is how the alert job claims "this crossing": the primary
key makes the alert fire once, even with two workers. The row is deleted when stock recovers.
"""

from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE ingredients
            ADD COLUMN par_level numeric CHECK (par_level >= 0),
            ADD COLUMN reorder_point numeric CHECK (reorder_point >= 0)
    """)
    # id comes from the client (UUIDv7) for offline entries: a retried sync is a no-op.
    # counted_qty is set only on counts; delta then records what the count corrected.
    op.execute("""
        CREATE TABLE stock_movements (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            ingredient_id uuid NOT NULL,
            kind text NOT NULL
                CHECK (kind IN ('count_adjust', 'receipt', 'sale_usage', 'waste', 'transfer')),
            delta numeric NOT NULL,
            counted_qty numeric CHECK (counted_qty >= 0),
            occurred_at timestamptz NOT NULL,
            ref_id uuid,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK ((kind = 'count_adjust') = (counted_qty IS NOT NULL)),
            CHECK (kind = 'count_adjust' OR delta <> 0),
            FOREIGN KEY (tenant_id, ingredient_id) REFERENCES ingredients (tenant_id, id)
        )
    """)
    op.execute("""
        CREATE INDEX stock_movements_ingredient_idx
        ON stock_movements (tenant_id, ingredient_id, occurred_at)
    """)
    op.execute("""
        CREATE INDEX stock_movements_counts_idx
        ON stock_movements (tenant_id, ingredient_id, occurred_at DESC, id DESC)
        WHERE kind = 'count_adjust'
    """)
    # Sale usage is reconciled per order (ref_id = order id).
    op.execute("""
        CREATE INDEX stock_movements_ref_idx ON stock_movements (tenant_id, ref_id)
        WHERE ref_id IS NOT NULL
    """)
    op.execute("""
        CREATE TABLE stock_alerts (
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            ingredient_id uuid NOT NULL,
            alerted_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, ingredient_id),
            FOREIGN KEY (tenant_id, ingredient_id) REFERENCES ingredients (tenant_id, id)
        )
    """)
    for table in ("stock_movements", "stock_alerts"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = current_tenant_id())"
        )
    # Corrections are new movements, never edits.
    op.execute("REVOKE UPDATE, DELETE ON stock_movements FROM dineos_app")


def downgrade() -> None:
    op.execute("DROP TABLE stock_alerts, stock_movements")
    op.execute("ALTER TABLE ingredients DROP COLUMN par_level, DROP COLUMN reorder_point")

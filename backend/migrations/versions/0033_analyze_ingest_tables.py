"""fresher planner statistics on the order and ledger tables

Revision ID: 0033
Revises: 0032

A restaurant that bulk-loads its history (CSV import, replay) adds thousands of rows that the
table statistics do not know yet. Postgres re-analyzes a table after 10% growth by default, so
for a long while the planner thinks the new restaurant's rows are rare and picks
ledger_transactions_day_idx (all of the restaurant's days, filtered by order id) instead of
ledger_transactions_order_idx for post_order's live-sale lookup: 31 ms and 24k buffer hits per
call instead of 0.14 ms. Two fixes: these tables re-analyze after 1% growth (+500 rows), and
analyze_ingest_tables() lets a job analyze orders and order_events at the end of an import
(the ledger is not in it: post_order jobs write it after the import commits, so only the 1%
setting helps there). ANALYZE needs table ownership, so the function is a definer function
like claim_job and prune_jobs.
"""

from alembic import op

revision = "0033"
down_revision = "0032"

TABLES = ("ledger_transactions", "ledger_entries", "orders", "order_events")


def upgrade() -> None:
    for table in TABLES:
        op.execute(
            f"ALTER TABLE {table} SET"
            " (autovacuum_analyze_scale_factor = 0.01, autovacuum_analyze_threshold = 500)"
        )
    analyze = "\n".join(f"            ANALYZE {t};" for t in TABLES)
    op.execute(f"""
        CREATE FUNCTION analyze_ingest_tables() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
{analyze}
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION analyze_ingest_tables() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION analyze_ingest_tables() TO dineos_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION analyze_ingest_tables()")
    for table in TABLES:
        op.execute(
            f"ALTER TABLE {table} RESET"
            " (autovacuum_analyze_scale_factor, autovacuum_analyze_threshold)"
        )

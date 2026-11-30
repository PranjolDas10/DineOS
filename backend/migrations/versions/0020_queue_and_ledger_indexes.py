"""indexes the ingestion load test showed missing: job claim order, ledger lookups by order

Revision ID: 0020
Revises: 0019

jobs: claim_job asks for the oldest ready job among the kinds a worker handles (ORDER BY
run_after LIMIT 1). jobs_ready_idx is (kind, run_after), which can't produce that order
across several kinds, so every claim read and sorted the whole backlog (26 ms per claim at
15k queued jobs), and the worker slowed down as its backlog grew. An index on run_after
alone lets the claim stop at the first ready row. The worker's urgent claim (one kind, usually
none ready, app/worker.py URGENT) would then walk the whole backlog on that index (10 ms at 20k
queued), so that kind gets its own partial index (0.03 ms). jobs_ready_idx stays for others.

ledger_transactions: post_order finds an order's live sale by order_id and checks for a
reversal by reverses_id. Neither column was indexed, so each posting scanned the whole
ledger (40 ms at 35k transactions, growing with the books). Both also back composite FKs.
"""

from alembic import op

revision = "0020"
down_revision = "0019"


def upgrade() -> None:
    op.execute("CREATE INDEX jobs_ready_order_idx ON jobs (run_after) WHERE status = 'queued'")
    op.execute(
        "CREATE INDEX jobs_ready_uber_sync_idx ON jobs (run_after)"
        " WHERE status = 'queued' AND kind = 'sync_uber_eats_order'"
    )
    op.execute(
        "CREATE INDEX ledger_transactions_order_idx ON ledger_transactions (tenant_id, order_id)"
    )
    op.execute(
        "CREATE INDEX ledger_transactions_reverses_idx ON ledger_transactions"
        " (tenant_id, reverses_id) WHERE reverses_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ledger_transactions_reverses_idx")
    op.execute("DROP INDEX ledger_transactions_order_idx")
    op.execute("DROP INDEX jobs_ready_uber_sync_idx")
    op.execute("DROP INDEX jobs_ready_order_idx")

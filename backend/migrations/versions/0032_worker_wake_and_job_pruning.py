"""wake the worker on enqueue (LISTEN/NOTIFY); prune finished jobs

Revision ID: 0032
Revises: 0031

A committed insert into jobs or order_outbox sends NOTIFY dineos_wake, so an idle worker starts
at once instead of at its next poll (the poll stays as the fallback). Postgres delivers a
notification only at commit and folds identical ones in a transaction into one, so a batch of
inserts wakes the worker once. prune_jobs deletes done jobs older than a number of days for
every restaurant (jobs are tenant-scoped, so it is a definer function like claim_job); failed
jobs stay for inspection.
"""

from alembic import op

revision = "0032"
down_revision = "0031"


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION notify_worker() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('dineos_wake', '');
            RETURN NULL;
        END $$
    """)
    for table in ("jobs", "order_outbox"):
        op.execute(f"""
            CREATE TRIGGER {table}_wake_worker AFTER INSERT ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION notify_worker()
        """)
    op.execute("""
        CREATE FUNCTION prune_jobs(keep_days integer, batch integer DEFAULT 10000)
        RETURNS integer LANGUAGE sql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp AS $$
            WITH gone AS (
                DELETE FROM jobs WHERE id IN (
                    SELECT id FROM jobs WHERE status = 'done'
                        AND updated_at < now() - make_interval(days => keep_days)
                    LIMIT batch
                ) RETURNING 1
            )
            SELECT count(*)::integer FROM gone
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION prune_jobs(integer, integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION prune_jobs(integer, integer) TO dineos_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION prune_jobs(integer, integer)")
    for table in ("jobs", "order_outbox"):
        op.execute(f"DROP TRIGGER {table}_wake_worker ON {table}")
    op.execute("DROP FUNCTION notify_worker()")

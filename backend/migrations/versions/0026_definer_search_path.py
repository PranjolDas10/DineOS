"""SECURITY DEFINER functions search pg_temp last; the app role can't write alembic_version

Revision ID: 0026
Revises: 0025

Postgres searches pg_temp first unless it is named in search_path, and the app role may create
temporary objects. A SECURITY DEFINER function runs with its owner's rights, so a temp table
or function named like one it uses could be picked up in its place. Naming pg_temp last closes
that. alembic_version got the app role's default table grants; only the owner role migrates.
"""

from alembic import op

revision = "0026"
down_revision = "0025"

_DEFINERS = """
    SELECT p.oid::regprocedure AS fn FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public' AND p.prosecdef
"""


def _set_path(path: str) -> None:
    op.execute(f"""
        DO $$
        DECLARE f regprocedure;
        BEGIN
            FOR f IN {_DEFINERS} LOOP
                EXECUTE format('ALTER FUNCTION %s SET search_path = {path}', f);
            END LOOP;
        END $$
    """)


def upgrade() -> None:
    _set_path("pg_catalog, public, pg_temp")
    op.execute("REVOKE ALL ON alembic_version FROM dineos_app")


def downgrade() -> None:
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON alembic_version TO dineos_app")
    _set_path("pg_catalog, public")

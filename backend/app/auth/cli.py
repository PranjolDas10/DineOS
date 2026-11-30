"""Bootstrap a restaurant (tenant) and its owner account (self-serve: POST /v1/auth/signup).

    uv run python -m app.auth.cli --tenant "Spice Route Kitchen" --email owner@example.com
        [--timezone America/New_York]   (IANA name; business days are local days)
    docker compose run --rm migrate python -m app.auth.cli ...   # same, in Docker

Runs as the owner DB role, because the API role can't create tenants. The password comes from
DINEOS_PASSWORD if set (scripts, demo seed), otherwise an interactive prompt.
"""

import argparse
import asyncio
import os
from getpass import getpass
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.service import hash_password
from app.config import MigrationSettings


async def create_owner(tenant: str, email: str, password: str, timezone: str) -> UUID:
    """A new restaurant owned by email. An existing account keeps its password and gets the
    restaurant added to its memberships."""
    engine = create_async_engine(MigrationSettings().migration_database_url)
    async with engine.begin() as conn:
        tenant_id: UUID = await conn.scalar(
            text("INSERT INTO tenants (name, timezone) VALUES (:n, :tz) RETURNING id"),
            {"n": tenant, "tz": timezone},
        )
        user_id = await conn.scalar(
            text("SELECT id FROM users WHERE lower(email) = lower(:e)"), {"e": email}
        ) or await conn.scalar(
            text("INSERT INTO users (email, password_hash) VALUES (:e, :h) RETURNING id"),
            {"e": email, "h": hash_password(password)},
        )
        await conn.execute(
            text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, 'owner')"),
            {"t": tenant_id, "u": user_id},
        )
    await engine.dispose()
    print(f"Created tenant {tenant_id} with owner {email}")
    return tenant_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--email", required=True)
    # Business days for labor cost are local days. Validated: an unknown name fails here.
    parser.add_argument("--timezone", type=lambda tz: str(ZoneInfo(tz)), default="UTC")
    args = parser.parse_args()
    password = os.environ.get("DINEOS_PASSWORD") or getpass("Owner password: ")
    asyncio.run(create_owner(args.tenant, args.email, password, args.timezone))


if __name__ == "__main__":
    main()

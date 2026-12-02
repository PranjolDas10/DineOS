"""Operator commands for delivery-store claims (run on the server, with the owner DB role).

    python -m app.integrations.cli verify <integration_id>

DoorDash only gives store onboarding (the merchant signs in and picks our integration) to
approved partners. Until DineOS has that access, an operator confirms a pending DoorDash claim
out of band (the merchant shows the store in their DoorDash portal, or DoorDash support
confirms) and then runs this. Uber Eats needs no operator: its sign-in proves ownership."""

import argparse
import asyncio
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import MigrationSettings


async def verify(integration_id: UUID) -> str:
    engine = create_async_engine(MigrationSettings().migration_database_url)
    try:
        async with engine.begin() as conn:
            store = await conn.scalar(
                text(
                    "UPDATE integrations SET status = 'verified', expires_at = NULL,"
                    " version = version + 1, updated_at = now()"
                    " WHERE id = :i AND status = 'pending' AND expires_at > now()"
                    " RETURNING external_store_id"
                ),
                {"i": integration_id},
            )
    except IntegrityError:
        return "Another restaurant already has this store verified; nothing changed."
    finally:
        await engine.dispose()
    return f"Verified store {store}." if store else "No live pending claim with that id."


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("verify").add_argument("integration_id", type=UUID)
    args = parser.parse_args()
    print(asyncio.run(verify(args.integration_id)))


if __name__ == "__main__":
    main()

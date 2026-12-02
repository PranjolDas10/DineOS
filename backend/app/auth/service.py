"""Public interface of the auth module: accounts, the restaurants a user belongs to
(memberships), sessions (login, refresh, switch, logout), invites, and the request dependencies
every other module uses to get a tenant-scoped session and to check the caller's role.

A user is one global identity (email + password). Each membership gives them a role in one
restaurant. An access token is always scoped to one restaurant (tid) with the role held there,
so every other module keeps working on "one tenant per request" with RLS."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import ratelimit
from app.api import Problem
from app.auth.tokens import (
    ACCESS_TTL,
    REFRESH_TTL,
    decode_access,
    hash_secret,
    issue_access,
    new_secret,
)
from app.db import SessionLocal, set_tenant

Role = Literal["owner", "manager", "staff"]
# Who may see money (profit, costs, prices, sales, wages) and run the restaurant's settings.
MANAGERS: tuple[Role, ...] = ("owner", "manager")
INVITE_TTL = timedelta(days=7)
RESET_TTL = timedelta(minutes=30)
MIN_PASSWORD = 8
_RANK: dict[str, int] = {"staff": 0, "manager": 1, "owner": 2}

_hasher = PasswordHasher()  # argon2id with the library's OWASP-aligned defaults
# Verified against when the email is unknown, so both paths take the same time
# (otherwise response time reveals which emails have accounts).
_DUMMY_HASH = _hasher.hash("not-a-real-password")
_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}
_bearer = HTTPBearer(auto_error=False)


def _invite_gone() -> Problem:
    return Problem(410, "This invite link was already used, revoked or has expired.")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _verify(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError:
        return False


async def _password_ok(password_hash: str | None, password: str) -> bool:
    # argon2 is deliberately slow (~50 ms of CPU). Off the event loop, so other requests
    # keep being served while one login hashes.
    ok = await asyncio.to_thread(_verify, password_hash or _DUMMY_HASH, password)
    return ok and password_hash is not None


async def _user_by_email(session: AsyncSession, email: str) -> Row[Any] | None:
    return (
        await session.execute(text("SELECT * FROM auth_user_by_email(:e)"), {"e": email})
    ).one_or_none()


async def _hash_new_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise Problem(422, f"Use a password of at least {MIN_PASSWORD} characters.")
    return await asyncio.to_thread(hash_password, password)


async def _new_user(session: AsyncSession, email: str, password: str) -> UUID:
    password_hash = await _hash_new_password(password)
    user_id: UUID = await session.scalar(
        text("SELECT auth_create_user(:e, :h)"), {"e": email, "h": password_hash}
    )
    return user_id


async def memberships(session: AsyncSession, user_id: UUID) -> Sequence[Row[Any]]:
    """Every restaurant the user belongs to (tenant_id, role, restaurant), oldest first.
    Crosses tenants, so it goes through the SECURITY DEFINER function."""
    rows = await session.execute(text("SELECT * FROM auth_memberships(:u)"), {"u": user_id})
    return rows.all()


async def login(email: str, password: str) -> dict[str, Any]:
    """Signs in to the user's oldest restaurant; the app switches from there."""
    async with SessionLocal() as session, session.begin():
        user = await _user_by_email(session, email)
        if not await _password_ok(user.password_hash if user else None, password) or not user:
            raise Problem(401, "Wrong email or password.", _UNAUTHORIZED)
        joined = await memberships(session, user.id)
        if not joined:
            raise Problem(403, "This account isn't part of any restaurant any more.")
        await set_tenant(session, joined[0].tenant_id)
        return await _issue_pair(session, user.id, joined[0].tenant_id, joined[0].role)


OnCreate = Callable[[AsyncSession], Awaitable[None]]


async def signup(
    restaurant: str,
    timezone: str,
    currency: str,
    email: str,
    password: str,
    on_create: OnCreate,
    tenant_id: UUID | None = None,
) -> dict[str, Any]:
    """Create a restaurant with the caller as its owner, in one transaction: either the
    restaurant, the account, the membership and the defaults (on_create, run inside the new
    tenant) all exist afterwards, or none do. An existing account adds a restaurant to itself
    by giving its password.

    Idempotent by the client's tenant_id: a retry or a double-click sends the same id and gets
    a session in the restaurant the first request made, not a second restaurant."""
    async with SessionLocal() as session, session.begin():
        # One sign-up per email at a time: a double-click's second request waits here, then
        # finds the account and the restaurant the first one committed.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('signup:' || lower(:e), 0))"),
            {"e": email},
        )
        user = await _user_by_email(session, email)
        if user is None:
            user_id = await _new_user(session, email, password)
        elif await _password_ok(user.password_hash, password):
            user_id = user.id
        else:
            # Worded so it doesn't name an existing account (security review M1). The status still
            # differs from a new email's 201; closing that needs verify-before-create sign-up.
            raise Problem(
                409,
                "We couldn't create a restaurant with this email and password. If you already"
                " use DineOS, sign in (or reset your password) and add the restaurant from there,"
                " or enter your existing password here.",
            )
        created: UUID | None = await session.scalar(
            text("SELECT auth_create_tenant(:id, :n, :tz, :c)"),
            {"id": tenant_id, "n": restaurant, "tz": timezone, "c": currency},
        )
        if created is None:
            # This id exists already: the same sign-up again, if this person owns it.
            owned = any(
                m.tenant_id == tenant_id and m.role == "owner"
                for m in await memberships(session, user_id)
            )
            if not owned:
                raise Problem(409, "This sign-up was already used. Reload the page and try again.")
            assert tenant_id is not None  # created is only None for a given id
            await set_tenant(session, tenant_id)
            return await _issue_pair(session, user_id, tenant_id, "owner")
        tenant_id = created
        await set_tenant(session, tenant_id)
        await session.execute(
            text("INSERT INTO memberships (user_id, role) VALUES (:u, 'owner')"), {"u": user_id}
        )
        await on_create(session)
        return await _issue_pair(session, user_id, tenant_id, "owner")


async def _claim(session: AsyncSession, token: str) -> Row[Any] | None:
    """Use a refresh token once and return its row, or None if it is unknown, expired, revoked
    or already used. Presenting a used one means it was copied, so the whole family (every token
    from that sign-in) is revoked: the caller must commit before it fails the request."""
    row = (
        await session.execute(
            text("SELECT * FROM auth_refresh_token(:h)"), {"h": hash_secret(token)}
        )
    ).one_or_none()
    if row is None:
        return None
    await set_tenant(session, row.tenant_id)
    # Atomic claim. Two concurrent refreshes with one token: the second waits on the
    # row lock, re-checks WHERE, matches nothing, and is treated as reuse.
    claimed = await session.scalar(
        text(
            "UPDATE refresh_tokens SET used_at = now() WHERE id = :id"
            " AND used_at IS NULL AND revoked_at IS NULL AND expires_at > now()"
            " RETURNING id"
        ),
        {"id": row.id},
    )
    if claimed is not None:
        return row
    reused = await session.scalar(
        text(
            "SELECT used_at IS NOT NULL AND revoked_at IS NULL FROM refresh_tokens WHERE id = :id"
        ),
        {"id": row.id},
    )
    if reused:
        await _revoke_family(session, row.family_id)
    return None


def _bad_refresh() -> Problem:
    return Problem(401, "Refresh token expired, revoked or already used.", _UNAUTHORIZED)


async def refresh(token: str) -> dict[str, Any]:
    """Rotate: each refresh token works once. The role is re-read, so a role change reaches
    the next access token."""
    async with SessionLocal() as session:
        async with session.begin():
            row = await _claim(session, token)
            if row is not None:
                role = await session.scalar(
                    text("SELECT role FROM memberships WHERE user_id = :u"), {"u": row.user_id}
                )
                return await _issue_pair(session, row.user_id, row.tenant_id, role, row.family_id)
        # Committed above: a reuse revocation must persist even though this request fails.
        raise _bad_refresh()


async def switch(token: str, tenant_id: UUID) -> dict[str, Any]:
    """Trade this sign-in's refresh token for a session in another restaurant the user belongs
    to. The token is used up like a refresh (so reuse detection still applies), its family is
    ended, and a new family starts in the target restaurant: families never span tenants, so
    revoking one always stays inside one RLS scope."""
    async with SessionLocal() as session:
        async with session.begin():
            row = await _claim(session, token)
            if row is not None:
                target = next(
                    (
                        m
                        for m in await memberships(session, row.user_id)
                        if m.tenant_id == tenant_id
                    ),
                    None,
                )
                if target is None:
                    # Raised inside the transaction: the claim rolls back, the token still works.
                    raise Problem(403, "You're not a member of that restaurant.")
                await _revoke_family(session, row.family_id)
                await set_tenant(session, tenant_id)
                return await _issue_pair(session, row.user_id, tenant_id, target.role)
        raise _bad_refresh()


async def logout(token: str) -> None:
    """Idempotent: an unknown or already-revoked token is not an error."""
    async with SessionLocal() as session, session.begin():
        row = (
            await session.execute(
                text("SELECT * FROM auth_refresh_token(:h)"), {"h": hash_secret(token)}
            )
        ).one_or_none()
        if row is not None:
            await set_tenant(session, row.tenant_id)
            await _revoke_family(session, row.family_id)


async def _revoke_family(session: AsyncSession, family_id: UUID) -> None:
    await session.execute(
        text(
            "UPDATE refresh_tokens SET revoked_at = now()"
            " WHERE family_id = :f AND revoked_at IS NULL"
        ),
        {"f": family_id},
    )


async def _issue_pair(
    session: AsyncSession,
    user_id: UUID,
    tenant_id: UUID,
    role: str,
    family_id: UUID | None = None,
) -> dict[str, Any]:
    """Needs the session scoped to tenant_id. No family_id = a new sign-in."""
    token, token_hash = new_secret()
    await session.execute(
        text(
            "INSERT INTO refresh_tokens (user_id, family_id, token_hash, expires_at)"
            " VALUES (:u, :f, :h, :e)"
        ),
        {
            "u": user_id,
            "f": family_id or uuid.uuid4(),
            "h": token_hash,
            "e": datetime.now(UTC) + REFRESH_TTL,
        },
    )
    return {
        "access_token": issue_access(user_id, tenant_id, role),
        "refresh_token": token,
        "token_type": "bearer",
        "expires_in": int(ACCESS_TTL.total_seconds()),
    }


# --- Passwords: reset by link, change, sign out everywhere ---


async def request_password_reset(email: str) -> str | None:
    """A 30-minute single-use reset token for the account with this email, or None when there
    is no such account. The caller answers the same either way (no account enumeration).
    A newer link replaces an older unused one."""
    async with SessionLocal() as session, session.begin():
        user = await _user_by_email(session, email)
        if user is None:
            return None
        token, token_hash = new_secret()
        await session.execute(
            text("SELECT auth_create_password_reset(:u, :h, :ttl, NULL)"),
            {"u": user.id, "h": token_hash, "ttl": RESET_TTL},
        )
        return token


async def reset_password(token: str, password: str) -> dict[str, Any]:
    """Use the link once: set the password, end every session in every restaurant (whoever
    knew the old password is signed out), and sign in to the oldest restaurant."""
    password_hash = await _hash_new_password(password)
    async with SessionLocal() as session, session.begin():
        user_id: UUID | None = await session.scalar(
            text("SELECT auth_reset_password(:t, :h)"),
            {"t": hash_secret(token), "h": password_hash},
        )
        if user_id is None:
            raise Problem(410, "This reset link was already used or is older than 30 minutes.")
        joined = await memberships(session, user_id)
        if not joined:
            raise Problem(403, "This account isn't part of any restaurant any more.")
        await set_tenant(session, joined[0].tenant_id)
        return await _issue_pair(session, user_id, joined[0].tenant_id, joined[0].role)


async def member_reset_link(
    session: AsyncSession, caller: UUID, caller_role: str, tenant_id: UUID, user_id: UUID
) -> dict[str, Any]:
    """For a team member who can't get email: the owner or manager hands them a reset link.
    Only for someone below the caller's role, and only if this is their only restaurant: a
    link is a way into the account, and the caller must not gain one into another restaurant."""
    if user_id == caller:
        raise Problem(409, "Change your own password from Account.")
    target = (
        await session.execute(
            text(
                "SELECT m.role, u.email FROM memberships m JOIN users u ON u.id = m.user_id"
                " WHERE m.user_id = :u"
            ),
            {"u": user_id},
        )
    ).one_or_none()
    if target is None:
        raise Problem(404, "Member not found.")
    if _RANK[target.role] >= _RANK[caller_role]:
        raise Problem(403, "You can make reset links only for people below your role.")
    if any(m.tenant_id != tenant_id for m in await memberships(session, user_id)):
        raise Problem(
            409,
            "They also belong to another restaurant, so only they can reset their password:"
            ' "Forgot password" on the sign-in page.',
        )
    token, token_hash = new_secret()
    expires_at = await session.scalar(
        text("SELECT auth_create_password_reset(:u, :h, :ttl, :by)"),
        {"u": user_id, "h": token_hash, "ttl": RESET_TTL, "by": caller},
    )
    return {"token": token, "expires_at": expires_at, "email": target.email}


async def change_password(
    session: AsyncSession, user_id: UUID, tenant_id: UUID, role: str, current: str, new: str
) -> dict[str, Any]:
    """Signed in, knows the current password. Every other session ends; this one gets a new pair."""
    password_hash = await session.scalar(
        text("SELECT password_hash FROM users WHERE id = :u"), {"u": user_id}
    )
    if not await _password_ok(password_hash, current):
        # Not 401: that means "your session is gone" to every client.
        raise Problem(422, "Your current password isn't right.")
    await session.execute(
        text("SELECT auth_set_password(:u, :h)"),
        {"u": user_id, "h": await _hash_new_password(new)},
    )
    return await _issue_pair(session, user_id, tenant_id, role)


async def logout_everywhere(session: AsyncSession, user_id: UUID) -> None:
    """Every refresh token of this person, in every restaurant. Access tokens already handed out
    run out within ACCESS_TTL (15 minutes)."""
    await session.execute(text("SELECT auth_revoke_sessions(:u)"), {"u": user_id})


# --- Team: members and invites (all inside the caller's tenant) ---


async def members(session: AsyncSession) -> list[dict[str, Any]]:
    rows = await session.execute(
        text(
            "SELECT u.id AS user_id, u.email, m.role, m.created_at"
            " FROM memberships m JOIN users u ON u.id = m.user_id ORDER BY m.created_at, u.id"
        )
    )
    return [dict(row._mapping) for row in rows]


async def set_role(session: AsyncSession, caller: UUID, user_id: UUID, role: Role) -> None:
    """Last write wins (no version column): one owner edits a handful of rows."""
    if user_id == caller:
        raise Problem(409, "You can't change your own role.")
    found = await session.scalar(
        text("UPDATE memberships SET role = :r WHERE user_id = :u RETURNING user_id"),
        {"r": role, "u": user_id},
    )
    if found is None:
        raise Problem(404, "Member not found.")


async def remove_member(session: AsyncSession, caller: UUID, user_id: UUID) -> None:
    """Their sessions and phones in this restaurant go with them (FK cascade), and an access
    token they already hold stops working on its next request (current_claims)."""
    if user_id == caller:
        raise Problem(409, "You can't remove yourself.")
    found = await session.scalar(
        text("DELETE FROM memberships WHERE user_id = :u RETURNING user_id"), {"u": user_id}
    )
    if found is None:
        raise Problem(404, "Member not found.")


async def user_ids_with_role(session: AsyncSession, roles: Sequence[str]) -> list[UUID]:
    rows = await session.scalars(
        text("SELECT user_id FROM memberships WHERE role = ANY(:r)"), {"r": list(roles)}
    )
    return list(rows)


_INVITE_COLUMNS = "id, email, role, expires_at, created_at"


async def create_invite(
    session: AsyncSession, caller_role: str, email: str, role: Role
) -> dict[str, Any]:
    """A single-use link. Only its hash is stored, so the token is returned once, here.
    A new invite for the same email replaces the pending one."""
    if role == "owner" and caller_role != "owner":
        raise Problem(403, "Only an owner can invite another owner.")
    member = await session.scalar(
        text(
            "SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id"
            " WHERE lower(u.email) = lower(:e)"
        ),
        {"e": email},
    )
    if member:
        raise Problem(409, "This person is already on the team.")
    # One pending invite per email (partial unique index): a new one replaces its link and
    # role in place, so two managers inviting the same person at once leave one live link.
    token, token_hash = new_secret()
    row = (
        await session.execute(
            text(
                "INSERT INTO invites (email, role, token_hash, expires_at) VALUES (:e, :r, :h, :x)"
                " ON CONFLICT (tenant_id, lower(email))"
                " WHERE accepted_at IS NULL AND revoked_at IS NULL"
                " DO UPDATE SET email = EXCLUDED.email, role = EXCLUDED.role,"
                " token_hash = EXCLUDED.token_hash, expires_at = EXCLUDED.expires_at,"
                f" created_at = now() RETURNING {_INVITE_COLUMNS}"
            ),
            {"e": email, "r": role, "h": token_hash, "x": datetime.now(UTC) + INVITE_TTL},
        )
    ).one()
    return {**row._mapping, "token": token}


async def pending_invites(session: AsyncSession) -> list[dict[str, Any]]:
    rows = await session.execute(
        text(
            f"SELECT {_INVITE_COLUMNS} FROM invites WHERE accepted_at IS NULL"
            " AND revoked_at IS NULL AND expires_at > now() ORDER BY id DESC"
        )
    )
    return [dict(row._mapping) for row in rows]


async def revoke_invite(session: AsyncSession, invite_id: UUID) -> None:
    """Idempotent: revoking twice keeps the first time."""
    found = await session.scalar(
        text(
            "UPDATE invites SET revoked_at = coalesce(revoked_at, now()) WHERE id = :id"
            " RETURNING id"
        ),
        {"id": invite_id},
    )
    if found is None:
        raise Problem(404, "Invite not found.")


async def _invite(session: AsyncSession, token: str) -> Row[Any]:
    row = (
        await session.execute(text("SELECT * FROM auth_invite(:h)"), {"h": hash_secret(token)})
    ).one_or_none()
    if row is None or not row.pending:
        raise _invite_gone()
    return row


async def lookup_invite(token: str) -> dict[str, Any]:
    """What the accept page shows before the person commits."""
    async with SessionLocal() as session, session.begin():
        invite = await _invite(session, token)
        account = await _user_by_email(session, invite.email)
        return {
            "restaurant": invite.restaurant,
            "email": invite.email,
            "role": invite.role,
            "account_exists": account is not None,
        }


async def accept_invite(
    token: str, password: str, guard_password: Callable[[str], Awaitable[None]]
) -> tuple[dict[str, Any], str]:
    """Join the restaurant: an existing account proves itself with its password, a new email
    gets an account with this password. The invite is claimed atomically, so a link works once
    even when two people press accept at the same moment."""
    async with SessionLocal() as session, session.begin():
        invite = await _invite(session, token)
        await set_tenant(session, invite.tenant_id)
        # Claim first: a second concurrent accept waits on this row lock and then gets a 410,
        # instead of racing to create the same new account. Any later failure rolls it back.
        claimed = await session.scalar(
            text(
                "UPDATE invites SET accepted_at = now() WHERE id = :id AND accepted_at IS NULL"
                " AND revoked_at IS NULL AND expires_at > now() RETURNING id"
            ),
            {"id": invite.id},
        )
        if claimed is None:
            raise _invite_gone()
        user = await _user_by_email(session, invite.email)
        if user is None:
            user_id = await _new_user(session, invite.email, password)
        else:
            # Whoever holds the link can try this account's password: the same limits as
            # login, or a manager could invite a victim's email and guess from many IPs.
            await guard_password(invite.email.lower())
            if not await _password_ok(user.password_hash, password):
                raise Problem(401, "Wrong password for this account.", _UNAUTHORIZED)
            user_id = user.id
        # Already a member (invited twice, or joined another way): keep the role they have.
        await session.execute(
            text(
                "INSERT INTO memberships (user_id, role) VALUES (:u, :r)"
                " ON CONFLICT (tenant_id, user_id) DO NOTHING"
            ),
            {"u": user_id, "r": invite.role},
        )
        role = await session.scalar(
            text("SELECT role FROM memberships WHERE user_id = :u"), {"u": user_id}
        )
        return await _issue_pair(session, user_id, invite.tenant_id, role), invite.email.lower()


# --- Request dependencies ---


async def current_claims(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict[str, Any]:
    """The token's signature is not enough: the user must still hold that role in that
    restaurant, so removing a member or changing a role takes effect on their next request.
    One indexed lookup per request (FastAPI runs this once per request, however many
    dependencies ask for Claims). A 401 here makes the client refresh, which re-reads the role
    or, for a removed member, fails because their refresh tokens were deleted with the
    membership."""
    if credentials is None:
        raise Problem(401, "Missing bearer token.", _UNAUTHORIZED)
    try:
        claims = decode_access(credentials.credentials)
        user_id, tenant_id = UUID(str(claims["sub"])), UUID(str(claims["tid"]))
    except (jwt.InvalidTokenError, ValueError):
        raise Problem(401, "Invalid or expired token.", _UNAUTHORIZED) from None
    async with SessionLocal() as session:
        held = {(m.tenant_id, m.role) for m in await memberships(session, user_id)}
    if (tenant_id, claims["role"]) not in held:
        raise Problem(401, "Your access to this restaurant changed. Sign in again.", _UNAUTHORIZED)
    return claims


Claims = Annotated[dict[str, Any], Depends(current_claims)]


def require_manager(claims: Claims) -> None:
    """Owner or manager. current_claims already checked the token's role is the one held now."""
    if claims["role"] not in MANAGERS:
        raise Problem(403, "Only an owner or manager can do this.")


def require_owner(claims: Claims) -> None:
    if claims["role"] != "owner":
        raise Problem(403, "Only an owner can do this.")


# Use as `dependencies=[Managers]` on a router or route.
Managers = Depends(require_manager)
Owners = Depends(require_owner)


async def tenant_session(claims: Claims) -> AsyncIterator[AsyncSession]:
    """One transaction per request, scoped to the token's tenant. Commit on success,
    rollback on error. Rate-limited per tenant before any database work."""
    await ratelimit.check(ratelimit.TENANT, claims["tid"])
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, UUID(claims["tid"]))
        yield session


# scope="function": commit before the response is sent, so a failed commit is never a 2xx.
TenantSession = Annotated[AsyncSession, Depends(tenant_session, scope="function")]


# --- First-run checklist (onboarding) state kept on the restaurant ---


async def onboarding_state(session: AsyncSession) -> dict[str, Any]:
    """Whether the restaurant settings were saved since sign-up, whether the team has started
    (someone else joined or is invited), and whether the owner closed the checklist."""
    row = (
        await session.execute(
            text(
                "SELECT version > 1 AS reviewed, onboarding_dismissed_at,"
                " (SELECT count(*) FROM memberships) > 1 OR EXISTS (SELECT 1 FROM invites"
                "  WHERE accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now()) AS team"
                " FROM tenants"
            )
        )
    ).one()
    return dict(row._mapping)


async def dismiss_onboarding(session: AsyncSession) -> None:
    await session.execute(
        text(
            "UPDATE tenants SET onboarding_dismissed_at = coalesce(onboarding_dismissed_at, now())"
        )
    )

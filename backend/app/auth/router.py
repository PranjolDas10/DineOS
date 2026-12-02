import hmac
import ipaddress
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from pydantic import AfterValidator, BaseModel, StringConstraints
from sqlalchemy import text

from app import mailer, ratelimit
from app.api import Problem, etag, if_match
from app.auth import service
from app.checklists import service as checklists
from app.config import settings

router = APIRouter(prefix="/v1/auth", tags=["auth"])

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=254,
        # No <>,;:" either: the address goes into an email To: header as typed.
        pattern=r'^[^@\s<>,;:"]+@[^@\s<>,;:"]+$',
    ),
]
# Upper bound so a huge body can't make argon2 burn CPU (cheap DoS).
Password = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
Secret = Annotated[str, StringConstraints(min_length=1, max_length=200)]


def _zone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Unknown time zone; use an IANA name like America/New_York.") from None
    return name


class LoginIn(BaseModel):
    email: Email
    password: Password


class SignupIn(BaseModel):
    restaurant: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    # Business days (labor cost, checklists, "today") are this zone's local days.
    timezone: Annotated[str, AfterValidator(_zone)]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] = "USD"
    email: Email
    password: Password
    # Made by the client (UUIDv7) once per sign-up form: sending it again returns the same
    # restaurant instead of creating a second one.
    tenant_id: UUID | None = None


class RefreshIn(BaseModel):
    refresh_token: Secret


class SwitchIn(BaseModel):
    refresh_token: Secret
    tenant_id: UUID


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int


def client_ip(request: Request) -> str:
    """The person's IP, for rate limits. The web dashboard calls these routes from its server,
    so the TCP peer is the web container for every browser user; it passes the browser's IP in
    X-DineOS-Client-IP, which is believed only next to the shared BFF secret. Phones call the
    API directly (behind a proxy, uvicorn's FORWARDED_ALLOW_IPS makes request.client real)."""
    secret, given = settings.bff_shared_secret, request.headers.get("x-dineos-bff")
    candidates = [request.client.host if request.client else ""]
    if secret and given and hmac.compare_digest(given.encode(), secret.encode()):
        candidates.insert(0, request.headers.get("x-dineos-client-ip", ""))
    for raw in candidates:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue  # the BFF had no client IP to give: fall back to the peer
        # One IPv6 home or phone gets a whole /64 to pick addresses from: limit the /64.
        return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)
    return "unknown"


@router.post("/login", response_model=TokenPair)
async def login(body: LoginIn, request: Request) -> Any:
    ip, account = client_ip(request), body.email.lower()
    await ratelimit.check_password_guess(account, ip)
    tokens = await service.login(body.email, body.password)
    await ratelimit.remember_ip(account, ip)
    return tokens


@router.post("/signup", response_model=TokenPair, status_code=201)
async def signup(body: SignupIn, request: Request) -> Any:
    """Create a restaurant and its owner account, signed in to it. An existing account (right
    password) gets the new restaurant added instead. Starts with a closing checklist."""
    # Same buckets as login: with an existing email this endpoint checks a password too.
    ip, account = client_ip(request), body.email.lower()
    await ratelimit.check_password_guess(account, ip)
    await ratelimit.check(ratelimit.SIGNUP_IP, ip)
    tokens = await service.signup(
        body.restaurant,
        body.timezone,
        body.currency,
        body.email,
        body.password,
        on_create=checklists.create_default_template,
        tenant_id=body.tenant_id,
    )
    await ratelimit.remember_ip(account, ip)
    return tokens


@router.post("/refresh", response_model=TokenPair)
async def refresh(body: RefreshIn) -> Any:
    return await service.refresh(body.refresh_token)


@router.post("/switch", response_model=TokenPair)
async def switch(body: SwitchIn) -> Any:
    """Sign in to another restaurant you belong to. Uses up the refresh token like /refresh;
    drop the old pair and keep the new one."""
    return await service.switch(body.refresh_token, body.tenant_id)


@router.post("/logout", status_code=204)
async def logout(body: RefreshIn) -> Response:
    await service.logout(body.refresh_token)
    return Response(status_code=204)


def _web_link(path: str) -> str:
    return f"{settings.web_url.rstrip('/')}{path}"


class ResetRequestIn(BaseModel):
    email: Email


class ResetIn(BaseModel):
    token: Secret
    password: Password


@router.post("/password-reset", status_code=202)
async def request_password_reset(
    body: ResetRequestIn, request: Request, background: BackgroundTasks
) -> Response:
    """Email a 30-minute reset link if the account exists. Always 202 with no body, and the
    lookup, the token and the email all happen after the response, so neither the answer nor
    its timing tells whether the email has an account. Limited per IP and per address."""
    await ratelimit.check(ratelimit.LOGIN_IP, client_ip(request))
    await ratelimit.check(ratelimit.RESET_ACCOUNT, body.email.lower())
    background.add_task(_email_reset_link, body.email)
    return Response(status_code=202)


async def _email_reset_link(email: str) -> None:
    token = await service.request_password_reset(email)
    if token is not None:
        await mailer.send(
            email,
            "Reset your DineOS password",
            "Someone asked to reset the password for this DineOS account.\n\n"
            "Choose a new password here (the link works once, for 30 minutes):\n"
            f"{_web_link(f'/reset-password/{token}')}\n\n"
            "If it wasn't you, ignore this email: your password stays the same.",
        )


@router.post("/password-reset/confirm", response_model=TokenPair)
async def reset_password(body: ResetIn, request: Request) -> Any:
    """Set a new password with the link's token. Signs out every session (all restaurants) and
    signs in here."""
    await ratelimit.check(ratelimit.LOGIN_IP, client_ip(request))
    return await service.reset_password(body.token, body.password)


class PasswordChangeIn(BaseModel):
    current_password: Password
    new_password: Password


@router.post("/password", response_model=TokenPair)
async def change_password(
    body: PasswordChangeIn,
    request: Request,
    session: service.TenantSession,
    claims: service.Claims,
) -> Any:
    """Change your password. Every other session (phones too) is signed out; keep the new pair."""
    user_id = UUID(claims["sub"])
    email = await session.scalar(text("SELECT email FROM users WHERE id = :id"), {"id": user_id})
    await ratelimit.check_password_guess(str(email).lower(), client_ip(request))
    return await service.change_password(
        session,
        user_id,
        UUID(claims["tid"]),
        claims["role"],
        body.current_password,
        body.new_password,
    )


@router.post("/logout-all", status_code=204)
async def logout_all(session: service.TenantSession, claims: service.Claims) -> Response:
    """Sign out on every device, in every restaurant, this one included."""
    await service.logout_everywhere(session, UUID(claims["sub"]))
    return Response(status_code=204)


class Membership(BaseModel):
    tenant_id: UUID
    restaurant: str
    role: service.Role


class Me(BaseModel):
    restaurant: str
    timezone: str
    currency: str
    # The restaurant's local date: "the last 7 days" must not depend on where a server runs.
    today: date
    email: str | None
    user_id: UUID
    tenant_id: UUID
    role: service.Role
    # Every restaurant this account can switch to, the current one included.
    memberships: list[Membership]


@router.get("/me", response_model=Me)
async def me(session: service.TenantSession, claims: service.Claims) -> Any:
    """Who is signed in, the restaurant's clock, and the restaurants to switch between. RLS
    limits the first two queries to the caller's tenant, so neither needs a tenant filter."""
    tenant = (
        await session.execute(text("SELECT name, timezone, currency FROM tenants"))
    ).one_or_none()
    user_id = UUID(claims["sub"])
    email = await session.scalar(text("SELECT email FROM users WHERE id = :id"), {"id": user_id})
    if tenant is None or email is None:
        # A token can outlive its restaurant or the membership. Say "sign in again",
        # not 500, so the web app drops the session instead of failing every page.
        raise Problem(401, "This account no longer exists.", {"WWW-Authenticate": "Bearer"})
    name, timezone, currency = tenant
    return {
        "restaurant": name,
        "timezone": timezone,
        "currency": currency,
        "today": datetime.now(ZoneInfo(timezone)).date(),
        "email": email,
        "user_id": user_id,
        "tenant_id": claims["tid"],
        "role": claims["role"],
        "memberships": [m._mapping for m in await service.memberships(session, user_id)],
    }


# --- Team (members and invites) ---


class MemberOut(BaseModel):
    user_id: UUID
    email: str
    role: service.Role
    created_at: datetime


class RoleIn(BaseModel):
    role: service.Role


@router.get("/members", response_model=list[MemberOut], dependencies=[service.Managers])
async def list_members(session: service.TenantSession) -> Any:
    return await service.members(session)


@router.patch("/members/{user_id}", status_code=204, dependencies=[service.Owners])
async def set_member_role(
    user_id: UUID, body: RoleIn, session: service.TenantSession, claims: service.Claims
) -> Response:
    await service.set_role(session, UUID(claims["sub"]), user_id, body.role)
    return Response(status_code=204)


@router.delete("/members/{user_id}", status_code=204, dependencies=[service.Owners])
async def remove_member(
    user_id: UUID, session: service.TenantSession, claims: service.Claims
) -> Response:
    await service.remove_member(session, UUID(claims["sub"]), user_id)
    return Response(status_code=204)


class InviteIn(BaseModel):
    email: Email
    role: service.Role = "staff"


class InviteOut(BaseModel):
    id: UUID
    email: str
    role: service.Role
    expires_at: datetime
    created_at: datetime


class InviteCreated(InviteOut):
    token: str
    # Share it any way (text, WhatsApp). Also emailed when email is on.
    url: str
    # True: email is on and the link is being emailed. False: email is off, send the link.
    emailed: bool


@router.post(
    "/invites", response_model=InviteCreated, status_code=201, dependencies=[service.Managers]
)
async def create_invite(
    body: InviteIn,
    session: service.TenantSession,
    claims: service.Claims,
    background: BackgroundTasks,
) -> Any:
    """The link is shown once: only its hash is stored. Valid for 7 days, works once. Emailed
    after the commit (never a link that didn't save) when email is on."""
    invite = await service.create_invite(session, claims["role"], body.email, body.role)
    url = _web_link(f"/invite/{invite['token']}")
    restaurant = await session.scalar(text("SELECT name FROM tenants"))
    background.add_task(
        mailer.send,
        invite["email"],
        f"Join {restaurant} on DineOS",
        f"You're invited to {restaurant} on DineOS as {invite['role']}.\n\n"
        f"Join here (the link works once, for 7 days):\n{url}",
    )
    return {**invite, "url": url, "emailed": mailer.enabled()}


class ResetLink(BaseModel):
    url: str
    expires_at: datetime
    emailed: bool


@router.post(
    "/members/{user_id}/reset-link", response_model=ResetLink, dependencies=[service.Managers]
)
async def member_reset_link(
    user_id: UUID,
    session: service.TenantSession,
    claims: service.Claims,
    background: BackgroundTasks,
) -> Any:
    """A 30-minute password reset link for a member below your role whose only restaurant is
    this one. Shown to you to pass on (and emailed to them when email is on)."""
    link = await service.member_reset_link(
        session, UUID(claims["sub"]), claims["role"], UUID(claims["tid"]), user_id
    )
    url = _web_link(f"/reset-password/{link['token']}")
    background.add_task(
        mailer.send,
        link["email"],
        "Reset your DineOS password",
        f"Your manager made a password reset link for you (it works once, for 30 minutes):\n{url}",
    )
    return {"url": url, "expires_at": link["expires_at"], "emailed": mailer.enabled()}


@router.get("/invites", response_model=list[InviteOut], dependencies=[service.Managers])
async def list_invites(session: service.TenantSession) -> Any:
    """Pending only: not accepted, not revoked, not expired."""
    return await service.pending_invites(session)


@router.delete("/invites/{invite_id}", status_code=204, dependencies=[service.Managers])
async def revoke_invite(invite_id: UUID, session: service.TenantSession) -> Response:
    await service.revoke_invite(session, invite_id)
    return Response(status_code=204)


class InviteTokenIn(BaseModel):
    # In the body, not the URL path, so the token stays out of access logs.
    token: Secret


class InvitePreview(BaseModel):
    restaurant: str
    email: str
    role: service.Role
    # True: sign in with that account's password to join. False: choose a password.
    account_exists: bool


class AcceptIn(InviteTokenIn):
    password: Password


@router.post("/invites/lookup", response_model=InvitePreview)
async def lookup_invite(body: InviteTokenIn) -> Any:
    return await service.lookup_invite(body.token)


@router.post("/invites/accept", response_model=TokenPair)
async def accept_invite(body: AcceptIn, request: Request) -> Any:
    """Join the restaurant and get signed in to it."""
    ip = client_ip(request)
    await ratelimit.check(ratelimit.LOGIN_IP, ip)

    async def guard(account: str) -> None:
        await ratelimit.check_password_guess(account, ip)

    tokens, account = await service.accept_invite(body.token, body.password, guard)
    await ratelimit.remember_ip(account, ip)
    return tokens


# --- The restaurant itself (name, clock, currency) ---

restaurant_router = APIRouter(prefix="/v1/restaurant", tags=["restaurant"])


class RestaurantOut(BaseModel):
    name: str
    timezone: str
    currency: str
    version: int


class RestaurantPatch(BaseModel):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    timezone: Annotated[str, AfterValidator(_zone)] | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None


_RESTAURANT = "SELECT name, timezone, currency, version FROM tenants"


@restaurant_router.get("", response_model=RestaurantOut, dependencies=[service.Managers])
async def get_restaurant(session: service.TenantSession, response: Response) -> Any:
    row = (await session.execute(text(_RESTAURANT))).one()
    response.headers["ETag"] = etag(row.version)
    return row._mapping


@restaurant_router.patch("", response_model=RestaurantOut, dependencies=[service.Owners])
async def update_restaurant(
    body: RestaurantPatch,
    version: Annotated[int, Depends(if_match)],
    session: service.TenantSession,
    response: Response,
) -> Any:
    """Owner only. A time zone change moves every business day, labor day and checklist due
    time from now on; past days keep the dates they were recorded under."""
    values = body.model_dump(exclude_unset=True, exclude_none=True)
    sets = "".join(f"{column} = :{column}, " for column in values)  # columns from the model
    row = (
        await session.execute(
            text(
                f"UPDATE tenants SET {sets}version = version + 1 WHERE version = :v"
                " RETURNING name, timezone, currency, version"
            ),
            {**values, "v": version},
        )
    ).one_or_none()
    if row is None:
        raise Problem(412, "The restaurant's settings changed since you read them. Reload.")
    if "timezone" in values:
        # Start the checklist day chain for "today" in the new zone (deduplicated by date).
        await checklists.ensure_schedule(session, await checklists.local_today(session))
    response.headers["ETag"] = etag(row.version)
    return row._mapping

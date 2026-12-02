from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.auth.service import Claims, Managers, TenantSession
from app.config import settings
from app.integrations import service

router = APIRouter(tags=["integrations"])


class IntegrationIn(BaseModel):
    provider: Literal["uber_eats", "doordash", "pickup"]
    # The platform's store id (Uber: the store UUID the webhooks carry as meta.user_id).
    # Not used for pickup, which is keyed by the restaurant.
    external_store_id: str | None = Field(default=None, min_length=1, max_length=200)
    # Accept new orders automatically once they are recorded (Uber cancels after 11.5 min).
    auto_accept: bool = True


class IntegrationOut(BaseModel):
    id: UUID
    provider: str
    external_store_id: str
    auto_accept: bool
    # pending: claimed but not proven, receives no orders, gone at expires_at. verified: the
    # platform (or an operator, for DoorDash) confirmed this restaurant controls the store.
    status: Literal["pending", "verified"]
    expires_at: datetime | None
    # Pickup only, and only in the response that made it (connect, rotate-secret): the HMAC
    # key the restaurant's own system signs its webhooks with. Never listed.
    secret: str | None
    created_at: datetime


class PickupResult(BaseModel):
    result: Literal["new", "updated", "duplicate", "stale"]


class IntegrationPatch(BaseModel):
    auto_accept: bool


class IntegrationList(BaseModel):
    items: list[IntegrationOut]
    # Where the platforms and the restaurant's own system post webhooks (no trailing slash).
    webhook_base_url: str
    # Server-side switches (env): without them the webhook answers 503 whatever is connected.
    uber_eats_configured: bool
    doordash_configured: bool


@router.get("/v1/integrations", response_model=IntegrationList, dependencies=[Managers])
async def list_integrations(session: TenantSession) -> Any:
    return {
        "items": await service.list_integrations(session),
        "webhook_base_url": settings.public_api_url.rstrip("/"),
        "uber_eats_configured": bool(settings.uber_eats_client_secret),
        "doordash_configured": bool(settings.doordash_webhook_secret),
    }


@router.post(
    "/v1/integrations", response_model=IntegrationOut, status_code=201, dependencies=[Managers]
)
async def connect_integration(body: IntegrationIn, claims: Claims, session: TenantSession) -> Any:
    return await service.connect(
        session, UUID(claims["tid"]), body.provider, body.external_store_id, body.auto_accept
    )


class UberConnectStart(BaseModel):
    # Send the browser here. Uber returns it to WEB_URL/settings/integrations/uber-callback.
    authorize_url: str


class UberConnectIn(BaseModel):
    code: str = Field(min_length=1, max_length=2000)
    state: str = Field(min_length=1, max_length=2000)


class UberConnectResult(BaseModel):
    connected: list[str]  # store ids now verified for this restaurant (and activated at Uber)
    taken: list[str]  # stores this Uber account manages that another restaurant already proved


@router.post(
    "/v1/integrations/uber-eats/authorize",
    response_model=UberConnectStart,
    dependencies=[Managers],
)
async def start_uber_connect(claims: Claims) -> Any:
    """Step 1 of connecting Uber Eats: the restaurant signs in to Uber, which is how we know
    they control the stores (typing a store id proves nothing)."""
    url = service.start_uber_connect(UUID(claims["tid"]), UUID(claims["sub"]))
    return {"authorize_url": url}


@router.post(
    "/v1/integrations/uber-eats/complete",
    response_model=UberConnectResult,
    dependencies=[Managers],
)
async def complete_uber_connect(body: UberConnectIn, claims: Claims, session: TenantSession) -> Any:
    """Step 2, called by the dashboard with what Uber sent back. Must be the same signed-in
    person and restaurant that started step 1."""
    return await service.complete_uber_connect(
        session, UUID(claims["tid"]), UUID(claims["sub"]), body.code, body.state
    )


@router.patch(
    "/v1/integrations/{integration_id}", response_model=IntegrationOut, dependencies=[Managers]
)
async def update_integration(
    integration_id: UUID, body: IntegrationPatch, session: TenantSession
) -> Any:
    return await service.update_auto_accept(session, integration_id, body.auto_accept)


@router.post(
    "/v1/integrations/{integration_id}/rotate-secret",
    response_model=IntegrationOut,
    dependencies=[Managers],
)
async def rotate_integration_secret(integration_id: UUID, session: TenantSession) -> Any:
    """New pickup signing secret, returned this once. The old one stops working at once."""
    return await service.rotate_secret(session, integration_id)


@router.delete("/v1/integrations/{integration_id}", status_code=204, dependencies=[Managers])
async def disconnect_integration(integration_id: UUID, session: TenantSession) -> Response:
    await service.disconnect(session, integration_id)
    return Response(status_code=204)


@router.post("/v1/webhooks/uber-eats", status_code=200, include_in_schema=False)
async def uber_eats_webhook(request: Request) -> Response:
    """Called by Uber, not by our clients: authenticated by signature, not a bearer token."""
    await service.receive_uber_eats(await request.body(), request.headers.get("x-uber-signature"))
    return Response(status_code=200)


@router.post(
    "/v1/webhooks/pickup/{tenant_id}",
    status_code=200,
    response_model=PickupResult,
    include_in_schema=False,  # called by the restaurant's own system, signed, not a bearer client
)
async def pickup_webhook(tenant_id: UUID, request: Request) -> Any:
    """The restaurant's own site or phone system posts each order version here, signed:
    X-DineOS-Signature = lowercase hex HMAC-SHA256 of the raw body, keyed with the secret
    from POST /v1/integrations {"provider": "pickup"}. Body: see integrations/pickup.py."""
    body = await request.body()
    result = await service.receive_pickup(
        tenant_id, body, request.headers.get("x-dineos-signature")
    )
    return {"result": result}


@router.post("/v1/webhooks/doordash", status_code=200, include_in_schema=False)
async def doordash_webhook(request: Request) -> Response:
    """Called by DoorDash: authenticated by the Authorization value set in their portal."""
    await service.receive_doordash(await request.body(), request.headers.get("authorization"))
    return Response(status_code=200)

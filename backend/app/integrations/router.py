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

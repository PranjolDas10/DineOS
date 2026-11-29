from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from app.auth.service import Claims, TenantSession
from app.push import service

router = APIRouter(prefix="/v1/devices", tags=["devices"])


class DeviceIn(BaseModel):
    token: str = Field(min_length=1, max_length=4096)
    platform: Literal["android", "ios", "web"] = "android"


@router.post("", status_code=204)
async def register_device(body: DeviceIn, claims: Claims, session: TenantSession) -> Response:
    """Idempotent: call it on every sign-in and app start, and when FCM rotates the token."""
    await service.register(session, UUID(claims["sub"]), body.token, body.platform)
    return Response(status_code=204)


@router.delete("/{token}", status_code=204)
async def unregister_device(token: str, session: TenantSession) -> Response:
    """Sign-out. Idempotent: an unknown token is already gone, so it is also a 204."""
    await service.unregister(session, token)
    return Response(status_code=204)

"""User uploads (receipt photos, sales exports) in S3 (SeaweedFS locally). The API never
proxies file bytes: clients upload straight to storage with a presigned PUT URL, and the
worker reads the object back. Keys always start with "<tenant_id>/"."""

import functools
import re
import time
import uuid
from typing import Any, Literal

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel

from app.config import settings

BUCKET = "uploads"
UPLOAD_TTL_SECONDS = 600
PHOTO_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


class UploadUrlIn(BaseModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]


class UploadUrlOut(BaseModel):
    object_key: str
    upload_url: str
    expires_in: int


def photo_upload(tenant_id: str, content_type: str) -> dict[str, Any]:
    """Step 1 of every photo upload (receipts, waste, checklist proof): a fresh key namespaced
    by tenant and a presigned PUT for it. The client then registers the key with the record."""
    ext = next(e for e, mt in PHOTO_TYPES.items() if mt == content_type)
    key = f"{tenant_id}/{uuid.uuid4()}.{ext}"
    return {
        "object_key": key,
        "upload_url": presign_put(key, content_type),
        "expires_in": UPLOAD_TTL_SECONDS,
    }


def is_photo_key(tenant_id: str, key: str) -> bool:
    """A key from photo_upload for this tenant, so a record can't point at another tenant's file."""
    return re.fullmatch(rf"{re.escape(tenant_id)}/[0-9a-f-]{{36}}\.(jpg|png|webp)", key) is not None


def media_type(key: str) -> str:
    return PHOTO_TYPES[key.rsplit(".", 1)[-1]]


@functools.cache  # one client per endpoint: building one costs ~5 ms, signing with it ~0.1 ms
def _client(endpoint: str) -> Any:
    # Path-style addressing: local S3 servers serve buckets at /bucket, not bucket.host.
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def presign_put(key: str, content_type: str) -> str:
    """Signing is local computation (no network call). Content-Type is part of the signature,
    so the upload must send the same header."""
    url: str = _client(settings.s3_public_endpoint_url).generate_presigned_url(
        "put_object",
        Params={"Bucket": BUCKET, "Key": key, "ContentType": content_type},
        ExpiresIn=UPLOAD_TTL_SECONDS,
    )
    return url


def presign_get(key: str) -> str:
    """Short-lived read URL for showing a photo in the browser, without proxying its bytes."""
    url: str = _client(settings.s3_public_endpoint_url).generate_presigned_url(
        "get_object", Params={"Bucket": BUCKET, "Key": key}, ExpiresIn=UPLOAD_TTL_SECONDS
    )
    return url


def put_bytes(key: str, data: bytes, content_type: str) -> None:
    """Blocking. Server-side writes only (the demo seed); clients upload with presign_put."""
    _client(settings.s3_endpoint_url).put_object(
        Bucket=BUCKET, Key=key, Body=data, ContentType=content_type
    )


# A presigned PUT can't cap size, so the worker checks before it reads an object into memory
# (and before a photo goes to Claude). Phones send ~1-4 MB photos; exports are far smaller.
PHOTO_MAX_BYTES = 10 * 1024 * 1024
CSV_MAX_BYTES = 20 * 1024 * 1024


class Rejected(Exception):
    """The uploaded object is too large or not the type it was signed for. Permanent."""


def get_bytes(key: str, max_bytes: int, content_type: str | None = None) -> bytes:
    """Blocking (boto3 is sync): call through asyncio.to_thread. Checks the object's size and
    type from the response headers before reading the body, so an oversized upload never
    reaches memory."""
    obj = _client(settings.s3_endpoint_url).get_object(Bucket=BUCKET, Key=key)
    if obj["ContentLength"] > max_bytes:
        obj["Body"].close()
        raise Rejected(f"File is larger than {max_bytes // (1024 * 1024)} MB.")
    if content_type and obj.get("ContentType") != content_type:
        obj["Body"].close()
        raise Rejected(f"File is not {content_type}.")
    body: bytes = obj["Body"].read()
    return body


def cors_origins() -> list[str]:
    """Sites allowed to PUT straight to storage: CORS_ALLOWED_ORIGINS (comma-separated), or
    just the web dashboard (WEB_URL) when unset. Origins have no path or trailing slash."""
    raw = settings.cors_allowed_origins or settings.web_url
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    if not origins:  # S3 rejects an empty rule as malformed XML; say why instead
        raise RuntimeError("Set CORS_ALLOWED_ORIGINS or WEB_URL to the dashboard's address.")
    return origins


def cors_configuration() -> dict[str, Any]:
    """The browser uploads sales exports with a presigned PUT, so storage must answer its
    preflight (OPTIONS) for our dashboard's origin. Per-bucket rules, because that is the
    standard S3 API: the same call works on SeaweedFS and on AWS S3. Do not list OPTIONS in
    the methods (SeaweedFS rejects it; preflight is answered on its own)."""
    return {
        "CORSRules": [
            {
                "ID": "dashboard-uploads",
                "AllowedOrigins": cors_origins(),
                "AllowedMethods": ["PUT", "GET", "HEAD"],
                "AllowedHeaders": ["*"],
                "ExposeHeaders": ["ETag"],
                "MaxAgeSeconds": 3000,
            }
        ]
    }


def ensure_bucket() -> None:
    """Idempotent setup, run once per deploy: python -m app.storage. Creates the bucket and
    (re)applies its CORS rules from the current env. Retries while the server is starting."""
    client = _client(settings.s3_endpoint_url)
    for attempt in range(60):
        try:
            try:
                client.head_bucket(Bucket=BUCKET)
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in ("404", "NoSuchBucket", "NotFound"):
                    raise  # e.g. 403: not ours, or a server error while starting: don't create
                client.create_bucket(Bucket=BUCKET)
            client.put_bucket_cors(Bucket=BUCKET, CORSConfiguration=cors_configuration())
            return
        except (BotoCoreError, ClientError):  # server still starting (refused, 5xx): retry
            if attempt == 59:
                raise
            time.sleep(1)


if __name__ == "__main__":
    ensure_bucket()

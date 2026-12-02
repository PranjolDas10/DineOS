"""Storage must be public (phones and browsers upload to it) yet refuse anyone without a
signature: unsigned requests get 403, presigned URLs from the API work."""

import uuid

import httpx
import pytest

from app import storage
from app.config import settings


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> str:
    # The host is part of a presigned URL's signature: sign for the address this test calls.
    monkeypatch.setattr(settings, "s3_public_endpoint_url", settings.s3_endpoint_url)
    storage.ensure_bucket()
    return f"auth-test/{uuid.uuid4()}.jpg"


def test_unsigned_requests_are_refused(key: str) -> None:
    storage.put_bytes(key, b"photo", "image/jpeg")
    base = f"{settings.s3_endpoint_url}/{storage.BUCKET}"
    assert httpx.get(f"{base}?list-type=2").status_code == 403
    assert httpx.get(f"{base}/{key}").status_code == 403
    put = httpx.put(f"{base}/{key}", content=b"<script>", headers={"Content-Type": "text/html"})
    assert put.status_code == 403
    assert storage.get_bytes(key, storage.PHOTO_MAX_BYTES) == b"photo"  # not overwritten


def test_presigned_urls_still_work(key: str) -> None:
    url = storage.presign_put(key, "image/jpeg")
    assert httpx.put(url, content=b"photo", headers={"Content-Type": "image/jpeg"}).is_success
    # Content-Type is signed: the same URL can't store HTML on the storage origin.
    assert httpx.put(url, content=b"x", headers={"Content-Type": "text/html"}).status_code == 403
    assert httpx.get(storage.presign_get(key)).content == b"photo"


def test_presigned_put_works_with_what_an_android_phone_sends(key: str) -> None:
    """OkHttp sends the signed Content-Type, an exact Content-Length, Accept-Encoding and its own
    User-Agent, and no x-amz-* headers. Photos are megabytes, not a few bytes."""
    photo = b"\xff\xd8\xff\xe0" + bytes(3 * 1024 * 1024)
    headers = {
        "Content-Type": "image/jpeg",
        "Accept-Encoding": "gzip",
        "User-Agent": "okhttp/4.12.0",
    }
    url = storage.presign_put(key, "image/jpeg")
    assert httpx.put(url, content=photo, headers=headers).is_success
    assert storage.get_bytes(key, storage.PHOTO_MAX_BYTES, "image/jpeg") == photo

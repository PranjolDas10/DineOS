"""The browser uploads sales exports straight to storage, so storage must allow our origin."""

from collections.abc import Iterator

import httpx
import pytest

from app import storage
from app.config import settings


def test_origins_come_from_the_env_or_fall_back_to_the_dashboard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_url", "https://app.example.com/")
    monkeypatch.setattr(settings, "cors_allowed_origins", "")
    assert storage.cors_origins() == ["https://app.example.com"]
    monkeypatch.setattr(
        settings, "cors_allowed_origins", " http://localhost:3000/ ,https://a.example.com,, "
    )
    assert storage.cors_origins() == ["http://localhost:3000", "https://a.example.com"]


@pytest.fixture
def restore_bucket_rules() -> Iterator[None]:
    """The test rewrites the shared bucket's rules: put the env's own back afterwards."""
    yield
    storage.ensure_bucket()


@pytest.mark.usefixtures("restore_bucket_rules")
def test_storage_answers_a_browser_preflight_only_for_allowed_origins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "cors_allowed_origins", "http://localhost:3100")
    storage.ensure_bucket()  # idempotent: applies the rules above
    url = f"{settings.s3_endpoint_url}/{storage.BUCKET}/preflight/test.csv"

    def preflight(origin: str) -> httpx.Response:
        return httpx.options(
            url,
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "content-type",
            },
        )

    ok = preflight("http://localhost:3100")
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3100"
    assert "PUT" in ok.headers["access-control-allow-methods"]
    assert "access-control-allow-origin" not in preflight("https://evil.example").headers


def test_an_empty_origin_setting_fails_loudly_instead_of_sending_s3_a_bad_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_url", "")
    monkeypatch.setattr(settings, "cors_allowed_origins", "")
    with pytest.raises(RuntimeError, match="CORS_ALLOWED_ORIGINS"):
        storage.cors_origins()


def test_ensure_bucket_creates_a_missing_bucket_then_applies_the_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(storage, "BUCKET", "cors-test-fresh")
    client = storage._client(settings.s3_endpoint_url)
    try:
        storage.ensure_bucket()
        rules = client.get_bucket_cors(Bucket="cors-test-fresh")["CORSRules"]
        assert rules[0]["AllowedOrigins"] == storage.cors_origins()
        storage.ensure_bucket()  # and again: nothing to create, same rules
    finally:
        client.delete_bucket_cors(Bucket="cors-test-fresh")
        client.delete_bucket(Bucket="cors-test-fresh")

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

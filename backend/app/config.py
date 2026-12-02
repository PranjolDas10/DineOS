from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Every secret ever published in this repo (compose, .env.example, CI) contains this word.
# Outside DEV_MODE the API refuses to start with one of them.
_PUBLIC_SECRET_MARKER = "insecure"


class Settings(BaseSettings):
    """All config comes from the environment (or backend/.env locally). No defaults for secrets."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # Local development and CI only: allows the public dev secrets checked into this repo.
    # Never set in production.
    dev_mode: bool = False
    # HS256 signing key for access tokens. RFC 7518 3.2: at least 256 bits.
    jwt_secret: str = Field(min_length=32)
    # S3 API (SeaweedFS locally). boto3 reads the keys from the standard AWS_* env vars itself;
    # the secret is read here only so the public-secret guard below can check it.
    aws_secret_access_key: str | None = None
    # Prometheus scrape port, separate from the API so it is never exposed publicly.
    metrics_port: int = 9100
    # Cache and rate-limit buckets only: everything in it can be lost without harm.
    redis_url: str = "redis://localhost:6379/0"
    # Celery broker for order ingestion. Its own Redis database: flushing the cache database
    # (db 0) must never drop queued order messages.
    celery_broker_url: str = "redis://localhost:6379/1"
    s3_endpoint_url: str = "http://localhost:8333"
    # Presigned URLs embed the host in their signature, so they must be signed for the host
    # the phone will call (in Compose the API reaches storage as seaweedfs:8333, the phone can't).
    s3_public_endpoint_url: str = "http://localhost:8333"
    # Sites whose browsers may PUT directly to storage (comma-separated origins). Empty = the
    # web dashboard only (WEB_URL). Applied to the bucket by `python -m app.storage`.
    cors_allowed_origins: str = ""
    # Cheapest model first; the eval harness decides whether a bigger one earns its cost.
    receipt_model: str = "claude-haiku-5-5"
    # Local dev only: with no ANTHROPIC_API_KEY, DEV_FAKE_EXTRACTOR=1 makes receipt parsing return
    # a canned result instead of failing, so scans reach review. Has no effect once a key is set.
    anthropic_api_key: str | None = None
    dev_fake_extractor: bool = False
    # Claude spend per restaurant per calendar month (UTC). The Anthropic limit is shared by
    # every restaurant, so one restaurant (or one staff login) must not be able to use it up.
    # Tokens count what parsed receipts used plus an estimate for those still waiting.
    receipt_parses_per_month: int = 500
    receipt_tokens_per_month: int = 2_000_000
    # Uber Eats Marketplace app. The secret also signs Uber's webhooks. Unset = integration off.
    uber_eats_client_id: str | None = None
    uber_eats_client_secret: str | None = None
    uber_eats_api_url: str = "https://api.uber.com"
    uber_eats_auth_url: str = "https://auth.uber.com/oauth/v2/token"
    # Where the restaurant signs in to Uber to prove it controls a store (OAuth authorize).
    uber_eats_authorize_url: str = "https://auth.uber.com/oauth/v2/authorize"
    # DoorDash Marketplace: the Authorization header value entered for our webhook in the
    # DoorDash portal. Unset = DoorDash off (webhooks answer 503).
    doordash_webhook_secret: str | None = None
    # Shared with the web dashboard's server (BFF). With it, the API believes the browser IP the
    # BFF forwards for sign-in rate limits; without it every web user shares the BFF's IP.
    bff_shared_secret: str | None = None
    # This API's public address, shown to the owner as the webhook URL to register.
    public_api_url: str = "http://localhost:8000"
    # The web dashboard's public address, for links the API hands out (invite links).
    web_url: str = "http://localhost:3000"
    # Key for the HMAC that turns a customer's phone or platform id into the stored identity.
    # Unset = derived from JWT_SECRET. Set it in production: changing it (or the JWT secret
    # while this is unset) makes every customer look new again.
    customer_hash_key: str | None = None
    # Outgoing email (password resets, invites) over SMTP; any free tier works. Unset host =
    # email off: links are shown to copy instead. Port 465 = TLS, otherwise STARTTLS.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    # The From address, e.g. "DineOS <no-reply@example.com>". Empty = SMTP_USER.
    smtp_from: str | None = None
    # Firebase service-account key (JSON, raw or base64) for FCM push. Unset = push off.
    fcm_service_account_json: str | None = None

    @model_validator(mode="after")
    def _no_public_secrets(self) -> Self:
        public = [
            name
            for name, value in (
                ("JWT_SECRET", self.jwt_secret),
                ("AWS_SECRET_ACCESS_KEY", self.aws_secret_access_key),
                ("BFF_SHARED_SECRET", self.bff_shared_secret),
                ("CUSTOMER_HASH_KEY", self.customer_hash_key),
            )
            if value and _PUBLIC_SECRET_MARKER in value
        ]
        if public and not self.dev_mode:
            # Anyone who has read this repo could forge tokens or read every tenant's files.
            raise ValueError(
                f"{', '.join(public)}: public development value. Generate one with"
                ' python -c "import secrets; print(secrets.token_urlsafe(48))"'
                " (or set DEV_MODE=1 for local development only)."
            )
        if not self.dev_mode and not self.customer_hash_key:
            # The fallback derives it from JWT_SECRET, so rotating that secret after an
            # incident would silently split every customer in two.
            raise ValueError(
                "Set CUSTOMER_HASH_KEY (a long random value, kept forever) outside DEV_MODE."
            )
        return self


class MigrationSettings(BaseSettings):
    """Owner-role DSN for Alembic and test setup. Bypasses RLS, so the API never loads it."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    migration_database_url: str


settings = Settings()

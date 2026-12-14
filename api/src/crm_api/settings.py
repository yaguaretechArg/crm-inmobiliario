from functools import lru_cache
from urllib.parse import SplitResult, parse_qs, urlsplit

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _split(value: str) -> SplitResult:
    """urlsplit, but its own errors (e.g. brackets left around a password) quote part of the URL: replace them."""
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises on a non-numeric port, also quoting the URL
    except ValueError:
        raise ValueError("is not a valid URL (brackets or characters that need escaping?)") from None
    return parts


class Settings(BaseSettings):
    """Read from the environment (Lambda) or `api/.env` (local). See api/.env.example."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Supabase project URL (local: http://127.0.0.1:54321). The JWT issuer and its public keys come from it.
    supabase_url: str
    # Postgres through the Supabase pooler in transaction mode (cloud: port 6543).
    database_url: str
    # Front origins allowed to call the API. The default is local development only; in AWS the list of
    # organization hosts comes from template.yaml (CorsOriginRegex).
    cors_origin_regex: str = r"^http://localhost:3000$"
    jwt_audience: str = "authenticated"
    # Only when the API reaches Supabase by another name than the one in the tokens' `iss`
    # (e.g. the Lambda emulator inside Docker). Empty: <SUPABASE_URL>/auth/v1.
    jwt_issuer: str = ""
    # Interactive docs and the generated OpenAPI under /api/v1. Off in AWS; on for local development.
    expose_docs: bool = False
    # Lead assistant (module ai_assistant). The model is a setting: Claude Haiku 5.5 for now.
    anthropic_model: str = "claude-haiku-5-5"
    # Secrets Manager secret with the Anthropic API key (AWS). The key is read when the assistant is
    # first used, never stored in the Lambda's configuration.
    anthropic_secret_id: str = ""
    # Local development only (api/.env): the key itself, instead of the secret.
    anthropic_api_key: str = ""

    @field_validator("database_url")
    @classmethod
    def _postgres_url(cls, value: str) -> str:
        value = value.strip()
        parts = _split(value)
        # libpq also takes the host as a parameter (`?host=/path/to/socket`).
        has_host = bool(parts.hostname) or bool(parse_qs(parts.query).get("host"))
        if parts.scheme not in ("postgresql", "postgres") or not has_host:
            raise ValueError("has to be a Postgres URL: postgresql://user:password@host:port/database")
        return value

    @field_validator("supabase_url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        value = value.strip()
        parts = _split(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("has to be the project URL: https://<ref>.supabase.co")
        return value

    @property
    def auth_url(self) -> str:
        # The URL may come with or without a trailing slash.
        return self.supabase_url.rstrip("/") + "/auth/v1"

    @property
    def issuer(self) -> str:
        return self.jwt_issuer.rstrip("/") or self.auth_url

    @property
    def public_files_url(self) -> str:
        """Base of the public bucket `org-public` (catalog photos): + "/<org_id>/<path>"."""
        return self.supabase_url.rstrip("/") + "/storage/v1/object/public/org-public"

    @property
    def jwks_url(self) -> str:
        return self.auth_url + "/.well-known/jwks.json"


class ConfigurationError(RuntimeError):
    """Invalid or missing settings. Names the variables, never their values (the database URL has a password)."""


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]  # required fields come from the environment
    except ValidationError as e:
        problems = "; ".join(f"{str(err['loc'][0]).upper()}: {err['msg']}" for err in e.errors(include_input=False))
        # `from None`: the original error carries the input values.
        raise ConfigurationError(f"Invalid configuration: {problems}") from None

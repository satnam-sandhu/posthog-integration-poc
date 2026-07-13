from functools import lru_cache
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hardcoded OAuth request params (not env). Change in code when product needs differ.
# Keep project:read so connect can sync phc_ keys; query/insight for future API fetch.
OAUTH_SCOPES = (
    "openid profile email user:read organization:read "
    "project:read query:read insight:read"
)
OAUTH_REQUIRED_ACCESS_LEVEL: str | None = "organization"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_base_url: str = "http://127.0.0.1:8000"
    token_encryption_key: str
    oauth_client_id: str | None = None
    oauth_issuer: str = "https://oauth.posthog.com"
    # Only for local DX. Never enable on a public production host.
    allow_localhost_redirects: bool = False
    # Helix ticket: PM never sees keys. Enable only for local debugging.
    allow_debug_reveal_keys: bool = False
    database_path: str = "./data/poc.db"
    default_tenant_id: str = "tenant_demo"
    default_tenant_name: str = "Demo Tenant"
    oauth_state_ttl_seconds: int = 600
    http_timeout_seconds: float = 30.0

    @field_validator("token_encryption_key")
    @classmethod
    def validate_fernet_key(cls, value: str) -> str:
        key = value.strip()
        if not key or key.startswith("replace-with-"):
            raise ValueError(
                "TOKEN_ENCRYPTION_KEY missing/placeholder. Generate with: "
                'uv run python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"'
            )
        try:
            Fernet(key.encode("utf-8"))
        except (InvalidToken, ValueError, TypeError) as exc:
            raise ValueError(
                "TOKEN_ENCRYPTION_KEY must be a valid Fernet key "
                "(url-safe base64, 32 bytes when decoded)"
            ) from exc
        return key

    @property
    def client_id(self) -> str:
        if self.oauth_client_id:
            return self.oauth_client_id.rstrip("/")
        return f"{self.app_base_url.rstrip('/')}/oauth-client"

    @property
    def redirect_uri(self) -> str:
        return f"{self.app_base_url.rstrip('/')}/oauth/callback"

    @property
    def authorize_url(self) -> str:
        return f"{self.oauth_issuer.rstrip('/')}/oauth/authorize/"

    @property
    def token_url(self) -> str:
        return f"{self.oauth_issuer.rstrip('/')}/oauth/token/"

    @property
    def userinfo_url(self) -> str:
        return f"{self.oauth_issuer.rstrip('/')}/oauth/userinfo/"

    @property
    def is_loopback_base_url(self) -> bool:
        host = (urlparse(self.app_base_url).hostname or "").lower()
        return host in {"127.0.0.1", "localhost", "::1"}


@lru_cache
def get_settings() -> Settings:
    return Settings()

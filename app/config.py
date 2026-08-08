from functools import lru_cache
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hardcoded OAuth request params (not env). Change in code when product needs differ.
# Full PostHog scopes_supported snapshot (read + write). Prefer get_oauth_scopes() which
# refreshes from https://oauth.posthog.com/.well-known/oauth-authorization-server so
# newly added resources are not left behind.
OAUTH_SCOPE_LIST: tuple[str, ...] = (
    "openid",
    "profile",
    "email",
    "action:read",
    "action:write",
    "access_control:read",
    "access_control:write",
    "account:read",
    "account:write",
    "activity_log:read",
    "activity_log:write",
    "alert:read",
    "alert:write",
    "annotation:read",
    "annotation:write",
    "approvals:read",
    "approvals:write",
    "batch_export:read",
    "batch_export:write",
    "batch_import:read",
    "batch_import:write",
    "business_knowledge:read",
    "business_knowledge:write",
    "canvas:read",
    "canvas:write",
    "cohort:read",
    "cohort:write",
    "comment:read",
    "comment:write",
    "conversation:read",
    "conversation:write",
    "customer_analytics:read",
    "customer_analytics:write",
    "customer_journey:read",
    "customer_journey:write",
    "customer_profile_config:read",
    "customer_profile_config:write",
    "data_catalog:read",
    "data_catalog:write",
    "data_catalog_approval:read",
    "data_catalog_approval:write",
    "dashboard:read",
    "dashboard:write",
    "event_filter:read",
    "event_filter:write",
    "dashboard_template:read",
    "dashboard_template:write",
    "dataset:read",
    "dataset:write",
    "early_access_feature:read",
    "early_access_feature:write",
    "endpoint:read",
    "endpoint:write",
    "engineering_analytics:read",
    "engineering_analytics:write",
    "error_tracking:read",
    "error_tracking:write",
    "evaluation:read",
    "evaluation:write",
    "element:read",
    "element:write",
    "event_definition:read",
    "event_definition:write",
    "experiment:read",
    "experiment:write",
    "experiment_holdout:read",
    "experiment_holdout:write",
    "experiment_saved_metric:read",
    "experiment_saved_metric:write",
    "export:read",
    "export:write",
    "external_data_schema:read",
    "external_data_schema:write",
    "external_data_source:read",
    "external_data_source:write",
    "feature_flag:read",
    "feature_flag:write",
    "file_system:read",
    "file_system:write",
    "file_system_shortcut:read",
    "file_system_shortcut:write",
    "group:read",
    "group:write",
    "health_issue:read",
    "health_issue:write",
    "heatmap:read",
    "heatmap:write",
    "hog_flow:read",
    "hog_flow:write",
    "hog_function:read",
    "hog_function:write",
    "ingestion_warning:read",
    "ingestion_warning:write",
    "insight:read",
    "insight:write",
    "insight_variable:read",
    "insight_variable:write",
    "integration:read",
    "integration:write",
    "legal_document:read",
    "legal_document:write",
    "link:read",
    "link:write",
    "live_debugger:read",
    "live_debugger:write",
    "llm_analytics:read",
    "llm_analytics:write",
    "ai_observability_clusters:read",
    "ai_observability_clusters:write",
    "llm_playground:read",
    "llm_playground:write",
    "llm_prompt:read",
    "llm_prompt:write",
    "llm_provider_key:read",
    "llm_provider_key:write",
    "llm_skill:read",
    "llm_skill:write",
    "logs:read",
    "logs:write",
    "loop:read",
    "loop:write",
    "marketing_analytics:read",
    "marketing_analytics:write",
    "mcp_analytics:read",
    "mcp_analytics:write",
    "metrics:read",
    "metrics:write",
    "notebook:read",
    "notebook:write",
    "organization:read",
    "organization:write",
    "organization_integration:read",
    "organization_integration:write",
    "organization_member:read",
    "organization_member:write",
    "person:read",
    "person:write",
    "plugin:read",
    "plugin:write",
    "product_enablement:read",
    "product_enablement:write",
    "product_tour:read",
    "product_tour:write",
    "project:read",
    "project:write",
    "property_definition:read",
    "property_definition:write",
    "query:read",
    "query:write",
    "replay_scanner:read",
    "replay_scanner:write",
    "review_hog:read",
    "review_hog:write",
    "revenue_analytics:read",
    "revenue_analytics:write",
    "session_recording:read",
    "session_recording:write",
    "session_recording_playlist:read",
    "session_recording_playlist:write",
    "sharing_configuration:read",
    "sharing_configuration:write",
    "signal_scout:read",
    "signal_scout:write",
    "stamphog:read",
    "stamphog:write",
    "streamlit_app:read",
    "streamlit_app:write",
    "subscription:read",
    "subscription:write",
    "survey:read",
    "survey:write",
    "tagger:read",
    "tagger:write",
    "ticket:read",
    "ticket:write",
    "task:read",
    "task:write",
    "toolbar:read",
    "toolbar:write",
    "tracing:read",
    "tracing:write",
    "field_note:read",
    "field_note:write",
    "uploaded_media:read",
    "uploaded_media:write",
    "usage_metric:read",
    "usage_metric:write",
    "user:read",
    "user:write",
    "user_interview:read",
    "user_interview:write",
    "vision_action:read",
    "vision_action:write",
    "visual_review:read",
    "visual_review:write",
    "warehouse_objects:read",
    "warehouse_objects:write",
    "warehouse_table:read",
    "warehouse_table:write",
    "warehouse_view:read",
    "warehouse_view:write",
    "web_analytics:read",
    "web_analytics:write",
    "webhook:read",
    "webhook:write",
)
OAUTH_SCOPES = " ".join(OAUTH_SCOPE_LIST)
OAUTH_REQUIRED_ACCESS_LEVEL: str | None = "organization"


@lru_cache
def get_oauth_scopes() -> str:
    """Return every scope PostHog currently advertises (read + write).

    Pulls live ``scopes_supported`` from OAuth metadata so newly added resources
    are included automatically. Falls back to the snapshot in ``OAUTH_SCOPES``.
    """
    try:
        import httpx

        response = httpx.get(
            "https://oauth.posthog.com/.well-known/oauth-authorization-server",
            timeout=10.0,
            headers={"Accept": "application/json"},
        )
        response.raise_for_status()
        scopes = response.json().get("scopes_supported") or []
        if isinstance(scopes, list) and scopes:
            return " ".join(str(s) for s in scopes)
    except Exception:
        pass
    return OAUTH_SCOPES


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

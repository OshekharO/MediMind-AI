"""Backend configuration, loaded from environment variables only.

Secrets (Supabase service role key, database URL) are read here on the
server and nowhere else. They are never returned by any API response and
must never be copied into frontend code or VITE_-prefixed variables.
"""

from functools import lru_cache
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Accept .env at the repository root (documented) or in backend/
        # (where uvicorn --app-dir backend operators often put it),
        # depending on the working directory the server starts from.
        # Real environment variables always take precedence over files.
        env_file=(".env", "backend/.env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_service_role_key: str | None = None
    database_url: str | None = None
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- Phase 4.7 admin auth (custom server-side sessions; no JWT) ---
    # Session cookie defaults: Secure derives from production when unset;
    # SameSite=lax suits same-site deployments, cross-site prod (Cloudflare
    # Pages -> Render) sets ADMIN_COOKIE_SAMESITE=none (requires Secure).
    admin_cookie_name: str = "mm_admin_session"
    admin_cookie_secure: bool | None = None
    admin_cookie_samesite: str = "lax"
    admin_session_idle_minutes: int = 30
    admin_session_absolute_hours: int = 12
    admin_login_max_failures: int = 5
    admin_login_window_minutes: int = 15
    admin_invitation_ttl_hours: int = 48
    admin_password_reset_ttl_hours: int = 2

    # --- Phase 4.9/4.9.1 evidence artifact storage ---
    # artifact_store: "local" (disposable/dev test double) or "supabase"
    # (private Supabase Storage bucket, service-role client server-side
    # only — reuses SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY above).
    # Production refuses the local store.
    artifact_store: str = "local"
    artifact_local_root: str = ""
    artifact_supabase_bucket: str = "medimind-evidence"
    artifact_max_bytes: int = 25 * 1024 * 1024

    # --- Gemini LLM provider (Phase 4.53; disabled by default) ---
    # Backend-only conversational layer. The deterministic safety engine
    # and verified retrieval stay authoritative; Gemini never replaces
    # them. The API key is read server-side only and must never reach
    # frontend code, logs, or responses. Missing key/model simply keeps
    # the LLM off; unrelated services keep running.
    llm_provider: str = ""
    llm_enabled: bool = False
    gemini_api_key: str | None = None
    gemini_model: str = ""
    gemini_timeout_seconds: float = 30.0
    gemini_max_output_tokens: int = 1024
    gemini_temperature: float = 0.2

    @property
    def cookie_secure(self) -> bool:
        if self.admin_cookie_secure is not None:
            return bool(self.admin_cookie_secure)
        return self.is_production

    @property
    def cookie_samesite(self) -> str:
        return self.admin_cookie_samesite.strip().lower()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def supabase_configured(self) -> bool:
        """True when server-side Supabase credentials are present."""
        return bool(self.supabase_url and self.supabase_service_role_key)

    @property
    def database_configured(self) -> bool:
        return bool(self.database_url or self.supabase_configured)

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    def require_production_config(self) -> None:
        """Fail fast in production when required configuration is absent.

        Development keeps the deliberate degraded-without-database
        behaviour (honest not_configured health, fail-closed retrieval).
        Production must not silently start in that state: a deploy
        missing its Supabase pair, or still pointing CORS at localhost,
        is a misconfiguration, not a degraded mode. The error names
        variables only, never values.
        """
        if not self.is_production:
            return
        missing: list[str] = []
        if not self.supabase_url:
            missing.append("SUPABASE_URL")
        if not self.supabase_service_role_key:
            missing.append("SUPABASE_SERVICE_ROLE_KEY")
        local_hosts = {"localhost", "127.0.0.1", "::1"}
        origins = self.cors_origin_list
        if (
            not origins
            or "*" in origins
            or any(
                (urlparse(origin).hostname or "") in local_hosts for origin in origins
            )
        ):
            missing.append(
                "CORS_ORIGINS (exact deployed frontend origin, no localhost or *)"
            )
        # Phase 4.7: admin sessions need a secure cookie in production, and
        # SameSite=None (cross-site Cloudflare->Render) is only lawful with
        # Secure. DATABASE_URL is required for the admin service to exist
        # at all (its endpoints fail closed with 503 without it).
        if not self.database_url:
            missing.append("DATABASE_URL (required for admin auth service)")
        if not self.cookie_secure:
            missing.append("ADMIN_COOKIE_SECURE (must be true in production)")
        if self.cookie_samesite not in {"lax", "strict", "none"}:
            missing.append("ADMIN_COOKIE_SAMESITE (must be lax, strict or none)")
        elif self.cookie_samesite == "none" and not self.cookie_secure:
            missing.append("ADMIN_COOKIE_SECURE (required when SameSite=none)")
        # Phase 4.9: production evidence must live in durable private object
        # storage. The local filesystem store is a dev/test double only.
        if self.artifact_store.strip().lower() != "supabase":
            missing.append("ARTIFACT_STORE=supabase (local store is not durable in production)")
        elif not self.artifact_supabase_bucket:
            missing.append("ARTIFACT_SUPABASE_BUCKET (private evidence bucket)")
        if missing:
            raise RuntimeError(
                "Missing required production configuration: " + ", ".join(missing)
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()

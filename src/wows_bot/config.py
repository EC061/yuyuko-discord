"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Realm = Literal["na", "eu", "asia"]
Language = Literal["zh", "en"]
CurrencyCode = Literal["USD", "EUR", "CNY", "JPY"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
RegistrationMode = Literal["guild_or_invite", "open"]

SUPPORTED_REALMS: tuple[Realm, ...] = ("na", "eu", "asia")
SUPPORTED_CURRENCIES: tuple[CurrencyCode, ...] = ("USD", "EUR", "CNY", "JPY")
REALM_ALIASES: dict[str, Realm] = {
    "na": "na",
    "us": "na",
    "美服": "na",
    "北美": "na",
    "eu": "eu",
    "欧服": "eu",
    "欧洲": "eu",
    "asia": "asia",
    "sea": "asia",
    "亚服": "asia",
    "亚洲": "asia",
}

WG_API_BASES: dict[Realm, str] = {
    "na": "https://api.worldofwarships.com/wows",
    "eu": "https://api.worldofwarships.eu/wows",
    "asia": "https://api.worldofwarships.asia/wows",
}

WG_AUTH_BASES: dict[Realm, str] = {
    "na": "https://api.worldoftanks.com/wot/auth",
    "eu": "https://api.worldoftanks.eu/wot/auth",
    "asia": "https://api.worldoftanks.asia/wot/auth",
}

WG_OPENID_HOSTS: dict[Realm, str] = {
    "na": "na.wargaming.net",
    "eu": "eu.wargaming.net",
    "asia": "asia.wargaming.net",
}

WG_VORTEX_BASES: dict[Realm, str] = {
    "na": "https://vortex.worldofwarships.com/api",
    "eu": "https://vortex.worldofwarships.eu/api",
    "asia": "https://vortex.worldofwarships.asia/api",
}

WG_CLAN_PORTAL_BASES: dict[Realm, str] = {
    "na": "https://clans.worldofwarships.com/api",
    "eu": "https://clans.worldofwarships.eu/api",
    "asia": "https://clans.worldofwarships.asia/api",
}

WG_GLOSS_ICON_BASE = "https://wows-gloss-icons.wgcdn.co/icons/"

ALLOWED_WG_ICON_SUFFIXES: tuple[str, ...] = (
    ".wgcdn.co",
    ".gcdn.co",
    ".worldofwarships.com",
    ".worldofwarships.eu",
    ".worldofwarships.asia",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Discord Bot (native Discord API v10)
    discord_enabled: bool = True
    workers_enabled: bool = True
    discord_bot_token: str = ""
    default_guild_id: str | None = None
    default_auto_post_channel_id: str | None = None
    restrict_to_bound_channel: bool = True
    admin_user_ids: str = ""

    # Embedded Desktop Client HTTP/WS API
    api_enabled: bool = False
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    api_public_url: str = "http://127.0.0.1:8080"
    api_cors_origins: str = "tauri://localhost,http://tauri.localhost,http://localhost:1420,http://127.0.0.1:1420"
    api_forwarded_allow_ips: str = "127.0.0.1,172.16.0.0/12"

    # Auth & JWT / Refresh Tokens
    jwt_secret: str = ""
    jwt_kid: str = "v1"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 30
    registration_mode: RegistrationMode = "guild_or_invite"
    radar_quota_per_hour: int = 30
    render_api_cooldown_seconds: float = 5.0

    # Discord OAuth2 (server-side secret exchange for desktop client)
    discord_oauth_client_id: str = ""
    discord_oauth_client_secret: str = ""
    discord_oauth_redirect_uri: str = ""

    # SMTP (email verification & password reset)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = False
    smtp_starttls: bool = True

    # Wargaming Developer API (NA / EU / ASIA)
    wg_application_id: str = ""

    # Wargaming OpenID Private Port Auth (Permanent server-side keep-alive)
    wg_openid_enabled: bool = False
    wg_token_keys: str = ""
    wg_auth_origin: Literal["prod", "staging"] = "prod"
    wg_auth_maintenance_enabled: bool | None = None
    wg_auth_token_ttl_days: int = Field(default=14, ge=1, le=14)
    wg_auth_logout_callback_token: bool = False
    wg_port_cache_seconds: int = Field(default=300, ge=30, le=86400)
    wg_auth_redirect_base: str = ""

    # Bot defaults
    command_prefix: str = "wws"
    default_language: Language = "zh"
    default_realm: Realm = "na"
    command_cooldown_seconds: float = 3.0

    # Storage & Honker Queue (SQLite WAL)
    data_dir: Path = Field(default=Path("/data"))
    db_path: Path | None = None
    honker_watch_interval_ms: int = 25
    compact_history: bool = False

    # Polling & Division Coalescing
    poll_interval_seconds: int = 60
    squad_recheck_delay_seconds: int = 12
    squad_finalize_delay_seconds: int = 90
    squad_time_tolerance_seconds: int = 20

    # Playwright Rendering
    render_concurrency: int = 2
    render_image_format: Literal["png", "jpeg"] = "png"
    render_timeout_seconds: float = 30.0

    # Optional tokenless public data sources
    enable_yuyuko_ship_rank: bool = True
    yuyuko_api_base: str = "https://v3-api.wows.shinoaki.com"
    wows_numbers_pr_url: str = "https://api.wows-numbers.com/personal/rating/expected/json/"

    # Post-Game LLM Summary (OpenAI-compatible / LiteLLM -> local Qwen 3.8 Flash)
    llm_summary_enabled: bool = False
    llm_base_url: str = "https://llm.edwardcheng.net/v1"
    llm_api_key: str = ""
    llm_model: str = "qwen3.8-flash-next"
    llm_timeout_seconds: float = Field(default=180.0, ge=5.0, le=300.0)
    llm_job_max_age_seconds: int = Field(default=300, ge=30, le=3600)
    # Wall-clock budget of one queued AI review (queue wait + transient retries + LLM call). Keep the
    # desktop client's pending-poll window (PostGameSpotlight MAX_POLL_ATTEMPTS) at least this long.
    llm_job_deadline_seconds: int = Field(default=600, ge=120, le=3600)
    llm_max_concurrency: int = Field(default=1, ge=1, le=8)
    llm_temperature: float = Field(default=0.6, ge=0.0, le=1.5)
    # Thinking budget sent as `reasoning_effort` ("default" omits it). Reasoning tokens count against
    # llm_max_tokens, so keep the cap well above the ~200-token JSON when thinking is on.
    llm_reasoning_effort: Literal["default", "none", "low", "medium", "high"] = "low"
    llm_max_tokens: int = Field(default=4096, ge=256, le=8192)
    llm_auto_generate_self: bool = True
    llm_discord_blurb_enabled: bool = False

    log_level: LogLevel = "INFO"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, v: object) -> object:
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("default_guild_id", "default_auto_post_channel_id", "wg_auth_maintenance_enabled", mode="before")
    @classmethod
    def _empty_to_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @property
    def resolved_wg_auth_maintenance_enabled(self) -> bool:
        if self.wg_auth_maintenance_enabled is not None:
            return bool(self.wg_auth_maintenance_enabled)
        return self.wg_auth_origin == "prod" and self.workers_enabled

    @property
    def admin_user_id_set(self) -> set[str]:
        return {part.strip() for part in self.admin_user_ids.split(",") if part.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [part.strip() for part in self.api_cors_origins.split(",") if part.strip()]

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host.strip() and self.smtp_from.strip())

    @property
    def discord_oauth_configured(self) -> bool:
        return bool(self.discord_oauth_client_id.strip() and self.discord_oauth_client_secret.strip())

    @property
    def resolved_discord_redirect_uri(self) -> str:
        if self.discord_oauth_redirect_uri.strip():
            return self.discord_oauth_redirect_uri.strip()
        return f"{self.api_public_url.rstrip('/')}/api/v1/auth/discord/callback"

    @property
    def resolved_wg_redirect_base(self) -> str:
        base = self.wg_auth_redirect_base.strip() or self.api_public_url.strip()
        return base.rstrip("/")

    @property
    def wg_application_id_hash(self) -> str:
        raw = self.wg_application_id.strip()
        if not raw:
            return ""
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    @property
    def image_file_ext(self) -> str:
        return "jpg" if self.render_image_format == "jpeg" else "png"

    @property
    def resolved_db_path(self) -> Path:
        if self.db_path is not None:
            return self.db_path
        return self.data_dir / "wows_bot.db"

    @property
    def project_root(self) -> Path:
        return Path(__file__).resolve().parents[2]

    @property
    def locales_dir(self) -> Path:
        return self.project_root / "locales"

    @property
    def templates_dir(self) -> Path:
        return self.project_root / "templates"


def normalize_realm(raw: str) -> Realm | None:
    return REALM_ALIASES.get(raw.strip().lower())

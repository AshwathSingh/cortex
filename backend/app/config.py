from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo-root .env, so settings load the same regardless of the working directory.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "cortexgraph"

    # Optional server-side token; raises the GitHub rate limit. Never accepted from
    # requests or returned in responses. Replaced by per-user OAuth tokens (US-1).
    github_token: str | None = None

    # GitHub OAuth app (US-1). The app's registered callback URL must equal
    # github_oauth_redirect_uri exactly. It points at the frontend callback page,
    # which relays code + state to POST /api/auth/github/callback, so a failed
    # sign-in is a 401 the page can show rather than a bare JSON error.
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    github_oauth_redirect_uri: str = "http://localhost:3000/auth/github/callback"
    github_oauth_scope: str = "read:user user:email"
    # Fernet key that encrypts OAuth tokens at rest. Generate one with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Validated at startup (app.security.validate_encryption_keys), not here: a
    # pydantic error would echo the raw key into the log.
    token_encryption_key: SecretStr | None = None
    # Comma-separated keys that may still decrypt but never encrypt. Put the old
    # key here when rotating, run scripts.rotate_token_key, then remove it.
    token_encryption_previous_keys: SecretStr | None = None
    # Per client IP, per endpoint, on the public /api/auth/github/* routes.
    oauth_rate_limit_per_minute: int = 20

    # Assistant requests can invoke a paid, remote model once a provider is
    # configured. Bound both request frequency and provider latency at the API.
    assistant_rate_limit_per_minute: int = Field(default=20, gt=0, le=600)
    assistant_timeout_seconds: float = Field(default=30, gt=0, le=120)
    assistant_provider: Literal["placeholder", "ollama"] = "placeholder"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = Field(default="qwen3.5:4b-mlx", min_length=1, max_length=200)

    @field_validator("ollama_base_url")
    @classmethod
    def validate_ollama_url(cls, value: str) -> str:
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("Ollama URL must be an HTTP(S) base URL without credentials, query, or fragment")
        return value.rstrip("/")

    @field_validator("ollama_model")
    @classmethod
    def validate_ollama_model(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Ollama model must not be blank")
        return value.strip()


    # Slack app (US-08, T-8.2). A workspace member with sources.write installs
    # Cortex into their Slack team; the exchange returns a bot token scoped to
    # that team, which is stored encrypted per workspace. The registered
    # redirect URL must equal slack_oauth_redirect_uri exactly.
    slack_client_id: str | None = None
    slack_client_secret: SecretStr | None = None
    slack_oauth_redirect_uri: str = "http://localhost:3000/sources/slack/callback"
    # Bot scopes. The history pair is what lets Cortex read messages at all; the
    # read pair lists the channels to choose from; users:read resolves authors to
    # names instead of raw Uxxxx ids.
    slack_oauth_scope: str = (
        "channels:read,channels:history,groups:read,groups:history,users:read"
    )

    # Discord app (US-08, T-8.3). Unlike Slack and GitHub this is not a user
    # token flow: Discord's HTTP API will not return channel history for a user
    # token, so reads use the application's own bot token and the install flow
    # exists only to add that bot to a guild and learn which guild it is.
    discord_client_id: str | None = None
    discord_client_secret: SecretStr | None = None
    discord_oauth_redirect_uri: str = "http://localhost:3000/sources/discord/callback"
    discord_bot_token: SecretStr | None = None
    # View Channels (1024) + Read Message History (65536). Requested in the
    # invite URL so an owner can see exactly what the bot may do before adding it.
    discord_bot_permissions: str = "66560"

    # Jev AI (TypeSafe System One), the decision model behind the Connection
    # Agent (US-23). One shared client (app.jev) reads these. The key is never
    # logged or returned; with no key the agent is simply not started.
    jev_api_key: SecretStr | None = None
    jev_base_url: str = "https://api.typesafe.ai"
    # Pinned, not the ``jev-latest`` alias: thresholds are tuned per version, and
    # an alias moving would shift every confidence silently.
    jev_model: str = "jev-1.14.0"
    jev_timeout_ms: int = Field(default=20_000, gt=0)
    jev_max_retries: int = Field(default=3, ge=0, le=10)

    # Jira Cloud: scheduled sync; 0 disables the scheduler.
    jira_sync_interval_minutes: int = Field(default=15, ge=0, le=1440)

    # Connection Agent routing (US-23). > threshold: active edge; between the
    # floor and the threshold: pending_review; below the floor: discarded. The
    # scores are estimates, not verification; auto-added edges remain inferred.
    connection_agent_confidence_threshold: float = Field(default=0.8, ge=0, le=1)
    connection_agent_review_floor: float = Field(default=0.4, ge=0, le=1)
    # Candidate pairs sent to Jev per artifact: the cost knob.
    connection_agent_max_candidates: int = Field(default=10, ge=1, le=100)
    connection_agent_max_pairs_per_run: int = Field(default=100, ge=1, le=10_000)

    # Contradiction check (US-30), on the same Jev client as the Connection
    # Agent. A pair is raised as contradicting only when Jev thinks the two are
    # about the same subject (the floor) *and* that they cannot both hold (the
    # threshold); both are inclusive. Raising the threshold trades missed
    # contradictions for fewer false alarms, and a review queue full of false
    # alarms stops being read.
    contradiction_confidence_threshold: float = Field(default=0.7, ge=0, le=1)
    contradiction_subject_floor: float = Field(default=0.6, ge=0, le=1)
    # Candidate pairs per artifact, and pairs per explicit run: the cost knobs.
    contradiction_max_candidates: int = Field(default=5, ge=1, le=100)
    contradiction_max_pairs_per_run: int = Field(default=100, ge=1, le=10_000)

    # US-33: immediate workspace email for newly detected high-severity
    # contradictions. SMTP_HOST left blank disables delivery.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, gt=0, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str | None = None
    smtp_starttls: bool = True
    cortex_base_url: str = "http://localhost:3000"

    @model_validator(mode="after")
    def validate_connection_limits(self):
        if self.connection_agent_max_pairs_per_run < self.connection_agent_max_candidates:
            raise ValueError("Connection run limit must cover at least one artifact's candidate limit")
        if self.connection_agent_review_floor > self.connection_agent_confidence_threshold:
            raise ValueError("Connection review floor must not exceed the auto-add threshold")
        if self.contradiction_max_pairs_per_run < self.contradiction_max_candidates:
            raise ValueError("Contradiction run limit must cover at least one artifact's candidate limit")
        return self

    # Postgres holds users, workspaces and membership (US-41). The graph DB holds
    # nodes/edges/evidence; who may see a workspace is a relational question.
    database_url: str = "postgresql+psycopg://cortex:cortex@localhost:5432/cortex"
    session_cookie_name: str = "cortex_session"
    session_ttl_days: int = 30
    secure_cookies: bool = False
    # How long a workspace invite stays redeemable (US-03).
    invite_ttl_days: int = Field(default=7, ge=1)

    @field_validator(
        "github_client_secret",
        "token_encryption_key",
        "token_encryption_previous_keys",
        "slack_client_secret",
        "discord_client_secret",
        "discord_bot_token",
        "jev_api_key",
        "smtp_password",
        mode="before",
    )
    @classmethod
    def _blank_secret_is_unset(cls, v):
        # `.env.example` ships `TOKEN_ENCRYPTION_KEY=`; treat that as not configured.
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("database_url")
    @classmethod
    def _pin_psycopg_driver(cls, v: str) -> str:
        """Force the psycopg (v3) driver onto a bare ``postgresql://`` URL.

        ``.env.example`` ships ``DATABASE_URL=postgresql://...``, and SQLAlchemy
        reads a driver-less URL as psycopg2, which this project does not install.
        Rewriting here means nobody has to edit their existing .env.
        """
        if v.startswith("postgresql://"):
            return v.replace("postgresql://", "postgresql+psycopg://", 1)
        return v

    @property
    def token_encryption_previous_key_list(self) -> list[str]:
        if self.token_encryption_previous_keys is None:
            return []
        raw = self.token_encryption_previous_keys.get_secret_value()
        return [key.strip() for key in raw.split(",") if key.strip()]

    @property
    def connection_agent_enabled(self) -> bool:
        return bool(self.jev_api_key)

    @property
    def github_oauth_configured(self) -> bool:
        return bool(
            self.github_client_id
            and self.github_client_secret
            and self.token_encryption_key
        )

    @property
    def slack_configured(self) -> bool:
        # token_encryption_key included because the exchange returns a bot token
        # there would be nowhere safe to put: the column encrypts on write.
        return bool(
            self.slack_client_id
            and self.slack_client_secret
            and self.token_encryption_key
        )

    @property
    def discord_configured(self) -> bool:
        # No encryption key needed: the bot token lives in config, not in a row.
        return bool(
            self.discord_client_id
            and self.discord_client_secret
            and self.discord_bot_token
        )


settings = Settings()

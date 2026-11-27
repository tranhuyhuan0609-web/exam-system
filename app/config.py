import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# OpenAI-compatible providers with a free tier (or free credits): AI_PROVIDERS=<name> and <NAME>_API_KEY are enough.
# Model names change often: the defaults are a starting point; `python -m app.ai.check` lists what a key can use,
# and <NAME>_MODELS / <NAME>_VISION_MODELS override them. A model a provider no longer serves is skipped.
PRESETS: dict[str, dict[str, str]] = {
    # Free "Experiment" plan: small/medium are often rate limited, ministral-8b answers (MISTRAL_VISION_MODELS:
    # e.g. pixtral-12b-latest reads images; off by default, free readers misread scans)
    "mistral": {"base_url": "https://api.mistral.ai/v1", "models": "mistral-small-latest,mistral-medium-latest"},
    "cerebras": {"base_url": "https://api.cerebras.ai/v1", "models": "gpt-oss-120b,qwen-3.8-27b"},
    "sambanova": {"base_url": "https://api.sambanova.ai/v1", "models": "Meta-Llama-3.3-70B-Instruct"},
    "nvidia": {"base_url": "https://integrate.api.nvidia.com/v1", "models": "openai/gpt-oss-120b"},
    "cohere": {"base_url": "https://api.cohere.ai/compatibility/v1", "models": "command-a-03-2025"},
    "huggingface": {"base_url": "https://router.huggingface.co/v1", "models": "openai/gpt-oss-120b"},
    "cloudflare": {
        "base_url": "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1",  # CLOUDFLARE_ACCOUNT_ID
        "models": "@cf/openai/gpt-oss-120b",
    },
    "azure": {"auth": "api-key"},  # AZURE_BASE_URL=https://<resource>.openai.azure.com/openai/v1
}


@dataclass
class ProviderConfig:
    """An OpenAI-compatible chat API declared in .env (AI_PROVIDERS)."""

    name: str
    base_url: str
    api_key: str
    models: list[str] = field(default_factory=list)
    vision_models: list[str] = field(default_factory=list)
    auth: str = "bearer"  # "api-key" (Azure) or "bearer"

    @property
    def headers(self) -> dict[str, str]:
        if self.auth == "api-key":
            return {"api-key": self.api_key, "Content-Type": "application/json"}
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}


class Settings(BaseSettings):
    # extra="allow": the variables of the providers listed in AI_PROVIDERS (AZURE_API_KEY …) are read too
    model_config = SettingsConfigDict(env_file=".env", extra="allow")

    app_env: str = "dev"
    database_url: str = "postgresql+asyncpg://exam:exam@localhost:5432/exam"
    # True when DATABASE_URL points at PgBouncer in transaction mode: no client-side pool, no cached
    # prepared statements (a statement prepared on one server connection is unknown on the next).
    db_pgbouncer: bool = False
    # Password of the runtime login `ulp_api` (member of the least-privilege roles), created next to the
    # migrations by `python -m app.platform.runtime_login`. Empty: the login is not managed.
    runtime_db_password: str = ""

    # V11.3 infrastructure (docker-compose services of the same names).
    redis_url: str = "redis://localhost:6379/0"  # public-paper cache and broker only, never a source of truth
    # Where the sign-in failure counters live: "memory" (one process, dev/test) or "redis" (shared by every API worker,
    # uses redis_url; if Redis is unreachable each worker falls back to its own memory counters, never fails open).
    login_throttle_backend: str = "memory"
    # Addresses/CIDRs of the proxies in front of the API (e.g. the Next.js server: "127.0.0.1,::1"). Only a request
    # whose TCP peer is one of them may name the client through X-Forwarded-For. Empty: the header is never believed.
    trusted_proxies: str = ""
    # Redpanda/Kafka (question pipeline: outbox relay -> h2edu.questions.*.v1 -> gatekeeper). Empty: Kafka is off.
    kafka_bootstrap_servers: str = ""
    gatekeeper_actor_id: str = ""  # user id recorded as approver of questions the gatekeeper publishes
    vault_addr: str = "http://localhost:8200"  # Vault Transit: per-user keys for crypto-shredding
    vault_token: str = ""
    vault_transit_mount: str = "transit"
    # Where the per-user keys of PII encryption live: "memory" (lost on restart: dev/test only), "env" (a fixed
    # master key in PII_MASTER_KEY, base64 of >= 32 random bytes: pilot, no shredding of backups) or "vault" (Transit).
    key_service_backend: str = "memory"
    pii_master_key: str = ""
    clamav_host: str = "localhost"  # clamd: uploads are scanned before they are accepted
    clamav_port: int = 3310
    # "clamd" (default; the only mode allowed outside dev/test): every finalized upload is streamed to clamd and a
    # daemon that cannot answer refuses the upload (503 VIRUS_SCAN_UNAVAILABLE). "disabled": dev/test without clamd,
    # uploads are accepted unscanned and each skipped scan is logged (app/platform/virus_scan.py).
    clamav_mode: str = "clamd"
    # API edge (app/platform/edge.py). Request limit backend: "off", "memory" (one worker) or "redis" (shared by every
    # worker, falls back to the worker's memory if Redis is down, never fail-open). Empty: "off" in dev/test, "redis"
    # elsewhere. Counted per bearer token (an exam room behind one NAT is not one client), else per client address.
    edge_rate_limit_backend: str = ""
    edge_rate_limit_anonymous_per_minute: int = 300
    edge_rate_limit_authenticated_per_minute: int = 1200
    security_headers_enabled: bool = True
    # Locked paper structures (C05 paper cache, app/modules/delivery/internal/paper_cache.py): "off", "memory" or
    # "redis" (shared, falls back to process memory). Empty: memory in dev/test, redis elsewhere. Answer-free only.
    paper_cache_backend: str = ""
    paper_cache_ttl_seconds: int = 900
    # C07 co-grading lease (app/modules/grading/internal/co_grading.py): "memory" or "redis" (shared, falls back to
    # process memory). Empty: memory in dev/test, redis elsewhere. Advisory only: the grade CAS is the real guard.
    grading_lease_backend: str = ""
    # Browser origins allowed to call the API cross-origin (comma-separated, e.g. "https://app.example.edu.vn").
    # Empty (default): no CORS middleware at all; the Next.js server proxies /api/v1 same-origin. Outside dev/test a
    # wildcard "*" or a plain http:// origin stops the start-up.
    cors_allowed_origins: str = ""
    # Bearer token Prometheus sends to GET /metrics. Outside dev/test it is mandatory (>= 32 characters): without it
    # the start-up stops, so the endpoint is never left open. In dev/test empty means /metrics answers without a token.
    metrics_token: str = ""
    secret_key: str = "change-me"
    # Pepper of the e-mail blind indexes (F04). Empty: derived from secret_key, so existing indexes keep
    # matching; set it to decouple login look-ups from session-secret rotation (changing it re-keys every index).
    blind_index_pepper: str = ""
    # Set to true in production (HTTPS) so the session cookie is never sent over plain HTTP.
    session_https_only: bool = False
    session_max_age_seconds: int = 7 * 24 * 3600
    access_token_ttl_seconds: int = 8 * 3600  # JWT of POST /api/v1/auth/login

    # Files: uploads, rendered pages and cropped figures.
    data_dir: str = "data"
    # "local" keeps files under <data_dir>/media; "s3" uses any S3-compatible store
    # (RustFS in docker-compose, MinIO, AWS S3, Cloudflare R2...). See app/infrastructure/storage.py.
    storage_backend: str = "local"
    s3_endpoint: str = "localhost:9000"
    s3_access_key: str = "rustfsadmin"
    s3_secret_key: str = "rustfsadmin"
    s3_bucket: str = "exam-media"
    s3_bronze_bucket: str = "bronze-raw"  # crawler originals (PDF / Word / images), private
    s3_secure: bool = False
    # Base URL browsers use to fetch public figures, e.g. https://media.example.com
    s3_public_url: str = "http://localhost:9000"

    # AI import (Gemini). Supports multiple keys for rotation (comma/semicolon/newline-separated).
    gemini_api_key: str = ""
    gemini_api_keys: str = ""
    # Questions solved / page batches read at once while importing; 0 = derived from the number of keys
    # (`app.infrastructure.ai_solver.solve_concurrency` / `read_concurrency`).
    ai_solve_concurrency: int = 0
    ai_read_concurrency: int = 0
    ai_max_inflight_requests: int = 0
    gemini_models: str = (
        "gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.5-flash"  # noqa: E501
    )
    # Reading exam pages (transcription): cheaper models first. Free quotas are per model, so several also
    # mean more free requests a day. Thinking is billed as output: little of it for transcription.
    gemini_extract_models: str = (
        "gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.5-flash"  # noqa: E501
    )
    gemini_extract_thinking: str = "0"
    # LibreOffice binary used to turn .docx (MathType, Word shapes) into PDF.
    soffice_path: str = "soffice"

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        """Safety gate: Aborts startup in production if default/insecure keys are used."""
        from app.platform.client_ip import parse_trusted_proxies

        parse_trusted_proxies(self.trusted_proxies)  # a malformed entry stops the start-up in every environment
        if self.login_throttle_backend.lower() not in ("memory", "redis"):
            raise ValueError("login_throttle_backend must be 'memory' or 'redis'")
        is_dev = self.app_env.lower() in ("dev", "development", "test", "testing")
        if self.clamav_mode.strip().lower() not in ("clamd", "disabled"):
            raise ValueError("clamav_mode must be 'clamd' or 'disabled'")
        if self.edge_rate_limit_backend.strip().lower() not in ("", "off", "memory", "redis"):
            raise ValueError("edge_rate_limit_backend must be '', 'off', 'memory' or 'redis'")
        if self.paper_cache_backend.strip().lower() not in ("", "off", "memory", "redis"):
            raise ValueError("paper_cache_backend must be '', 'off', 'memory' or 'redis'")
        if self.edge_rate_limit_anonymous_per_minute <= 0 or self.edge_rate_limit_authenticated_per_minute <= 0:
            raise ValueError("edge rate limits must be positive")
        if self.key_service_backend.strip().lower() not in ("memory", "env", "vault"):
            raise ValueError("key_service_backend must be 'memory', 'env' or 'vault'")
        if self.grading_lease_backend.strip().lower() not in ("", "memory", "redis"):
            raise ValueError("grading_lease_backend must be '', 'memory' or 'redis'")
        origins = self.cors_origin_list  # a malformed origin stops the start-up in every environment
        if not is_dev:
            # Uploads are never accepted unscanned outside dev/test (fail-closed virus scan).
            if self.clamav_mode.strip().lower() != "clamd":
                raise ValueError(
                    f"CRITICAL SECURITY CONFIGURATION: CLAMAV_MODE={self.clamav_mode} accepts uploads unscanned; "
                    f"only 'clamd' is allowed in environment '{self.app_env}'."
                )
            # 0. PII keys must outlive the process: an in-memory key service silently loses every enrolled user's data
            if self.key_service_backend.strip().lower() == "memory":
                raise ValueError(
                    f"CRITICAL SECURITY CONFIGURATION: KEY_SERVICE_BACKEND=memory loses every PII key on restart; "
                    f"use 'env' (pilot) or 'vault' in environment '{self.app_env}'."
                )
            # 1. Enforce secure secret_key
            if not self.secret_key or self.secret_key in ("change-me", "secret", "default", "changeme"):
                raise ValueError(
                    f"CRITICAL SECURITY CONFIGURATION: 'secret_key' cannot use default '{self.secret_key}' "
                    f"in environment '{self.app_env}'. Set a strong random SECRET_KEY in .env or environment."
                )
            # 2. Enforce secure S3 credentials if using S3
            if self.storage_backend == "s3" and self.s3_secret_key in ("rustfsadmin", "minioadmin", ""):
                raise ValueError(
                    f"CRITICAL SECURITY CONFIGURATION: 's3_secret_key' cannot use default '{self.s3_secret_key}' "
                    f"in environment '{self.app_env}'. Set a secure S3_SECRET_KEY in production."
                )
            # 3. Default session_https_only to True outside dev
            if not self.session_https_only:
                self.session_https_only = True
            # CORS: never a wildcard and never plain HTTP in staging / production (credentials ride on these calls).
            for origin in origins:
                if origin == "*" or not origin.startswith("https://"):
                    raise ValueError(
                        f"CRITICAL SECURITY CONFIGURATION: CORS_ALLOWED_ORIGINS entry '{origin}' is not allowed in "
                        f"environment '{self.app_env}'; list explicit https:// origins."
                    )
            # Prometheus scrape token: /metrics is never left unauthenticated outside dev/test.
            if len(self.metrics_token.strip()) < 32:
                raise ValueError(
                    f"CRITICAL SECURITY CONFIGURATION: METRICS_TOKEN must be set (>= 32 characters) in environment "
                    f"'{self.app_env}'."
                )
            # PII keys: a durable backend without its secret would fail on the first enrolment, not at start-up.
            backend = self.key_service_backend.strip().lower()
            if backend == "vault" and not self.vault_token.strip():
                raise ValueError(
                    f"CRITICAL SECURITY CONFIGURATION: KEY_SERVICE_BACKEND=vault needs VAULT_TOKEN in environment "
                    f"'{self.app_env}'."
                )
            if backend == "env" and not self.pii_master_key.strip():
                raise ValueError(
                    f"CRITICAL SECURITY CONFIGURATION: KEY_SERVICE_BACKEND=env needs PII_MASTER_KEY in environment "
                    f"'{self.app_env}'."
                )
        return self

    tessdata_dir: str = ""  # Tesseract language data (vie): enables OCR of scanned library PDFs

    crawler_configs_dir: str = "configs/sites"
    drive_configs_dir: str = "configs/drive"
    google_drive_api_key: str = ""  # Google Cloud API key restricted to the Drive API (public folders)
    # Free accounts (see app/plans.py); Pro and admins are unlimited.
    free_exams_per_day: int = 3
    free_docs_per_day: int = 3
    crawler_user_agent: str = "ExamSystemCrawler/0.1"
    gemini_embedding_model: str = "gemini-embedding-001"
    semantic_duplicate_threshold: float = 0.92  # cosine similarity at which a crawled question is a duplicate
    # Embeddings at quota (large crawls): publish with exact dedup only instead of waiting; vectors come later
    semantic_dedup_optional: bool = True
    # AI fallbacks for crawled questions when Gemini is out of quota (OpenAI-compatible APIs, free tiers).
    groq_api_key: str = ""
    groq_api_keys: str = ""
    groq_model: str = "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    openrouter_api_key: str = ""
    openrouter_model: str = ""  # text models, tried in order: ":free" ones on openrouter.ai/models
    # Models that read images (exam pages, figures), tried in order as fallback after Gemini. Off by default: in a
    # trial a free model misread a scanned question ("phần ảo" as "phần thực"). Free lists change; a model that
    # disappears is skipped. E.g. "google/gemma-4-31b-it:free,nvidia/nemotron-3.5-super-vl:free".
    openrouter_vision_models: str = ""
    openrouter_min_interval: float = 3.2  # seconds between calls: free models allow 20 a minute
    ai_providers: str = ""  # more OpenAI-compatible providers (Azure for Students …), see Settings.extra_providers
    # Save Gemini free-tier RPD for PDF/image Vision calls by trying free text providers first on text-only solves.
    ai_text_providers_first: bool = True
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Calls per provider and day (0 = no limit of ours; the provider still has its own).
    ai_daily_limits: str = "gemini:55,groq:900,openrouter:45"  # Gemini free tier: ~20/day per model

    # Telegram run-report notifications (optional; used by scheduled harvest & ops scripts).
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Questions per AI call: Groq's free tier allows ~8K tokens a minute, so its batches are small.
    ai_batch_sizes: str = "gemini:12,groq:3,openrouter:6"

    @property
    def cors_origin_list(self) -> tuple[str, ...]:
        """CORS_ALLOWED_ORIGINS, validated (no path, no credentials with '*'); raises ValueError when malformed."""
        from app.platform.http_security import SecurityConfigError, validate_cors_origins

        raw = tuple(o for o in self.cors_allowed_origins.split(",") if o.strip())
        try:
            return validate_cors_origins(raw, allow_credentials=False)
        except SecurityConfigError as exc:
            raise ValueError(f"CORS_ALLOWED_ORIGINS: {exc}") from exc

    @property
    def ai_batch_size_map(self) -> dict[str, int]:
        return self._pairs(self.ai_batch_sizes)

    @property
    def ai_daily_limit_map(self) -> dict[str, int]:
        return self._pairs(self.ai_daily_limits)

    @staticmethod
    def _pairs(value: str) -> dict[str, int]:
        out = {}
        for part in value.split(","):
            name, _, number = part.partition(":")
            if name.strip() and number.strip().isdigit():
                out[name.strip()] = int(number)
        return out

    @property
    def gemini_model_list(self) -> list[str]:
        return self._names(self.gemini_models)

    @property
    def gemini_api_key_list(self) -> list[str]:
        raw = f"{self.gemini_api_key},{self.gemini_api_keys}"
        tokens = [k.strip() for k in re.split(r"[,;\s\n]+", raw) if k.strip()]
        return list(dict.fromkeys(tokens))

    @property
    def groq_api_key_list(self) -> list[str]:
        raw = f"{self.groq_api_key},{self.groq_api_keys}"
        tokens = [k.strip() for k in re.split(r"[,;\s\n]+", raw) if k.strip()]
        return list(dict.fromkeys(tokens))

    @property
    def groq_model_list(self) -> list[str]:
        return self._names(self.groq_model)

    @property
    def openrouter_model_list(self) -> list[str]:
        return self._names(self.openrouter_model)

    @property
    def openrouter_vision_model_list(self) -> list[str]:
        return self._names(self.openrouter_vision_models)

    @property
    def extra_providers(self) -> list["ProviderConfig"]:
        """Providers ready to use: a key and at least one model."""
        return [p for p in self.declared_providers() if p.api_key and (p.models or p.vision_models)]

    def declared_providers(self) -> list["ProviderConfig"]:
        """AI_PROVIDERS=mistral,cerebras,…: any OpenAI-compatible API, declared in .env without code. For each name:
        <NAME>_API_KEY, and optionally <NAME>_BASE_URL, <NAME>_MODELS (text, tried in order), <NAME>_VISION_MODELS
        (they read images), <NAME>_AUTH (bearer, the default; api-key for Azure). Known names (PRESETS) need only the
        key; `python -m app.ai.check` lists the models a key can use. Daily budgets: AI_DAILY_LIMITS=mistral:500."""
        extra = {k.lower(): str(v) for k, v in (self.model_extra or {}).items()}
        out = []
        for name in self._names(self.ai_providers):
            preset = PRESETS.get(name.lower(), {})

            def get(key: str, name: str = name) -> str:
                variable = f"{name}_{key}"
                return os.environ.get(variable.upper()) or extra.get(variable.lower(), "")

            base_url = get("base_url") or preset.get("base_url", "")
            if "{account}" in base_url:  # Cloudflare: the account id is part of the URL
                base_url = base_url.replace("{account}", get("account_id"))
            out.append(
                ProviderConfig(
                    name=name.lower(),
                    base_url=base_url,
                    api_key=get("api_key"),
                    models=self._names(get("models") or preset.get("models", "")),
                    vision_models=self._names(get("vision_models") or preset.get("vision_models", "")),
                    auth=(get("auth") or preset.get("auth", "bearer")).lower(),
                )
            )
        return [p for p in out if p.base_url]

    @staticmethod
    def _names(value: str) -> list[str]:
        return [m.strip() for m in value.split(",") if m.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

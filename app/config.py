import os
from functools import lru_cache
from urllib.parse import urlparse

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=".env")
except ImportError:
    pass


class Settings:
    def __init__(self) -> None:
        self.app_env = os.getenv("APP_ENV", "development").strip().lower()
        if self.app_env not in {"development", "test", "production"}:
            raise RuntimeError("APP_ENV must be development, test or production.")
        self.trusted_hosts = [host.strip() for host in os.getenv("TRUSTED_HOSTS", "localhost,127.0.0.1,::1").split(",") if host.strip()]
        if self.app_env == "production" and (not self.trusted_hosts or "*" in self.trusted_hosts):
            raise RuntimeError("Production requires an explicit TRUSTED_HOSTS allowlist.")
        self.log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
        if self.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise RuntimeError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL.")
        if self.app_env not in {"development", "production"}:
            raise RuntimeError("APP_ENV must be either development or production.")
        self.secret_key = os.getenv("APP_SECRET_KEY", "dev-only-change-this-secret-key-32chars")
        if self.app_env == "production" and (len(self.secret_key.strip()) < 32 or any(marker in self.secret_key.lower() for marker in ("dev-only", "replace-with", "change-this", "example-secret"))):
            raise RuntimeError("APP_SECRET_KEY must be a unique, non-placeholder secret of at least 32 characters in production.")
        self.database_url = os.getenv("DATABASE_URL", "sqlite:///./data/review_studio.db")
        self.session_https_only = self.app_env == "production" or os.getenv("SESSION_HTTPS_ONLY", "false").lower() == "true"
        self.session_max_age_seconds = int(os.getenv("SESSION_MAX_AGE_SECONDS", "28800"))
        self.login_max_attempts = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
        self.login_window_seconds = int(os.getenv("LOGIN_WINDOW_SECONDS", "900"))
        self.ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
        parsed_ollama = urlparse(self.ollama_base_url)
        if parsed_ollama.scheme not in {"http", "https"} or not parsed_ollama.netloc:
            raise RuntimeError("OLLAMA_BASE_URL must be an HTTP or HTTPS base URL.")
        if parsed_ollama.username or parsed_ollama.password or parsed_ollama.query or parsed_ollama.fragment:
            raise RuntimeError("OLLAMA_BASE_URL must not contain credentials, query parameters or fragments.")

        self.max_upload_bytes = int(os.getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
        self.max_import_records = int(os.getenv("MAX_IMPORT_RECORDS", "10000"))
        self.max_jsonl_line_bytes = int(os.getenv("MAX_JSONL_LINE_BYTES", str(1024 * 1024)))
        self.max_metadata_bytes = int(os.getenv("MAX_METADATA_BYTES", str(1024 * 1024)))
        self.max_json_depth = int(os.getenv("MAX_JSON_DEPTH", "32"))
        self.max_question_chars = int(os.getenv("MAX_QUESTION_CHARS", "20000"))
        self.max_trace_chars = int(os.getenv("MAX_TRACE_CHARS", "100000"))
        self.max_step_chars = int(os.getenv("MAX_STEP_CHARS", "20000"))
        self.max_steps_per_revision = int(os.getenv("MAX_STEPS_PER_REVISION", "500"))
        self.max_generation_attempts = int(os.getenv("MAX_GENERATION_ATTEMPTS", "3"))
        self.generation_heartbeat_seconds = int(os.getenv("GENERATION_HEARTBEAT_SECONDS", "10"))
        self.generation_stale_seconds = int(os.getenv("GENERATION_STALE_SECONDS", "60"))
        self.ollama_timeout_seconds = int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "45"))

        positive_limits = [self.session_max_age_seconds, self.login_max_attempts, self.login_window_seconds,
            self.max_upload_bytes, self.max_import_records,
            self.max_jsonl_line_bytes, self.max_metadata_bytes, self.max_json_depth, self.max_question_chars,
            self.max_trace_chars, self.max_step_chars, self.max_steps_per_revision, self.max_generation_attempts,
            self.generation_heartbeat_seconds, self.generation_stale_seconds, self.ollama_timeout_seconds]
        if any(value <= 0 for value in positive_limits):
            raise RuntimeError("Session, upload, import, text and worker limits must be positive integers.")
        if self.max_json_depth > 32 or self.max_steps_per_revision > 500 or self.max_generation_attempts > 3:
            raise RuntimeError("JSON depth, step count and generation attempts cannot exceed the Phase 1 safety ceilings.")
        if self.generation_stale_seconds <= self.generation_heartbeat_seconds or self.ollama_timeout_seconds >= self.generation_stale_seconds:
            raise RuntimeError("Generation stale timeout must exceed heartbeat and Ollama request timeout.")
        self.app_version = "0.9.3"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()

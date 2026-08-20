from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List, Optional
import os
from pathlib import Path

# Project root = backend/admin/app/core/ -> 4 levels up. Ensures .env is read
# from the repo root no matter where the app is launched from.
PROJECT_ROOT = Path(__file__).resolve().parents[4]
ENV_FILE = PROJECT_ROOT / ".env"

class Settings(BaseSettings):
    PROJECT_NAME: str = "Agent Orchestration Admin Platform"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"

    # Security
    SECRET_KEY: str = "secret-key-change-this-in-production-agent-mrktplc-2026"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours

    # Database: SQLite by default for development (PostgreSQL compatible)
    # Control-plane DB (users, tools, mcp_servers, third_party_apis, client_credentials).
    # Both backends read this — the client backend reads MCPServer/ClientCredential from it.
    DATABASE_URL: str = "sqlite+aiosqlite:////app/backend/agent_admin.db"
    # Data-plane DB (provider_connections, client_mcp_access — per-client runtime state).
    # Both backends import the same database.py, so both read this setting.
    DATABASE_URL_CLIENT: str = "sqlite+aiosqlite:////app/backend/agent_client.db"

    # CORS
    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:3000",
        "http://localhost:8000",
        "http://localhost:8001",
    ]

    # Encryption (Fernet) for stored secrets / OAuth tokens.
    # If absent, a key is derived from SECRET_KEY so dev works out-of-the-box.
    ENCRYPTION_KEY: Optional[str] = None

    # Generic platform-internal provider OAuth2 redirect URI.
    # Per-provider overrides may live in each preset's config.redirect_uri.
    PROVIDER_OAUTH_REDIRECT_URI: str = "http://localhost:8001/api/v1/client/providers/callback"

    # NLP chat backend — OpenAI-compatible chat completions endpoint.
    # Pick a provider below; LLM_BASE_URL and LLM_MODEL are auto-filled from the
    # preset when left empty, so switching models is just changing LLM_PROVIDER.
    #
    # Supported values:
    #   gemini  (Google AI Studio, OpenAI-compat endpoint, default)
    #   openai, openrouter, groq, ollama (local), azure, custom
    LLM_PROVIDER: str = "gemini"
    LLM_BASE_URL: Optional[str] = None
    LLM_API_KEY: Optional[str] = None
    LLM_MODEL: Optional[str] = None
    # Max retries / timeout for a single LLM round trip.
    LLM_TIMEOUT: float = 60.0

    # Provider-specific API keys (read from .env / environment). Used
    # automatically when LLM_API_KEY is empty, based on LLM_PROVIDER.
    GEMINI_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None
    OPENROUTER_API_KEY: Optional[str] = None
    GROQ_API_KEY: Optional[str] = None
    AZURE_OPENAI_API_KEY: Optional[str] = None

    # Presets used when LLM_BASE_URL / LLM_MODEL are left empty. `api_key_env`
    # lets each provider read its own key var (e.g. GEMINI_API_KEY) so you never
    # have to rename secrets when switching providers.
    LLM_PROVIDER_PRESETS: dict[str, dict[str, str]] = {
        "gemini": {
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "model": "gemini-3.7-flash",
            "api_key_env": "GEMINI_API_KEY",
        },
        "openai": {
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY",
        },
        "openrouter": {
            "base_url": "https://openrouter.ai/api/v1",
            "model": "openai/gpt-4o-mini",
            "api_key_env": "OPENROUTER_API_KEY",
        },
        "groq": {
            "base_url": "https://api.groq.com/openai/v1",
            "model": "llama-3.3-70b-versatile",
            "api_key_env": "GROQ_API_KEY",
        },
        "ollama": {
            "base_url": "http://localhost:11434/v1",
            "model": "llama3.2",
            "api_key_env": "",  # no key needed for local Ollama
        },
        "azure": {
            "base_url": "https://<your-resource>.openai.azure.com/v1",
            "model": "gpt-4o",
            "api_key_env": "AZURE_OPENAI_API_KEY",
        },
        "custom": {
            "base_url": "",
            "model": "",
            "api_key_env": "",
        },
    }

    @model_validator(mode="after")
    def _apply_llm_presets(self) -> "Settings":
        preset = self.LLM_PROVIDER_PRESETS.get(self.LLM_PROVIDER, {})
        if not self.LLM_BASE_URL:
            self.LLM_BASE_URL = preset.get("base_url")
        if not self.LLM_MODEL:
            self.LLM_MODEL = preset.get("model")
        # Fall back to the provider-specific key (GEMINI_API_KEY, OPENAI_API_KEY…)
        # so switching providers doesn't require renaming secrets.
        if not self.LLM_API_KEY:
            env_key = preset.get("api_key_env", "")
            if env_key:
                self.LLM_API_KEY = getattr(self, env_key, "") or None
        return self

    model_config = SettingsConfigDict(case_sensitive=True, env_file=str(ENV_FILE), extra="ignore")

settings = Settings()

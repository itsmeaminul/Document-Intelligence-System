from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://docintel:docintel@localhost:5432/docintel"
    redis_url: str = "redis://localhost:6379/0"
    upload_dir: str = "/data/uploads"
    max_upload_mb: int = 50
    api_key: str = ""                       # empty = auth disabled (dev only)

    llm_provider: str = "rules"             # gemini | openai | anthropic | ollama | rules  (the default; the UI can override)
    settings_secret: str = ""               # encrypts API keys saved from the Settings page (falls back to API_KEY)
    openai_api_key: str = ""                # "openai" = any OpenAI-compatible endpoint (OpenAI, Groq, OpenRouter, LM Studio, vLLM...)
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_model: str = "claude-haiku-4-5"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_thinking: str = "low"           # Gemini 3.x thinkingLevel: minimal|low|medium|high
    ollama_url: str = "http://ollama:11434"
    ollama_model: str = "qwen2.5:3b"
    llm_timeout_s: int = 60
    llm_max_calls_per_doc: int = 60         # a 1000-invoice PDF must not make 1000 sequential LLM calls
    semantic_min_score: float = 0.50        # below this a semantic search finds nothing (measured: nonsense queries score <= 0.485)
    llm_max_chars: int = 12000              # text sent to the LLM per invoice

    embedding_model: str = "BAAI/bge-m3"    # multilingual (incl. Bangla), 1024 dims
    embedding_dim: int = 1024               # must match vector(N) in schema.sql
    embedding_threads: int = 4
    embedding_model_dir: str = "/opt/models"  # holds model_int8.onnx + tokenizer.json in the Docker image
    embedding_onnx_file: str = ""          # optional path to a custom/quantised .onnx (e.g. int8)


@lru_cache
def get_settings() -> Settings:
    return Settings()

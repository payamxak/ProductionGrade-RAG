from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ATLASRAG_", env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = Field(default="AtlasRAG", min_length=1, max_length=80)
    api_v1_prefix: str = Field(default="/api/v1", pattern=r"^(/[a-z0-9-]+)+$")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    cors_origins: list[str] = Field(default_factory=list)
    database_url: str = Field(
        default="postgresql+psycopg://atlasrag@localhost:5432/atlasrag", repr=False
    )
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=14, ge=1, le=90)
    auth_rate_per_minute: int = Field(default=12, ge=1, le=300)
    local_storage_path: Path = Path(".data/uploads")
    max_upload_bytes: int = Field(default=25 * 1024**2, ge=1024, le=100 * 1024**2)
    workspace_quota_bytes: int = Field(default=2 * 1024**3, ge=1024)
    user_quota_bytes: int = Field(default=1024**3, ge=1024)
    upload_rate_per_minute: int = Field(default=20, ge=1, le=600)
    max_extracted_chars: int = Field(default=2_000_000, ge=1000, le=10_000_000)
    max_pdf_pages: int = Field(default=1000, ge=1, le=4000)
    job_lease_seconds: int = Field(default=600, ge=10, le=3600)
    worker_poll_seconds: float = Field(default=0.5, ge=0.1, le=30)
    chunk_strategy: Literal["fixed", "structure"] = "structure"
    chunk_tokens: int = Field(default=256, ge=32, le=400)
    chunk_overlap: int = Field(default=40, ge=0, le=200)
    embedding_provider: Literal["sentence_transformers", "hashing"] = "sentence_transformers"
    embedding_model_id: str = "intfloat/multilingual-e5-small"
    embedding_revision: str = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    embedding_device: Literal["cpu", "cuda", "auto"] = "cpu"
    embedding_batch_size: int = Field(default=16, ge=1, le=64)
    lexical_search_language: Literal["english", "simple"] = "english"
    vector_metric: Literal["cosine", "l2"] = "cosine"
    lexical_top_k: int = Field(default=25, ge=1, le=100)
    vector_top_k: int = Field(default=25, ge=1, le=100)
    fusion_k: int = Field(default=60, ge=1, le=250)
    rerank_top_k: int = Field(default=20, ge=1, le=50)
    final_context_top_k: int = Field(default=5, ge=1, le=12)
    max_context_tokens: int = Field(default=1400, ge=64, le=6000)
    reranker_enabled: bool = False
    reranker_model_id: str = "cross-encoder/ms-marco-MiniLM-L6-v2"
    reranker_revision: str = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
    retrieval_timeout_ms: int = Field(default=5000, ge=100, le=30_000)
    query_rate_per_minute: int = Field(default=60, ge=1, le=600)
    generation_provider: Literal["extractive", "openai_compatible"] = "extractive"
    generation_model: str = Field(default="atlasrag/extractive-v1", min_length=1, max_length=180)
    generation_base_url: str | None = None
    generation_api_key: SecretStr | None = None
    generation_timeout_seconds: float = Field(default=30, ge=1, le=120)
    history_questions: int = Field(default=3, ge=0, le=10)
    history_char_budget: int = Field(default=2400, ge=0, le=10_000)
    worker_metrics_port: int = Field(default=0, ge=0, le=65535)
    parser_timeout_seconds: int = Field(default=60, ge=1, le=300)
    parser_memory_mb: int = Field(default=512, ge=128, le=2048)
    model_lock_timeout_seconds: float = Field(default=5, ge=0.1, le=60)

    @model_validator(mode="after")
    def validate_chunking(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_tokens:
            raise ValueError("Chunk overlap must be smaller than the chunk size")
        if self.parser_timeout_seconds >= self.job_lease_seconds:
            raise ValueError("Parser timeout must be shorter than the job lease")
        return self

    @model_validator(mode="after")
    def validate_generation_endpoint(self) -> "Settings":
        if self.generation_provider == "openai_compatible":
            endpoint = urlsplit(self.generation_base_url or "")
            if (
                not endpoint.hostname
                or endpoint.username is not None
                or endpoint.query
                or endpoint.fragment
                or (
                    endpoint.scheme != "https"
                    and not (
                        endpoint.scheme == "http"
                        and endpoint.hostname in {"localhost", "127.0.0.1", "::1"}
                    )
                )
            ):
                raise ValueError("Generation requires HTTPS or an explicit loopback HTTP endpoint")
            if self.generation_model == "atlasrag/extractive-v1":
                raise ValueError("Set a generation model for the configured provider")
        return self

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, url: str) -> str:
        if urlsplit(url).scheme != "postgresql+psycopg":
            raise ValueError("Use a PostgreSQL URL with the postgresql+psycopg driver")
        return url

    @field_validator("cors_origins")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            url = urlsplit(origin)
            if (
                not origin.isascii()
                or any(char.isspace() for char in origin)
                or url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username is not None
                or any((url.path, url.query, url.fragment))
                or "*" in origin
            ):
                raise ValueError("CORS origins must be explicit HTTP(S) origins")
            if url.port is not None and url.port == 0:
                raise ValueError("CORS origin port must be positive")
        return origins

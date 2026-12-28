from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KAJI_", env_file=ROOT / ".env", extra="ignore")

    jwt_secret: str = ""
    jwt_ttl_seconds: int = 3600
    demo_password: str = "kaji-demo"

    db_path: str = "data/kaji.db"
    dataset_path: str = "data/arxiv_sample.jsonl"

    rate_limit_per_minute: int = 30
    max_request_bytes: int = 16_384

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model_fast: str = "gpt-4o-mini"
    llm_model_strong: str = "gpt-4o"
    llm_timeout_seconds: float = 30.0

    @field_validator("db_path", "dataset_path")
    @classmethod
    def resolve_relative_path(cls, value: str) -> str:
        path = Path(value)
        return str(path if path.is_absolute() else ROOT / path)

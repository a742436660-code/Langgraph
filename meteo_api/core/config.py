from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    app_name: str = "Meteorological LangGraph Analysis API"
    app_version: str = "0.3.0"
    database_url: str = "sqlite:///./meteo_api.db"
    upload_dir: Path = Path("data/uploads")
    chroma_dir: Path = Path("data/chroma")
    knowledge_collection: str = "meteo_knowledge"
    embedding_model: str = "text-embedding-v4"
    embedding_dimension: int = 1024
    auto_create_tables: bool = True
    request_log_enabled: bool = True


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache
def get_settings() -> Settings:
    return Settings(
        app_name=os.getenv("APP_NAME", Settings.app_name),
        app_version=os.getenv("APP_VERSION", Settings.app_version),
        database_url=os.getenv("DATABASE_URL", Settings.database_url),
        upload_dir=Path(os.getenv("UPLOAD_DIR", str(Settings.upload_dir))),
        chroma_dir=Path(os.getenv("CHROMA_DIR", str(Settings.chroma_dir))),
        knowledge_collection=os.getenv("KNOWLEDGE_COLLECTION", Settings.knowledge_collection),
        embedding_model=os.getenv("EMBEDDING_MODEL", Settings.embedding_model),
        embedding_dimension=int(os.getenv("EMBEDDING_DIMENSION", Settings.embedding_dimension)),
        auto_create_tables=_as_bool(
            os.getenv("AUTO_CREATE_TABLES"),
            Settings.auto_create_tables,
        ),
        request_log_enabled=_as_bool(
            os.getenv("REQUEST_LOG_ENABLED"),
            Settings.request_log_enabled,
        ),
    )

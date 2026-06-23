from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


LLM_ENV_FILE_VAR = "METEO_LLM_ENV_FILE"
LLM_ENV_PATH = Path(".env")


def get_llm_env_path() -> Path:
    configured_path = os.getenv(LLM_ENV_FILE_VAR)
    if configured_path:
        return Path(configured_path).expanduser()
    return LLM_ENV_PATH


def describe_llm_env_path() -> str:
    return f"{get_llm_env_path()} or set {LLM_ENV_FILE_VAR}"


def load_llm_env() -> None:
    env_path = get_llm_env_path()
    if env_path.exists():
        load_dotenv(env_path, override=False)

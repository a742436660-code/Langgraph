from __future__ import annotations

import os
from typing import Any

from langchain_openai import ChatOpenAI

from meteo_api.core.env import describe_llm_env_path, load_llm_env
from meteo_api.core.errors import AppError


DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-v4-flash"


def load_deepseek_env() -> None:
    load_llm_env()


def get_deepseek_config() -> dict[str, str]:
    load_deepseek_env()
    api_key = os.getenv("DEEPSEEK_API_KEY") or os.getenv("SPARK_KEY")
    base_url = os.getenv("DEEPSEEK_BASE_URL") or os.getenv("SPARK_URL") or DEFAULT_DEEPSEEK_BASE_URL
    model = os.getenv("METEO_LLM_MODEL") or os.getenv("DEEPSEEK_MODEL") or DEFAULT_DEEPSEEK_MODEL

    if not api_key:
        raise AppError(
            "DeepSeek API key is not configured. Set DEEPSEEK_API_KEY or SPARK_KEY in "
            f"{describe_llm_env_path()}.",
            status_code=503,
            code="llm_not_configured",
        )

    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
    }


def get_deepseek_llm() -> Any:
    config = get_deepseek_config()
    return ChatOpenAI(
        model=config["model"],
        api_key=config["api_key"],
        base_url=config["base_url"],
        temperature=0,
        timeout=60,
        max_retries=2,
    )

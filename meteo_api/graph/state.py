from __future__ import annotations

from typing import Any, Literal

from typing_extensions import TypedDict


MeteoRoute = Literal["general", "file", "micaps", "netcdf", "evaluation"]


class MeteoGraphState(TypedDict, total=False):
    messages: list[dict[str, str]]
    message: str
    session_id: str
    user_id: str | None
    route: MeteoRoute

    path: str | None
    content: str | None
    content_base64: bool
    file_name: str | None
    variable: str | None
    encoding: str | None
    include_values: bool
    max_values: int

    observed: Any
    forecast: Any
    metrics: list[str] | None
    threshold: float
    missing_values: list[float]

    knowledge_refs: list[dict[str, Any]]
    top_k: int
    case_results: list[dict[str, Any]]
    context_messages: list[dict[str, Any]]
    context_memory: dict[str, Any]
    llm_context: dict[str, Any]
    artifacts: dict[str, Any]
    answer: str

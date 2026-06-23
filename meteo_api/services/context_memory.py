from __future__ import annotations

import copy
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from meteo_api.models import BusinessMemory, SessionRecord
from meteo_api.repositories import (
    EvaluationRepository,
    FileRepository,
    MemoryRepository,
    SessionRepository,
)


MAX_RECENT_ROUNDS = 6
MAX_MESSAGE_CHARS = 2000

FOLLOW_UP_MARKERS = (
    "刚才",
    "上次",
    "继续",
    "这个文件",
    "该文件",
    "这份",
    "前面",
    "刚刚",
    "换成",
    "改成",
    "变量",
    "这个结果",
    "这个评分",
    "这个指标",
    "继续分析",
    "last",
    "previous",
    "continue",
    "this file",
    "that file",
    "switch to",
    "variable",
)

EVALUATION_MARKERS = (
    "评分",
    "评估",
    "指标",
    "mae",
    "rmse",
    "corr",
    "ts",
    "bias",
    "forecast",
    "evaluation",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truncate(value: Any, limit: int = MAX_MESSAGE_CHARS) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return f"{text[:limit]}..."


class ContextMemoryService:
    """Small session-scoped context memory backed by sessions.context."""

    def __init__(self, db: Session):
        self.db = db
        self.sessions = SessionRepository(db)

    def get(self, session_id: str, user_id: str | None = None) -> dict[str, Any]:
        session = self.sessions.get(session_id)
        context = self._normalized_context(session.context if session else {})
        return {
            "session_id": session_id,
            "user_id": user_id or getattr(session, "user_id", None),
            "context": context,
        }

    def clear(self, session_id: str, user_id: str | None = None) -> dict[str, Any]:
        session = self.sessions.get_or_create(session_id, user_id)
        context = {
            "recent_messages": [],
            "active_artifact": None,
            "active_evaluation": None,
            "business_memory_fallback_disabled": True,
            "updated_at": _now_iso(),
        }
        self._save(session, context)
        return {"session_id": session.id, "user_id": user_id, "context": context}

    def prepare_state(self, state: dict[str, Any]) -> dict[str, Any]:
        session_id = state.get("session_id")
        if not session_id:
            return state

        context = self._normalized_context(self.sessions.get(session_id).context if self.sessions.get(session_id) else {})
        next_state = {
            **state,
            "context_messages": context.get("recent_messages", []),
            "context_memory": self._prompt_context(context),
        }
        if self._has_explicit_data(next_state) or not self._should_use_context(next_state, context):
            return next_state

        if self._wants_evaluation(next_state):
            evaluation_state = self._state_from_active_evaluation(next_state, context)
            if evaluation_state:
                return evaluation_state

        artifact_state = self._state_from_active_artifact(next_state, context)
        if artifact_state:
            return artifact_state

        evaluation_state = self._state_from_active_evaluation(next_state, context)
        if evaluation_state:
            return evaluation_state
        return next_state

    def remember_active_file(
        self,
        *,
        session_id: str | None,
        user_id: str | None,
        artifacts: dict[str, Any],
    ) -> None:
        if not session_id or not artifacts.get("parse_result_id"):
            return
        session = self.sessions.get_or_create(session_id, user_id)
        context = self._normalized_context(session.context)
        context["active_artifact"] = self._file_artifact_from_artifacts(artifacts)
        context["business_memory_fallback_disabled"] = False
        context["updated_at"] = _now_iso()
        self._save(session, context)

    def remember_active_evaluation(
        self,
        *,
        session_id: str | None,
        user_id: str | None,
        artifacts: dict[str, Any],
    ) -> None:
        if not session_id or not artifacts.get("evaluation_id"):
            return
        session = self.sessions.get_or_create(session_id, user_id)
        context = self._normalized_context(session.context)
        context["active_evaluation"] = self._evaluation_from_artifacts(artifacts)
        context["updated_at"] = _now_iso()
        self._save(session, context)

    def record_result(
        self,
        *,
        state: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        session_id = result.get("session_id") or state.get("session_id")
        if not session_id:
            return

        user_id = state.get("user_id")
        session = self.sessions.get_or_create(session_id, user_id)
        context = self._normalized_context(session.context)
        artifacts = result.get("artifacts") or {}

        if artifacts.get("parse_result_id"):
            context["active_artifact"] = self._file_artifact_from_artifacts(artifacts)
            context["business_memory_fallback_disabled"] = False
        if artifacts.get("evaluation_id"):
            context["active_evaluation"] = self._evaluation_from_artifacts(artifacts)

        answer = result.get("answer")
        if answer:
            messages = list(context.get("recent_messages") or [])
            timestamp = _now_iso()
            messages.extend(
                [
                    {
                        "role": "user",
                        "content": _truncate(state.get("message")),
                        "at": timestamp,
                    },
                    {
                        "role": "assistant",
                        "content": _truncate(answer),
                        "route": result.get("route"),
                        "artifacts": self._artifact_refs(artifacts),
                        "at": timestamp,
                    },
                ]
            )
            context["recent_messages"] = messages[-MAX_RECENT_ROUNDS * 2 :]

        context["updated_at"] = _now_iso()
        self._save(session, context)

    def _save(self, session: SessionRecord, context: dict[str, Any]) -> None:
        session.context = copy.deepcopy(context)
        self.db.add(session)
        self.db.commit()

    def _normalized_context(self, value: Any) -> dict[str, Any]:
        context = copy.deepcopy(value) if isinstance(value, dict) else {}
        context.setdefault("recent_messages", [])
        context.setdefault("active_artifact", None)
        context.setdefault("active_evaluation", None)
        context.setdefault("business_memory_fallback_disabled", False)
        return context

    def _prompt_context(self, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "active_artifact": self._artifact_refs(context.get("active_artifact") or {}),
            "active_evaluation": self._artifact_refs(context.get("active_evaluation") or {}),
            "recent_message_count": len(context.get("recent_messages") or []),
            "updated_at": context.get("updated_at"),
        }

    def _has_explicit_data(self, state: dict[str, Any]) -> bool:
        artifacts = state.get("artifacts") or {}
        if artifacts.get("parse_result_id") or artifacts.get("evaluation_id"):
            return True
        if state.get("path") or state.get("content") is not None:
            return True
        return state.get("observed") is not None and state.get("forecast") is not None

    def _should_use_context(self, state: dict[str, Any], context: dict[str, Any]) -> bool:
        if state.get("variable"):
            return True
        message = str(state.get("message") or "").lower()
        if any(marker in message for marker in FOLLOW_UP_MARKERS):
            return True
        active = context.get("active_artifact") or {}
        summary = active.get("summary") or {}
        return bool(self._variable_from_text(message, summary))

    def _wants_evaluation(self, state: dict[str, Any]) -> bool:
        message = str(state.get("message") or "").lower()
        return any(marker in message for marker in EVALUATION_MARKERS)

    def _state_from_active_artifact(
        self,
        state: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any] | None:
        artifact = context.get("active_artifact") or None
        source = "sessions.context"
        if not artifact and not context.get("business_memory_fallback_disabled"):
            artifact = self._last_file_memory(state.get("session_id"), state.get("user_id"))
            source = "business_memories.last_file"
        if not artifact or not artifact.get("parse_result_id"):
            return None

        parse_result = FileRepository(self.db).get_parse_result(artifact["parse_result_id"])
        if not parse_result:
            return None
        uploaded_file = getattr(parse_result, "file", None)
        route = artifact.get("file_type") or getattr(uploaded_file, "file_type", None) or parse_result.format
        route = "netcdf" if str(route).lower().startswith("netcdf") else route
        route = "micaps" if str(route).lower().startswith("micaps") else route
        if route not in {"micaps", "netcdf"}:
            return None

        summary = copy.deepcopy(parse_result.summary or artifact.get("summary") or {})
        variable = self._requested_variable(state, summary)
        if route == "netcdf" and variable:
            summary = self._summary_with_variable(parse_result, summary, variable)

        artifacts = {
            **(state.get("artifacts") or {}),
            "parse_result_id": parse_result.id,
            "file_type": route,
            "summary": summary,
            "context_memory": {"source": source, "type": "active_artifact"},
        }
        if uploaded_file is not None:
            artifacts.update({"file_id": uploaded_file.id, "file_name": uploaded_file.file_name})

        return {
            **state,
            "route": route,
            "artifacts": artifacts,
        }

    def _state_from_active_evaluation(
        self,
        state: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any] | None:
        active = context.get("active_evaluation") or {}
        evaluation_id = active.get("evaluation_id")
        if not evaluation_id:
            return None
        evaluation = EvaluationRepository(self.db).get(evaluation_id)
        evaluation_result = evaluation.result if evaluation else active.get("evaluation_result")
        if not evaluation_result:
            return None
        return {
            **state,
            "route": "evaluation",
            "artifacts": {
                **(state.get("artifacts") or {}),
                "evaluation_id": evaluation_id,
                "evaluation_result": evaluation_result,
                "context_memory": {"source": "sessions.context", "type": "active_evaluation"},
            },
        }

    def _last_file_memory(
        self,
        session_id: str | None,
        user_id: str | None,
    ) -> dict[str, Any] | None:
        memories = MemoryRepository(self.db).list_for_session(session_id, user_id=user_id)
        files = [
            memory
            for memory in memories
            if memory.memory_type == "last_file"
            and isinstance(memory.value, dict)
            and memory.value.get("parse_result_id")
        ]
        if not files:
            return None
        latest = max(files, key=lambda memory: memory.updated_at)
        return self._file_artifact_from_memory(latest)

    def _file_artifact_from_memory(self, memory: BusinessMemory) -> dict[str, Any]:
        value = memory.value or {}
        return {
            "kind": "file",
            "file_id": value.get("file_id"),
            "parse_result_id": value.get("parse_result_id"),
            "file_name": value.get("file_name"),
            "file_type": memory.key,
            "summary": value.get("summary"),
            "updated_at": memory.updated_at.isoformat(),
        }

    def _file_artifact_from_artifacts(self, artifacts: dict[str, Any]) -> dict[str, Any]:
        summary = artifacts.get("summary") or {}
        return {
            "kind": "file",
            "file_id": artifacts.get("file_id"),
            "parse_result_id": artifacts.get("parse_result_id"),
            "file_name": artifacts.get("file_name"),
            "file_type": artifacts.get("file_type") or artifacts.get("route"),
            "selected_variable": summary.get("selected_variable"),
            "summary": summary,
            "updated_at": _now_iso(),
        }

    def _evaluation_from_artifacts(self, artifacts: dict[str, Any]) -> dict[str, Any]:
        return {
            "kind": "evaluation",
            "evaluation_id": artifacts.get("evaluation_id"),
            "evaluation_result": artifacts.get("evaluation_result"),
            "updated_at": _now_iso(),
        }

    def _artifact_refs(self, artifacts: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "kind",
            "route",
            "file_id",
            "parse_result_id",
            "file_name",
            "file_type",
            "selected_variable",
            "evaluation_id",
            "updated_at",
        )
        return {key: artifacts.get(key) for key in keys if artifacts.get(key) is not None}

    def _requested_variable(self, state: dict[str, Any], summary: dict[str, Any]) -> str | None:
        variables = summary.get("variables") or {}
        if not variables:
            return None
        lower_map = {str(name).lower(): str(name) for name in variables}
        requested = str(state.get("variable") or "").strip().lower()
        if requested and requested in lower_map:
            return lower_map[requested]
        return self._variable_from_text(str(state.get("message") or ""), summary)

    def _variable_from_text(self, text: str, summary: dict[str, Any]) -> str | None:
        variables = summary.get("variables") or {}
        lowered = text.lower()
        for name in sorted((str(item) for item in variables), key=len, reverse=True):
            escaped = re.escape(name.lower())
            if re.search(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", lowered):
                return name
        return None

    def _summary_with_variable(
        self,
        parse_result: Any,
        summary: dict[str, Any],
        variable: str,
    ) -> dict[str, Any]:
        next_summary = copy.deepcopy(summary)
        variables = copy.deepcopy(next_summary.get("variables") or {})
        raw_variables = (parse_result.raw_result or {}).get("variables") or {}
        if variable not in variables and variable in raw_variables:
            variables[variable] = self._compact_raw_variable(raw_variables[variable])
        if variable in variables:
            next_summary["variables"] = variables
            next_summary["selected_variable"] = variable
            next_summary["selected_summary"] = variables[variable]
        return next_summary

    def _compact_raw_variable(self, value: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "dims",
            "shape",
            "dtype",
            "min",
            "max",
            "mean",
            "min_location",
            "max_location",
            "attrs",
        )
        return {key: value.get(key) for key in keys if key in value}

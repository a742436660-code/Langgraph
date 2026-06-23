from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.orm import Session

from meteo_api.graph.llm import get_deepseek_llm
from meteo_api.graph.workflow import build_meteo_graph
from meteo_api.schemas import ChatPayload
from meteo_api.services.context_memory import ContextMemoryService


class ChatGraphService:
    def __init__(
        self,
        *,
        llm: Any | None = None,
        llm_factory: Callable[[], Any] = get_deepseek_llm,
        checkpointer: Any | None = None,
    ):
        self.llm = llm
        self.llm_factory = llm_factory
        self.checkpointer = checkpointer or InMemorySaver()

    def invoke_state(self, state: dict[str, Any], db: Session) -> dict[str, Any]:
        session_id = state.get("session_id") or str(uuid4())
        message = state.get("message") or ""
        context_memory = ContextMemoryService(db)
        runnable_state = {
            **state,
            "session_id": session_id,
            "messages": state.get("messages") or [{"role": "user", "content": message}],
            "artifacts": state.get("artifacts", {}),
        }
        runnable_state = context_memory.prepare_state(runnable_state)

        llm = self.llm or self.llm_factory()
        graph = build_meteo_graph(db=db, llm=llm, checkpointer=self.checkpointer)
        result = graph.invoke(
            runnable_state,
            config={"configurable": {"thread_id": session_id}},
        )

        response = {
            "session_id": result.get("session_id", session_id),
            "route": result.get("route", "general"),
            "answer": result.get("answer", ""),
            "artifacts": result.get("artifacts", {}),
        }
        context_memory.record_result(state=runnable_state, result=response)
        return response

    def invoke(self, payload: ChatPayload, db: Session) -> dict[str, Any]:
        session_id = payload.session_id or str(uuid4())
        state = payload.model_dump()
        state.update(
            {
                "session_id": session_id,
                "messages": [{"role": "user", "content": payload.message}],
                "artifacts": {},
            }
        )
        return self.invoke_state(state, db)


_chat_service = ChatGraphService()


def get_chat_service() -> ChatGraphService:
    return _chat_service

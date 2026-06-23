from __future__ import annotations

import json
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from meteo_api.core.errors import AppError
from meteo_api.graph.state import MeteoGraphState
from meteo_api.services.cases import CaseSearchService
from meteo_api.services.evaluations import EvaluationService
from meteo_api.services.files import FileIngestService, decode_payload_content
from meteo_api.services.knowledge import KnowledgeSearchService
from meteo_api.services.reports import ReportContextService

"""
1. 导入依赖
2. 定义系统提示词 SYSTEM_PROMPT
3. 定义辅助函数 _json_block / _response_text
4. 定义路由节点 route_intent
5. 定义各个业务节点
   - ingest_file
   - evaluate
   - search_cases
   - build_context
   - generate_answer
6. 定义图结构 build_meteo_graph
7. compile 成 graph
8. 给 service.py 调用
"""


SYSTEM_PROMPT = (
    "你是气象资料智能分析助手。必须用中文回答。"
    "只能使用工具返回的结构化事实、历史案例和知识库引用。"
    "不要编造文件内容、指标数值、单位、变量名或极值位置。"
)


def _json_block(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _response_text(response: Any) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or item))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return str(content)


def route_intent(state: MeteoGraphState) -> dict[str, Any]:
    artifacts = state.get("artifacts", {})
    existing_route = state.get("route")
    if existing_route in {"micaps", "netcdf"} and artifacts.get("parse_result_id"):
        route = existing_route
    elif existing_route == "evaluation" and artifacts.get("evaluation_id"):
        route = "evaluation"
    elif state.get("observed") is not None and state.get("forecast") is not None:
        route = "evaluation"
    elif state.get("path") or state.get("content") is not None:
        route = "file"
    else:
        route = "general"
    return {"route": route, "artifacts": artifacts}


def choose_route(state: MeteoGraphState) -> Literal["ingest_file", "evaluate", "search_cases"]:
    route = state.get("route")
    if route == "file":
        return "ingest_file"
    if route == "evaluation":
        if state.get("artifacts", {}).get("evaluation_id"):
            return "search_cases"
        return "evaluate"
    return "search_cases"


def _attach_session_context(context: dict[str, Any], state: MeteoGraphState) -> dict[str, Any]:
    next_context = dict(context)
    if state.get("context_messages"):
        next_context["conversation_context"] = state["context_messages"]
    if state.get("context_memory"):
        next_context["session_context"] = state["context_memory"]
    return next_context


def build_ingest_file_node(db: Session):
    def ingest_file(state: MeteoGraphState) -> dict[str, Any]:
        service = FileIngestService(db)
        common = {
            "session_id": state.get("session_id"),
            "user_id": state.get("user_id"),
            "question": state.get("message"),
            "variable": state.get("variable"),
            "encoding": state.get("encoding"),
            "include_values": state.get("include_values", False),
            "max_values": state.get("max_values", 10000),
        }

        if state.get("path"):
            result = service.ingest_path(path=state["path"], **common)
        elif state.get("content") is not None:
            data = decode_payload_content(
                state["content"],
                state.get("content_base64", False),
                state.get("encoding"),
            )
            result = service.ingest_bytes(
                data=data,
                file_name=state.get("file_name") or "content.txt",
                source="content",
                **common,
            )
        else:
            raise AppError("Provide path or content for file analysis.")

        artifacts = {
            **state.get("artifacts", {}),
            "file_id": result["file_id"],
            "parse_result_id": result["parse_result_id"],
            "case_id": result["case_id"],
            "file_type": result["file_type"],
            "file_name": result["file_name"],
            "summary": result["summary"],
        }
        return {
            "route": result["file_type"],
            "artifacts": artifacts,
            "llm_context": {
                "question": state.get("message"),
                "file_summary": result["summary"],
            },
        }

    return ingest_file


def build_evaluate_node(db: Session):
    def evaluate(state: MeteoGraphState) -> dict[str, Any]:
        result = EvaluationService(db).evaluate_and_save(
            observed=state.get("observed"),
            forecast=state.get("forecast"),
            metrics=state.get("metrics"),
            threshold=state.get("threshold", 0.1),
            missing_values=state.get("missing_values", [9999.0, -9999.0]),
            session_id=state.get("session_id"),
            user_id=state.get("user_id"),
            question=state.get("message"),
        )
        artifacts = {
            **state.get("artifacts", {}),
            "evaluation_id": result["evaluation_id"],
            "case_id": result["case_id"],
            "evaluation_result": {
                key: value
                for key, value in result.items()
                if key not in {"session_id", "evaluation_id", "case_id"}
            },
        }
        return {
            "route": "evaluation",
            "session_id": result["session_id"],
            "artifacts": artifacts,
            "llm_context": {
                "question": state.get("message"),
                "evaluation_result": artifacts["evaluation_result"],
            },
        }

    return evaluate


def build_search_cases_node(db: Session):
    def search_cases(state: MeteoGraphState) -> dict[str, Any]:
        query = state.get("message") or ""
        route = state.get("route")
        case_type = route if route in {"micaps", "netcdf", "evaluation"} else None
        result = CaseSearchService(db).search(
            query=query,
            session_id=state.get("session_id"),
            user_id=state.get("user_id"),
            case_type=case_type,
            top_k=state.get("top_k", 5),
        )
        case_results = result["results"]
        return {
            "case_results": case_results,
            "artifacts": {
                **state.get("artifacts", {}),
                "case_results": case_results,
            },
        }

    return search_cases


def build_search_knowledge_node(db: Session):
    def search_knowledge(state: MeteoGraphState) -> dict[str, Any]:
        existing_refs = state.get("knowledge_refs", []) or []
        query = state.get("message") or ""
        result = KnowledgeSearchService(db).search(
            query=query,
            top_k=state.get("top_k", 5),
            strict=False,
        )
        knowledge_refs = [*existing_refs, *result.get("results", [])]
        artifacts = {
            **state.get("artifacts", {}),
            "knowledge_refs": knowledge_refs,
        }
        if result.get("degraded") and result.get("error"):
            artifacts["knowledge_error"] = result["error"]
        return {
            "knowledge_refs": knowledge_refs,
            "artifacts": artifacts,
        }

    return search_knowledge


def build_context_node(db: Session):
    def build_context(state: MeteoGraphState) -> dict[str, Any]:
        route = state.get("route")
        artifacts = state.get("artifacts", {})
        reports = ReportContextService(db)
        case_results = state.get("case_results", [])

        if route == "micaps" and artifacts.get("parse_result_id"):
            result = reports.build_micaps_context(
                session_id=state.get("session_id"),
                parse_result_id=artifacts["parse_result_id"],
                question=state.get("message"),
                knowledge_refs=state.get("knowledge_refs", []),
                case_results=case_results,
            )
        elif route == "netcdf" and artifacts.get("parse_result_id"):
            result = reports.build_nc_context(
                session_id=state.get("session_id"),
                parse_result_id=artifacts["parse_result_id"],
                question=state.get("message"),
                knowledge_refs=state.get("knowledge_refs", []),
                case_results=case_results,
            )
        elif route == "evaluation" and artifacts.get("evaluation_id"):
            result = reports.build_evaluation_context(
                session_id=state.get("session_id"),
                evaluation_id=artifacts["evaluation_id"],
                question=state.get("message"),
                knowledge_refs=state.get("knowledge_refs", []),
                case_results=case_results,
            )
        else:
            context = {
                "question": state.get("message"),
                "knowledge_refs": state.get("knowledge_refs", []),
                "case_results": case_results,
                "llm_instructions": [
                    "回答用户的气象业务问题。",
                    "如果没有足够事实，明确说明需要补充数据或知识库材料。",
                ],
            }
            context = _attach_session_context(context, state)
            return {
                "llm_context": context,
                "artifacts": {**artifacts, "llm_context": context},
            }

        llm_context = result["llm_context"]
        if route == "micaps" and artifacts.get("summary"):
            llm_context = {**llm_context, "file_summary": artifacts["summary"]}
        if route == "netcdf" and artifacts.get("summary"):
            llm_context = {**llm_context, "netcdf_summary": artifacts["summary"]}
        llm_context = _attach_session_context(llm_context, state)
        return {
            "llm_context": llm_context,
            "artifacts": {
                **artifacts,
                "report_id": result["report_id"],
                "llm_context": llm_context,
            },
        }

    return build_context


def build_generate_answer_node(llm: Any):
    def generate_answer(state: MeteoGraphState) -> dict[str, Any]:
        prompt = (
            f"用户问题：{state.get('message')}\n\n"
            f"流程类型：{state.get('route')}\n\n"
            f"结构化上下文：\n{_json_block(state.get('llm_context', {}))}\n\n"
            f"可追踪产物：\n{_json_block(state.get('artifacts', {}))}"
        )
        try:
            response = llm.invoke(
                [
                    SystemMessage(content=SYSTEM_PROMPT),
                    HumanMessage(content=prompt),
                ]
            )
        except Exception as exc:  # noqa: BLE001
            raise AppError(
                f"DeepSeek generation failed: {exc}",
                status_code=502,
                code="llm_generation_failed",
            ) from exc

        answer = _response_text(response).strip()
        return {
            "answer": answer,
            "messages": [
                *state.get("messages", []),
                {"role": "assistant", "content": answer},
            ],
        }

    return generate_answer


def build_meteo_graph(db: Session, llm: Any, checkpointer: Any):
    builder = StateGraph(MeteoGraphState)
    builder.add_node("route_intent", route_intent)
    builder.add_node("ingest_file", build_ingest_file_node(db))
    builder.add_node("evaluate", build_evaluate_node(db))
    builder.add_node("search_cases", build_search_cases_node(db))
    builder.add_node("search_knowledge", build_search_knowledge_node(db))
    builder.add_node("build_context", build_context_node(db))
    builder.add_node("generate_answer", build_generate_answer_node(llm))

    builder.add_edge(START, "route_intent")
    builder.add_conditional_edges(
        "route_intent",

        choose_route,
        {
            "ingest_file": "ingest_file",
            "evaluate": "evaluate",
            "search_cases": "search_cases",
        },
    )
    builder.add_edge("ingest_file", "search_cases")
    builder.add_edge("evaluate", "search_cases")
    builder.add_edge("search_cases", "search_knowledge")
    builder.add_edge("search_knowledge", "build_context")
    builder.add_edge("build_context", "generate_answer")
    builder.add_edge("generate_answer", END)

    return builder.compile(checkpointer=checkpointer)

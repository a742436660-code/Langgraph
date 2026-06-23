from __future__ import annotations
"""
API 路由模块

本模块定义了气象计算 API 的所有 HTTP 端点，包括：
1. 文件解析端点：MICAPS 和 NetCDF 格式文件的解析
2. 预报评估端点：计算预报准确性指标
3. 文件入库端点：将文件存储到数据库并创建分析案例
4. 业务记忆端点：读写用户偏好和历史记录
5. 案例检索端点：搜索历史气象案例
6. 报告上下文端点：构建 LLM 提示上下文用于生成报告

该模块使用 FastAPI 框架，支持多种请求格式（multipart/form-data、
application/json、application/octet-stream），并提供 OpenAPI 文档。
"""

import base64
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from meteo_api.core.database import get_db
from meteo_api.core.errors import AppError
from meteo_api.metrics import evaluate_metrics
from meteo_api.micaps import micaps_to_payload, parse_micaps_diamond4_bytes
from meteo_api.netcdf import parse_netcdf_bytes, parse_netcdf_path
from meteo_api.schemas import (
    CaseSearchPayload,
    ChatPayload,
    EvaluatePayload,
    EvaluationCreatePayload,
    FilePayload,
    IngestPayload,
    KnowledgeSearchPayload,
    MemoryWritePayload,
    NetcdfPayload,
    ParseResultChatPayload,
    ReportContextPayload,
)
from meteo_api.repositories import FileRepository
from meteo_api.services.cases import CaseSearchService
from meteo_api.services.context_memory import ContextMemoryService
from meteo_api.services.evaluations import EvaluationService
from meteo_api.services.files import FileIngestService, decode_payload_content
from meteo_api.services.knowledge import KnowledgeService
from meteo_api.services.memory import MemoryService
from meteo_api.services.reports import ReportContextService
from meteo_api.graph.service import ChatGraphService, get_chat_service


# 创建 API 路由器实例
# 所有路由都将注册到这个路由器上，然后在 main.py 中挂载到主应用
router = APIRouter()


# MICAPS 文件解析端点的 OpenAPI 额外配置
# 定义了两种请求格式的 schema，用于生成 Swagger 文档
PARSE_MICAPS_OPENAPI_EXTRA = {
    "requestBody": {
        "content": {
            # multipart/form-data 格式：适用于浏览器表单上传
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},  # 必需的文件字段
                        "encoding": {"type": "string", "example": "gb18030"},  # 可选的编码参数
                        "include_values": {"type": "boolean", "default": False},  # 是否包含数据值
                        "max_values": {"type": "integer", "default": 10000},  # 最大数据值数量
                    },
                    "required": ["file"],  # file 字段是必需的
                }
            },
            # application/json 格式：适用于 JSON 请求体
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "example": "samples/24050208009.txt"},  # 服务器本地文件路径
                        "content": {"type": "string"},  # 原始文本内容
                        "content_base64": {"type": "boolean", "default": False},  # content 是否为 base64 编码
                        "encoding": {"type": "string", "example": "gb18030"},  # 文本编码
                        "include_values": {"type": "boolean", "default": False},
                        "max_values": {"type": "integer", "default": 10000},
                    },
                }
            },
        },
        "required": True,  # 请求体是必需的
    }
}


# NetCDF 文件解析端点的 OpenAPI 额外配置
# 与 MICAPS 类似，但增加了 variable 参数用于指定要提取的变量
PARSE_NC_OPENAPI_EXTRA = {
    "requestBody": {
        "content": {
            # multipart/form-data 格式
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},  # 必需的文件字段
                        "variable": {"type": "string", "example": "rain"},  # 可选的变量名
                        "include_values": {"type": "boolean", "default": False},
                        "max_values": {"type": "integer", "default": 10000},
                    },
                    "required": ["file"],
                }
            },
            # application/json 格式：NetCDF 通常使用 base64 编码的内容
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "example": "samples/sample.nc"},  # 服务器本地文件路径
                        "content": {
                            "type": "string",
                            "description": "Base64-encoded NetCDF bytes.",  # Base64 编码的 NetCDF 字节流
                        },
                        "content_base64": {"type": "boolean", "default": True},  # 默认为 True，因为 NetCDF 是二进制格式
                        "variable": {"type": "string", "example": "rain"},
                        "include_values": {"type": "boolean", "default": False},
                        "max_values": {"type": "integer", "default": 10000},
                    },
                }
            },
        },
        "required": True,
    }
}


# 文件入库端点的 OpenAPI 额外配置
# 支持更多的元数据字段，如 session_id、user_id、question 等
FILES_INGEST_OPENAPI_EXTRA = {
    "requestBody": {
        "content": {
            # multipart/form-data 格式
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},  # 必需的文件字段
                        "session_id": {"type": "string"},  # 可选的会话 ID
                        "user_id": {"type": "string"},  # 可选的用户 ID
                        "question": {"type": "string"},  # 可选的用户问题
                        "variable": {"type": "string"},  # NetCDF 变量名
                        "encoding": {"type": "string"},  # 文件编码
                        "include_values": {"type": "boolean", "default": False},
                        "max_values": {"type": "integer", "default": 10000},
                    },
                    "required": ["file"],
                }
            },
            # application/json 格式
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "example": "samples/24050208009.txt"},
                        "content": {"type": "string"},
                        "content_base64": {"type": "boolean", "default": False},
                        "file_name": {"type": "string", "example": "24050208009.micaps"},  # 文件名（当使用 content 时需要）
                        "session_id": {"type": "string"},
                        "user_id": {"type": "string"},
                        "question": {"type": "string"},
                        "variable": {"type": "string"},
                        "encoding": {"type": "string"},
                        "include_values": {"type": "boolean", "default": False},
                        "max_values": {"type": "integer", "default": 10000},
                    },
                }
            },
        },
        "required": True,
    }
}


CHAT_FILE_OPENAPI_EXTRA = {
    "requestBody": {
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "message": {"type": "string"},
                        "session_id": {"type": "string"},
                        "user_id": {"type": "string"},
                        "variable": {"type": "string"},
                        "encoding": {"type": "string"},
                        "include_values": {"type": "boolean", "default": False},
                        "max_values": {"type": "integer", "default": 10000},
                        "top_k": {"type": "integer", "default": 5},
                    },
                    "required": ["file"],
                }
            }
        },
        "required": True,
    }
}


KNOWLEDGE_INGEST_OPENAPI_EXTRA = {
    "requestBody": {
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "title": {"type": "string"},
                        "source": {"type": "string"},
                        "tags": {"type": "string", "description": "Comma-separated tags."},
                        "encoding": {"type": "string"},
                    },
                    "required": ["file"],
                }
            }
        },
        "required": True,
    }
}


EMPTY_FORM_VALUES = {"", "string", "null", "undefined"}


def _clean_form_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in EMPTY_FORM_VALUES:
        return None
    return text


def _clean_form_bool(value: Any, default: bool = False) -> bool:
    text = _clean_form_text(value)
    if text is None:
        return default
    return text.lower() in {"1", "true", "yes", "on"}


def _clean_form_int(value: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    text = _clean_form_text(value)
    if text is None:
        return default
    number = int(text)
    if minimum is not None:
        number = max(number, minimum)
    if maximum is not None:
        number = min(number, maximum)
    return number


def _clean_form_tags(value: Any) -> list[str]:
    text = _clean_form_text(value)
    if not text:
        return []
    return [item.strip() for item in text.split(",") if item.strip()]


def get_knowledge_service(db: Session = Depends(get_db)) -> KnowledgeService:
    return KnowledgeService(db)


def _ingest_artifacts(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "file_id": result["file_id"],
        "parse_result_id": result["parse_result_id"],
        "case_id": result["case_id"],
        "file_type": result["file_type"],
        "file_name": result["file_name"],
        "summary": result["summary"],
    }


def _route_from_parse_result(parse_result: Any) -> str:
    file_type = getattr(getattr(parse_result, "file", None), "file_type", None)
    if file_type in {"micaps", "netcdf"}:
        return file_type
    format_name = str(getattr(parse_result, "format", "")).lower()
    if "micaps" in format_name:
        return "micaps"
    if "netcdf" in format_name:
        return "netcdf"
    raise AppError(
        "Unsupported parse result type for chat analysis.",
        status_code=400,
        code="unsupported_parse_result",
    )


def _parse_result_state(
    *,
    message: str,
    parse_result_id: str,
    session_id: str | None,
    user_id: str | None,
    top_k: int,
    db: Session,
) -> dict[str, Any]:
    parse_result = FileRepository(db).get_parse_result(parse_result_id)
    if not parse_result:
        raise AppError("Parse result not found.", status_code=404, code="parse_result_not_found")

    route = _route_from_parse_result(parse_result)
    uploaded_file = getattr(parse_result, "file", None)
    artifacts = {
        "parse_result_id": parse_result.id,
        "summary": parse_result.summary,
        "file_type": route,
    }
    if uploaded_file is not None:
        artifacts.update(
            {
                "file_id": uploaded_file.id,
                "file_name": uploaded_file.file_name,
            }
        )

    return {
        "message": message,
        "session_id": session_id or getattr(uploaded_file, "session_id", None),
        "user_id": user_id or getattr(uploaded_file, "user_id", None),
        "route": route,
        "top_k": top_k,
        "artifacts": artifacts,
        "llm_context": {
            "question": message,
            "file_summary": parse_result.summary,
        },
    }


def _llm_error_response(
    *,
    exc: AppError,
    session_id: str | None,
    route: str,
    artifacts: dict[str, Any],
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "session_id": session_id,
            "route": route,
            "answer": "",
            "artifacts": artifacts,
            "error": {
                "code": exc.code,
                "message": exc.message,
            },
        },
    )


@router.get("/")
def root() -> dict[str, Any]:
    """
    API 根端点
    
    返回 API 的基本信息、状态和所有可用的端点列表。
    通常用于快速检查 API 是否正常运行，以及获取 API 文档地址。
    
    Returns:
        dict: 包含以下信息的字典：
            - service: 服务名称
            - status: 服务状态（'ok' 表示正常）
            - docs: Swagger UI 文档地址
            - endpoints: 所有可用端点的映射（端点名称 -> HTTP 方法和路径）
    
    Example:
        >>> # GET /
        >>> {
        ...     "service": "Meteorological LLM Analysis API",
        ...     "status": "ok",
        ...     "docs": "/docs",
        ...     "endpoints": {...}
        ... }
    """
    return {
        "service": "Meteorological LLM Analysis API",
        "status": "ok",
        "docs": "/docs",
        "endpoints": {
            "parse_micaps": "POST /parse_micaps",
            "parse_nc": "POST /parse_nc",
            "evaluate": "POST /evaluate",
            "chat": "POST /chat",
            "chat_file": "POST /chat/file",
            "chat_parse_result": "POST /chat/parse-result",
            "files_ingest": "POST /files/ingest",
            "evaluations": "POST /evaluations",
            "memory": "POST /memory, GET /sessions/{session_id}/memory",
            "context": "GET /sessions/{session_id}/context, POST /sessions/{session_id}/context/clear",
            "cases": "POST /cases/search",
            "knowledge": "POST /knowledge/ingest, POST /knowledge/search, GET /knowledge/documents",
            "reports": "POST /reports/micaps, POST /reports/nc, POST /reports/evaluation",
        },
    }


@router.get("/health")
def health() -> dict[str, str]:
    """
    健康检查端点
    
    用于监控系统和负载均衡器检查 API 服务是否正常运行。
    这是一个轻量级的端点，不涉及数据库或其他外部依赖。
    
    Returns:
        dict: 包含状态信息的字典，{'status': 'ok'} 表示服务正常。
    
    Example:
        >>> # GET /health
        >>> {"status": "ok"}
    """
    return {"status": "ok"}


@router.post("/chat")
def chat(
    payload: ChatPayload,
    db: Session = Depends(get_db),
    service: ChatGraphService = Depends(get_chat_service),
) -> dict[str, Any]:
    """
    LangGraph 统一聊天入口。

    该接口替代原 Dify 编排层：根据用户输入自动选择文件分析、预报评估
    或通用气象问答流程，并调用 DeepSeek 生成最终回答。
    """
    return service.invoke(payload, db)


@router.post("/chat/file", openapi_extra=CHAT_FILE_OPENAPI_EXTRA, response_model=None)
async def chat_file(
    request: Request,
    db: Session = Depends(get_db),
    service: ChatGraphService = Depends(get_chat_service),
) -> Any:
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise AppError("A multipart file field is required.", status_code=400, code="file_required")

    data = await upload.read()
    file_name = getattr(upload, "filename", None) or "upload.bin"
    content_type = getattr(upload, "content_type", None)
    message = (
        _clean_form_text(form.get("message"))
        or _clean_form_text(form.get("question"))
        or "请分析这个气象文件并生成业务化简报"
    )
    session_id = _clean_form_text(form.get("session_id"))
    user_id = _clean_form_text(form.get("user_id"))
    variable = _clean_form_text(form.get("variable"))
    encoding = _clean_form_text(form.get("encoding"))
    include_values = _clean_form_bool(form.get("include_values"), False)
    max_values = _clean_form_int(form.get("max_values"), 10000, minimum=1)
    top_k = _clean_form_int(form.get("top_k"), 5, minimum=1, maximum=20)

    try:
        ingest_result = FileIngestService(db).ingest_bytes(
            data=data,
            file_name=file_name,
            content_type=content_type,
            session_id=session_id,
            user_id=user_id,
            question=message,
            variable=variable,
            encoding=encoding,
            include_values=include_values,
            max_values=max_values,
        )
        artifacts = _ingest_artifacts(ingest_result)
        ContextMemoryService(db).remember_active_file(
            session_id=ingest_result["session_id"],
            user_id=user_id,
            artifacts=artifacts,
        )
        state = {
            "message": message,
            "session_id": ingest_result["session_id"],
            "user_id": user_id,
            "route": ingest_result["file_type"],
            "top_k": top_k,
            "artifacts": artifacts,
            "llm_context": {
                "question": message,
                "file_summary": ingest_result["summary"],
            },
        }
        return service.invoke_state(state, db)
    except AppError as exc:
        if "ingest_result" in locals() and exc.code in {"llm_generation_failed", "llm_not_configured"}:
            return _llm_error_response(
                exc=exc,
                session_id=ingest_result["session_id"],
                route=ingest_result["file_type"],
                artifacts=_ingest_artifacts(ingest_result),
            )
        raise
    except (ValueError, OSError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/chat/parse-result", response_model=None)
def chat_parse_result(
    payload: ParseResultChatPayload,
    db: Session = Depends(get_db),
    service: ChatGraphService = Depends(get_chat_service),
) -> Any:
    state = _parse_result_state(
        message=payload.message,
        parse_result_id=payload.parse_result_id,
        session_id=payload.session_id,
        user_id=payload.user_id,
        top_k=payload.top_k,
        db=db,
    )
    ContextMemoryService(db).remember_active_file(
        session_id=state.get("session_id"),
        user_id=state.get("user_id"),
        artifacts=state.get("artifacts", {}),
    )
    try:
        return service.invoke_state(state, db)
    except AppError as exc:
        if exc.code in {"llm_generation_failed", "llm_not_configured"}:
            return _llm_error_response(
                exc=exc,
                session_id=state.get("session_id"),
                route=state.get("route", "general"),
                artifacts=state.get("artifacts", {}),
            )
        raise


async def _extract_payload(request: Request, model: type[FilePayload]) -> tuple[FilePayload, bytes | None, str | None, str | None]:
    """
    从 HTTP 请求中提取文件载荷和元数据
    
    这是一个通用的请求解析辅助函数，支持三种不同的 HTTP 请求格式：
    1. multipart/form-data：适用于浏览器表单上传文件
    2. application/octet-stream：适用于原始字节流上传
    3. application/json：适用于 JSON 格式的请求体
    
    该函数会自动检测 Content-Type 头部，并根据不同的格式采用相应的解析策略。
    对于布尔值和整数类型的字段，会进行类型转换以确保 Pydantic 模型验证通过。
    
    Args:
        request: FastAPI 的 Request 对象，包含请求的所有信息（头部、 body、查询参数等）。
        model: Pydantic 模型类，用于验证和结构化请求数据。通常是 FilePayload 或其子类
              （如 NetcdfPayload、IngestPayload）。模型定义了期望的字段和类型。
    
    Returns:
        tuple[FilePayload, bytes | None, str | None, str | None]: 包含四个元素的元组：
            - 第一个元素：解析并验证后的 Pydantic 模型实例，包含所有请求参数
            - 第二个元素：文件的原始字节数据。如果是 multipart 或 octet-stream 上传，
                         则为实际的文件内容；如果是 JSON 请求，则为 None
            - 第三个元素：文件名。从上传的文件对象或查询参数中提取，可能为 None
            - 第四个元素：文件的 Content-Type。仅在 multipart 上传时提供，其他情况为 None
    
    Raises:
        ValidationError: 当请求数据不符合 Pydantic 模型的验证规则时抛出
        JSONDecodeError: 当请求体不是有效的 JSON 格式时抛出（仅 JSON 请求）
    
    Note:
        - 布尔值字段的识别：支持 "1", "true", "yes", "on"（不区分大小写）作为 True
        - 整数字段（max_values）会自动从字符串转换为 int
        - multipart 上传时，文件字段与其他表单字段分开处理
        - octet-stream 上传时，额外参数通过 URL 查询参数传递
        - JSON 请求时，所有参数都在请求体中，不支持直接上传文件字节流
    """
    content_type = request.headers.get("content-type", "").lower()

    # 处理 multipart/form-data 格式（浏览器表单上传）
    if "multipart/form-data" in content_type:
        form = await request.form()
        # 提取除文件字段外的所有表单字段
        values: dict[str, Any] = {
            key: value
            for key, value in form.items()
            if key != "file" and not hasattr(value, "read")
        }
        
        # 将布尔值字段从字符串转换为 Python bool 类型
        for bool_key in ("include_values", "content_base64"):
            if bool_key in values:
                values[bool_key] = str(values[bool_key]).lower() in {"1", "true", "yes", "on"}
        
        # 将 max_values 字段从字符串转换为整数类型
        if "max_values" in values:
            values["max_values"] = int(values["max_values"])

        # 提取上传的文件对象及其属性
        file = form.get("file")
        file_bytes = None
        file_name = None
        file_content_type = None
        if file is not None and hasattr(file, "read"):
            file_bytes = await file.read()
            file_name = getattr(file, "filename", None)
            file_content_type = getattr(file, "content_type", None)
        return model(**values), file_bytes, file_name, file_content_type

    # 处理 application/octet-stream 格式（原始字节流上传）
    if "application/octet-stream" in content_type:
        # 从 URL 查询参数中提取额外参数
        query_values = dict(request.query_params)
        
        # 将布尔值字段从字符串转换为 Python bool 类型
        for bool_key in ("include_values", "content_base64"):
            if bool_key in query_values:
                query_values[bool_key] = str(query_values[bool_key]).lower() in {
                    "1",
                    "true",
                    "yes",
                    "on",
                }
        
        # 将 max_values 字段从字符串转换为整数类型
        if "max_values" in query_values:
            query_values["max_values"] = int(query_values["max_values"])
        
        file_name = query_values.get("file_name")
        # 读取整个请求体作为文件字节流
        return model(**query_values), await request.body(), file_name, content_type

    # 处理 application/json 格式（JSON 请求体）
    body = await request.json()
    return model(**body), None, body.get("file_name"), None


def _payload_bytes(payload: FilePayload, uploaded_bytes: bytes | None = None) -> bytes:
    """
    从载荷中获取文件的原始字节数据
    
    这是一个辅助函数，根据 payload 的不同字段优先级获取文件内容：
    1. 优先使用已上传的字节流（来自 multipart 或 octet-stream 请求）
    2. 其次从本地文件路径读取
    3. 最后从 content 字段解码（支持 base64 或文本编码）
    
    Args:
        payload: FilePayload 实例，包含文件的各种可能来源。
        uploaded_bytes: 可选，已上传的文件字节流。如果提供，直接返回。
    
    Returns:
        bytes: 文件的原始字节数据。
    
    Raises:
        ValueError: 当 payload 中没有提供任何有效的文件来源时抛出。
    
    Note:
        - 优先级：uploaded_bytes > path > content
        - content 字段可以是 base64 编码或普通文本
        - 如果是文本，会使用指定的 encoding 编码为字节（默认 UTF-8）
    """
    if uploaded_bytes is not None:
        return uploaded_bytes
    if payload.path:
        return Path(payload.path).read_bytes()
    if payload.content is not None:
        if payload.content_base64:
            return base64.b64decode(payload.content)
        return payload.content.encode(payload.encoding or "utf-8")
    raise ValueError("Provide one of: multipart file, path, or content.")


@router.post("/parse_micaps", openapi_extra=PARSE_MICAPS_OPENAPI_EXTRA)
async def parse_micaps(request: Request) -> dict[str, Any]:
    """
    解析 MICAPS 钻石4格式文件
    
    该端点接收 MICAPS 文件，解析其内容并返回结构化的气象数据。
    支持多种输入方式：multipart 文件上传、本地文件路径、base64 编码内容。
    
    请求格式：
    - multipart/form-data: 直接上传 .micaps 或 .txt 文件
    - application/json: 提供 path（本地路径）或 content（文本/base64）
    
    Args:
        request: FastAPI Request 对象，包含请求的所有信息。
    
    Returns:
        dict: 解析后的 MICAPS 数据，包括：
            - format: 固定为 "MICAPS diamond 4"
            - description: 文件描述
            - metadata: 元数据（时间、网格参数、等值线参数等）
            - coordinates: 经纬度坐标数组
            - values_included: 是否包含实际数据值
            - values: 实际网格数据（如果 include_values=True 且未超过 max_values）
    
    Raises:
        HTTPException: 状态码 400，当文件格式错误、解析失败或参数无效时抛出。
    
    Example:
        >>> # POST /parse_micaps (multipart)
        >>> # 上传文件: temperature.micaps
        >>> {
        ...     "format": "MICAPS diamond 4",
        ...     "description": "温度场",
        ...     "metadata": {...},
        ...     "coordinates": {...},
        ...     "values_included": false
        ... }
    """
    try:
        payload, uploaded_bytes, _file_name, _content_type = await _extract_payload(request, FilePayload)
        data = _payload_bytes(payload, uploaded_bytes)
        parsed = parse_micaps_diamond4_bytes(data, encoding=payload.encoding)
        return micaps_to_payload(
            parsed,
            include_values=payload.include_values,
            max_values=payload.max_values,
        )
    except (ValueError, OSError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/parse_nc", openapi_extra=PARSE_NC_OPENAPI_EXTRA)
async def parse_nc(request: Request) -> dict[str, Any]:
    """
    解析 NetCDF 格式文件
    
    该端点接收 NetCDF 文件，解析其维度、变量、坐标和属性信息。
    可以选择性地提取特定变量的数据和统计信息。
    
    请求格式：
    - multipart/form-data: 直接上传 .nc 或 .nc4 文件
    - application/json: 提供 path（本地路径）或 content（base64 编码）
    
    Args:
        request: FastAPI Request 对象。
    
    Returns:
        dict: 解析后的 NetCDF 数据，包括：
            - format: 固定为 "NetCDF"
            - attrs: 全局属性
            - dims: 维度字典（名称 -> 大小）
            - coords: 坐标变量摘要
            - variables: 数据变量摘要（包含 min/max/mean 等统计信息）
            - selected_variable: 选中的变量名（如果指定）
            - values_included: 是否包含实际数据值
            - values: 实际数据（如果满足条件）
    
    Raises:
        HTTPException: 
            - 状态码 500: 当缺少 xarray 依赖时抛出
            - 状态码 400: 当文件格式错误、变量不存在或参数无效时抛出
    
    Example:
        >>> # POST /parse_nc (JSON)
        >>> {
        ...     "path": "data/temperature.nc",
        ...     "variable": "temp",
        ...     "include_values": false
        ... }
        >>> # Response
        >>> {
        ...     "format": "NetCDF",
        ...     "variables": {"temp": {"min": -10.5, "max": 35.2, ...}},
        ...     ...
        ... }
    """
    try:
        payload, uploaded_bytes, _file_name, _content_type = await _extract_payload(request, NetcdfPayload)
        if uploaded_bytes is not None:
            return parse_netcdf_bytes(
                uploaded_bytes,
                variable=payload.variable,
                include_values=payload.include_values,
                max_values=payload.max_values,
            )
        if payload.path:
            return parse_netcdf_path(
                payload.path,
                variable=payload.variable,
                include_values=payload.include_values,
                max_values=payload.max_values,
            )
        if payload.content is not None and payload.content_base64:
            return parse_netcdf_bytes(
                base64.b64decode(payload.content),
                variable=payload.variable,
                include_values=payload.include_values,
                max_values=payload.max_values,
            )
        raise ValueError("NetCDF requests require a multipart file, path, or base64 content.")
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except (ValueError, OSError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/evaluate")
async def evaluate(payload: EvaluatePayload) -> dict[str, Any]:
    """
    计算预报评估指标
    
    该端点接收观测值和预报值，计算多种统计指标来评估预报的准确性。
    这是一个无状态的端点，不会将结果存储到数据库中。
    
    支持的指标：
    - MAE (Mean Absolute Error): 平均绝对误差
    - RMSE (Root Mean Square Error): 均方根误差
    - CORR (Correlation): 相关系数
    - TS (Threat Score): 威胁评分
    - 其他 contingency table 指标
    
    Args:
        payload: EvaluatePayload 实例，包含：
            - observed: 观测值数组
            - forecast: 预报值数组（必须与观测值长度相同）
            - metrics: 可选，要计算的指标列表
            - threshold: 事件阈值（用于 TS 计算）
            - missing_values: 缺失值标记列表
    
    Returns:
        dict: 包含所有计算的评估指标的字典，例如：
            {
                "mae": 1.23,
                "rmse": 1.56,
                "corr": 0.95,
                "ts": 0.78,
                ...
            }
    
    Raises:
        HTTPException: 状态码 400，当输入数据无效或长度不匹配时抛出。
    
    Example:
        >>> # POST /evaluate
        >>> {
        ...     "observed": [10.5, 12.3, 11.8],
        ...     "forecast": [10.2, 12.5, 11.5],
        ...     "metrics": ["mae", "rmse"]
        ... }
        >>> # Response
        >>> {"mae": 0.23, "rmse": 0.27}
    """
    try:
        return evaluate_metrics(
            observed=payload.observed,
            forecast=payload.forecast,
            metrics=payload.metrics,
            threshold=payload.threshold,
            missing_values=payload.missing_values,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/ingest", openapi_extra=FILES_INGEST_OPENAPI_EXTRA)
async def ingest_file(
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    入库气象数据文件
    
    该端点是文件处理的核心功能，不仅解析文件，还将结果存储到数据库中，
    创建分析案例记录，并更新业务记忆。适用于需要持久化存储和后续检索的场景。
    
    工作流程：
    1. 提取请求中的文件和元数据
    2. 检测文件类型（MICAPS 或 NetCDF）
    3. 存储文件到磁盘（基于校验和去重）
    4. 解析文件内容
    5. 创建文件记录、解析结果记录、分析案例记录
    6. 更新业务记忆（记录最近处理的文件）
    7. 返回完整的入库结果
    
    Args:
        request: FastAPI Request 对象。
        db: SQLAlchemy 数据库会话，通过依赖注入提供。
    
    Returns:
        dict: 包含入库结果的字典，包括：
            - session_id: 会话 ID
            - file_id: 文件记录 ID
            - parse_result_id: 解析结果 ID
            - case_id: 分析案例 ID
            - file_type: 文件类型（'micaps' 或 'netcdf'）
            - file_name: 文件名
            - summary: 文件摘要信息
            - parsed: 完整的解析结果
    
    Raises:
        AppError: 当没有提供任何有效的文件来源时抛出。
        HTTPException: 状态码 400，当文件格式错误或参数无效时抛出。
    
    Example:
        >>> # POST /files/ingest (multipart)
        >>> # 上传文件: temperature.nc
        >>> # 额外字段: session_id="session_123", question="分析温度场"
        >>> {
        ...     "session_id": "session_123",
        ...     "file_id": "file_456",
        ...     "parse_result_id": "parse_789",
        ...     "case_id": "case_012",
        ...     "file_type": "netcdf",
        ...     "summary": {...}
        ... }
    """
    try:
        payload, uploaded_bytes, file_name, content_type = await _extract_payload(request, IngestPayload)
        service = FileIngestService(db)
        if uploaded_bytes is not None:
            result = service.ingest_bytes(
                data=uploaded_bytes,
                file_name=file_name or payload.file_name or "upload.bin",
                content_type=content_type,
                session_id=payload.session_id,
                user_id=payload.user_id,
                question=payload.question,
                variable=payload.variable,
                encoding=payload.encoding,
                include_values=payload.include_values,
                max_values=payload.max_values,
            )
        elif payload.path:
            result = service.ingest_path(
                path=payload.path,
                session_id=payload.session_id,
                user_id=payload.user_id,
                question=payload.question,
                variable=payload.variable,
                encoding=payload.encoding,
                include_values=payload.include_values,
                max_values=payload.max_values,
            )
        elif payload.content is not None:
            data = decode_payload_content(payload.content, payload.content_base64, payload.encoding)
            result = service.ingest_bytes(
                data=data,
                file_name=payload.file_name or "content.txt",
                session_id=payload.session_id,
                user_id=payload.user_id,
                question=payload.question,
                variable=payload.variable,
                encoding=payload.encoding,
                include_values=payload.include_values,
                max_values=payload.max_values,
                source="content",
            )
        else:
            raise AppError("Provide one of: multipart file, path, or content.")
        ContextMemoryService(db).remember_active_file(
            session_id=result["session_id"],
            user_id=payload.user_id,
            artifacts=_ingest_artifacts(result),
        )
        return result
    except AppError:
        raise
    except (ValueError, OSError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/evaluations")
def create_evaluation(
    payload: EvaluationCreatePayload,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    创建预报评估并保存结果
    
    该端点与 /evaluate 类似，但会将评估结果存储到数据库中，
    创建分析案例记录，并记录用户的评估偏好。适用于需要持久化存储的场景。
    
    Args:
        payload: EvaluationCreatePayload 实例，包含：
            - observed: 观测值数组
            - forecast: 预报值数组
            - metrics: 可选，要计算的指标列表
            - threshold: 事件阈值
            - missing_values: 缺失值标记列表
            - session_id: 可选，会话 ID
            - user_id: 可选，用户 ID
            - question: 可选，用户问题
        db: SQLAlchemy 数据库会话。
    
    Returns:
        dict: 包含评估结果的字典，包括：
            - session_id: 会话 ID
            - evaluation_id: 评估运行记录 ID
            - case_id: 分析案例 ID
            - 各种评估指标的值（mae、rmse、corr、ts 等）
    
    Raises:
        HTTPException: 状态码 400，当输入数据无效时抛出。
    
    Example:
        >>> # POST /evaluations
        >>> {
        ...     "observed": [10.5, 12.3, 11.8],
        ...     "forecast": [10.2, 12.5, 11.5],
        ...     "session_id": "session_123",
        ...     "question": "评估温度预报准确性"
        ... }
        >>> # Response
        >>> {
        ...     "session_id": "session_123",
        ...     "evaluation_id": "eval_456",
        ...     "case_id": "case_789",
        ...     "mae": 0.23,
        ...     "rmse": 0.27
        ... }
    """
    try:
        result = EvaluationService(db).evaluate_and_save(
            observed=payload.observed,
            forecast=payload.forecast,
            metrics=payload.metrics,
            threshold=payload.threshold,
            missing_values=payload.missing_values,
            session_id=payload.session_id,
            user_id=payload.user_id,
            question=payload.question,
        )
        ContextMemoryService(db).remember_active_evaluation(
            session_id=result["session_id"],
            user_id=payload.user_id,
            artifacts={
                "evaluation_id": result["evaluation_id"],
                "evaluation_result": {
                    key: value
                    for key, value in result.items()
                    if key not in {"session_id", "evaluation_id", "case_id"}
                },
            },
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/memory")
def get_session_memory(
    session_id: str,
    user_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    获取会话的业务记忆列表
    
    查询指定会话下的所有记忆记录，可以选择性地过滤特定用户的记忆。
    用于在对话开始时加载用户的偏好和历史状态。
    
    Args:
        session_id: 会话 ID，从 URL 路径参数中获取。
        user_id: 可选，用户 ID，从查询参数中获取。如果提供，仅返回该用户的记忆。
        db: SQLAlchemy 数据库会话。
    
    Returns:
        dict: 包含记忆列表的字典，包括：
            - session_id: 会话 ID
            - user_id: 用户 ID（可能为 None）
            - memories: 记忆记录列表，每个记忆包含 id、memory_type、key、value、updated_at
    
    Example:
        >>> # GET /sessions/session_123/memory?user_id=user_456
        >>> {
        ...     "session_id": "session_123",
        ...     "user_id": "user_456",
        ...     "memories": [
        ...         {
        ...             "id": "mem_001",
        ...             "memory_type": "evaluation_preference",
        ...             "key": "last_threshold",
        ...             "value": {"threshold": 0.1},
        ...             "updated_at": "2024-01-01T00:00:00"
        ...         }
        ...     ]
        ... }
    """
    return MemoryService(db).list(session_id, user_id=user_id)


@router.get("/sessions/{session_id}/context")
def get_session_context(
    session_id: str,
    user_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ContextMemoryService(db).get(session_id, user_id=user_id)


@router.post("/sessions/{session_id}/context/clear")
def clear_session_context(
    session_id: str,
    user_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ContextMemoryService(db).clear(session_id, user_id=user_id)


@router.post("/memory")
def write_memory(
    payload: MemoryWritePayload,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    写入或更新业务记忆
    
    将用户的偏好设置或状态信息保存到数据库中。如果相同 session_id、
    user_id、memory_type 和 key 的记忆已存在，则更新其值。
    
    Args:
        payload: MemoryWritePayload 实例，包含：
            - session_id: 可选，会话 ID
            - user_id: 可选，用户 ID
            - memory_type: 记忆类型（如 'preference'、'last_file' 等）
            - key: 记忆键名
            - value: 记忆值（字典）
        db: SQLAlchemy 数据库会话。
    
    Returns:
        dict: 包含记忆信息的字典，包括 id、session_id、user_id、memory_type、key、value。
    
    Example:
        >>> # POST /memory
        >>> {
        ...     "session_id": "session_123",
        ...     "user_id": "user_456",
        ...     "memory_type": "evaluation_preference",
        ...     "key": "last_threshold",
        ...     "value": {"threshold": 0.1}
        ... }
        >>> # Response
        >>> {
        ...     "id": "mem_001",
        ...     "session_id": "session_123",
        ...     "key": "last_threshold",
        ...     "value": {"threshold": 0.1}
        ... }
    """
    return MemoryService(db).write(
        session_id=payload.session_id,
        user_id=payload.user_id,
        memory_type=payload.memory_type,
        key=payload.key,
        value=payload.value,
    )


@router.post("/knowledge/ingest", openapi_extra=KNOWLEDGE_INGEST_OPENAPI_EXTRA, response_model=None)
async def ingest_knowledge(
    request: Request,
    service: KnowledgeService = Depends(get_knowledge_service),
) -> dict[str, Any]:
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise AppError("A multipart file field is required.", status_code=400, code="file_required")
    data = await upload.read()
    file_name = getattr(upload, "filename", None) or "knowledge.txt"
    return service.ingest_bytes(
        data=data,
        file_name=file_name,
        title=_clean_form_text(form.get("title")),
        source=_clean_form_text(form.get("source")),
        tags=_clean_form_tags(form.get("tags")),
        encoding=_clean_form_text(form.get("encoding")),
    )


@router.post("/knowledge/search")
def search_knowledge(
    payload: KnowledgeSearchPayload,
    service: KnowledgeService = Depends(get_knowledge_service),
) -> dict[str, Any]:
    return service.search(query=payload.query, top_k=payload.top_k, strict=True)


@router.get("/knowledge/documents")
def list_knowledge_documents(
    service: KnowledgeService = Depends(get_knowledge_service),
) -> dict[str, Any]:
    return service.list_documents()


@router.delete("/knowledge/documents/{document_id}")
def delete_knowledge_document(
    document_id: str,
    service: KnowledgeService = Depends(get_knowledge_service),
) -> dict[str, Any]:
    return service.delete_document(document_id)


@router.post("/knowledge/reindex")
def reindex_knowledge(
    service: KnowledgeService = Depends(get_knowledge_service),
) -> dict[str, Any]:
    return service.reindex()


@router.post("/cases/search")
def search_cases(
    payload: CaseSearchPayload,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    搜索历史气象案例
    
    根据查询字符串在案例数据库中搜索相似的案例。支持按案例类型、
    会话和用户进行过滤，返回按相关性排序的结果列表。
    
    Args:
        payload: CaseSearchPayload 实例，包含：
            - query: 搜索查询字符串
            - session_id: 可选，会话 ID
            - user_id: 可选，用户 ID
            - case_type: 可选，案例类型过滤器（'micaps'、'netcdf'、'evaluation'）
            - top_k: 返回的最相关案例数量（默认 5）
        db: SQLAlchemy 数据库会话。
    
    Returns:
        dict: 包含搜索结果的字典，包括：
            - query: 原始查询字符串
            - results: 案例列表，每个案例包含 case_id、case_type、title、score、
                      keywords、payload、created_at
    
    Example:
        >>> # POST /cases/search
        >>> {
        ...     "query": "台风降水预报",
        ...     "case_type": "micaps",
        ...     "top_k": 3
        ... }
        >>> # Response
        >>> {
        ...     "query": "台风降水预报",
        ...     "results": [
        ...         {
        ...             "case_id": "case_001",
        ...             "case_type": "micaps",
        ...             "title": "MICAPS analysis: 台风降水",
        ...             "score": 0.95,
        ...             "keywords": ["MICAPS", "diamond 4", "grid", "24"],
        ...             "payload": {...},
        ...             "created_at": "2024-01-01T00:00:00"
        ...         }
        ...     ]
        ... }
    """
    return CaseSearchService(db).search(
        query=payload.query,
        session_id=payload.session_id,
        user_id=payload.user_id,
        case_type=payload.case_type,
        top_k=payload.top_k,
    )


@router.post("/reports/micaps")
def build_micaps_report_context(
    payload: ReportContextPayload,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    构建 MICAPS 文件分析简报的 LLM 提示上下文
    
    该端点从数据库中获取 MICAPS 文件的解析结果，结合用户问题、知识库引用
    和历史案例，构建用于生成天气简报的完整 LLM 提示上下文。
    
    Args:
        payload: ReportContextPayload 实例，包含：
            - session_id: 可选，会话 ID
            - parse_result_id: 必需，解析结果 ID
            - question: 可选，用户问题
            - knowledge_refs: 可选，知识库引用列表
            - case_results: 可选，历史案例检索结果列表
        db: SQLAlchemy 数据库会话。
    
    Returns:
        dict: 包含报告上下文的字典，包括：
            - report_id: 新创建的报告记录 ID
            - llm_context: LLM 提示上下文字典，包含 file_summary、knowledge_refs、
                          case_results、llm_instructions 等
    
    Raises:
        HTTPException: 状态码 400，当 parse_result_id 未提供时抛出。
    
    Example:
        >>> # POST /reports/micaps
        >>> {
        ...     "parse_result_id": "parse_123",
        ...     "question": "请分析今天的降水情况",
        ...     "knowledge_refs": [{"content": "降水等级标准..."}],
        ...     "case_results": [{"title": "类似降水过程..."}]
        ... }
        >>> # Response
        >>> {
        ...     "report_id": "report_456",
        ...     "llm_context": {
        ...         "question": "请分析今天的降水情况",
        ...         "file_summary": {...},
        ...         "knowledge_refs": [...],
        ...         "case_results": [...],
        ...         "llm_instructions": [...]
        ...     }
        ... }
    """
    if not payload.parse_result_id:
        raise HTTPException(status_code=400, detail="parse_result_id is required.")
    return ReportContextService(db).build_micaps_context(
        session_id=payload.session_id,
        parse_result_id=payload.parse_result_id,
        question=payload.question,
        knowledge_refs=payload.knowledge_refs,
        case_results=payload.case_results,
    )


@router.post("/reports/nc")
def build_nc_report_context(
    payload: ReportContextPayload,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    构建 NetCDF 文件解释的 LLM 提示上下文
    
    该端点从数据库中获取 NetCDF 文件的解析结果，结合用户问题和历史案例，
    构建用于生成数据解释报告的 LLM 提示上下文。
    
    Args:
        payload: ReportContextPayload 实例，包含：
            - session_id: 可选，会话 ID
            - parse_result_id: 必需，解析结果 ID
            - question: 可选，用户问题
            - case_results: 可选，历史案例检索结果列表
        db: SQLAlchemy 数据库会话。
    
    Returns:
        dict: 包含报告上下文的字典，结构与 /reports/micaps 类似，
             但 llm_context 中包含的是 netcdf_summary。
    
    Raises:
        HTTPException: 状态码 400，当 parse_result_id 未提供时抛出。
    
    Example:
        >>> # POST /reports/nc
        >>> {
        ...     "parse_result_id": "parse_789",
        ...     "question": "请解释这个NetCDF文件的内容"
        ... }
        >>> # Response
        >>> {
        ...     "report_id": "report_012",
        ...     "llm_context": {
        ...         "netcdf_summary": {...},
        ...         "llm_instructions": [...]
        ...     }
        ... }
    """
    if not payload.parse_result_id:
        raise HTTPException(status_code=400, detail="parse_result_id is required.")
    return ReportContextService(db).build_nc_context(
        session_id=payload.session_id,
        parse_result_id=payload.parse_result_id,
        question=payload.question,
        knowledge_refs=payload.knowledge_refs,
        case_results=payload.case_results,
    )


@router.post("/reports/evaluation")
def build_evaluation_report_context(
    payload: ReportContextPayload,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    构建预报评估报告的 LLM 提示上下文
    
    该端点从数据库中获取预报评估的结果，结合用户问题和历史案例，
    构建用于生成预报质量分析报告的 LLM 提示上下文。
    
    Args:
        payload: ReportContextPayload 实例，包含：
            - session_id: 可选，会话 ID
            - evaluation_id: 必需，评估运行 ID
            - question: 可选，用户问题
            - case_results: 可选，历史案例检索结果列表
        db: SQLAlchemy 数据库会话。
    
    Returns:
        dict: 包含报告上下文的字典，包括：
            - report_id: 新创建的报告记录 ID
            - llm_context: LLM 提示上下文字典，包含 evaluation_result、
                          case_results、llm_instructions 等
    
    Raises:
        HTTPException: 状态码 400，当 evaluation_id 未提供时抛出。
    
    Example:
        >>> # POST /reports/evaluation
        >>> {
        ...     "evaluation_id": "eval_345",
        ...     "question": "请分析这次预报的准确性"
        ... }
        >>> # Response
        >>> {
        ...     "report_id": "report_678",
        ...     "llm_context": {
        ...         "evaluation_result": {"mae": 0.23, "rmse": 0.27, ...},
        ...         "llm_instructions": [...]
        ...     }
        ... }
    """
    if not payload.evaluation_id:
        raise HTTPException(status_code=400, detail="evaluation_id is required.")
    return ReportContextService(db).build_evaluation_context(
        session_id=payload.session_id,
        evaluation_id=payload.evaluation_id,
        question=payload.question,
        knowledge_refs=payload.knowledge_refs,
        case_results=payload.case_results,
    )

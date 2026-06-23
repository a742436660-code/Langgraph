from __future__ import annotations
"""
FastAPI 应用主入口模块

本模块是气象计算 API 服务的主入口点，负责：
1. 创建和配置 FastAPI 应用实例
2. 注册路由和中间件
3. 管理应用生命周期（启动和关闭）
4. 配置全局异常处理
5. 记录请求日志

该 API 为 Dify 平台提供气象领域的后端支持，包括：
- 硬计算功能（如 MICAPS 和 NetCDF 文件解析）
- 文件入库和管理
- 业务记忆存储和检索
- 案例检索
- 报告上下文构建
"""

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from meteo_api.api.routes import router
from meteo_api.core.config import get_settings
from meteo_api.core.database import init_db
from meteo_api.core.errors import AppError, app_error_handler


# 获取应用配置
# 从环境变量或配置文件中加载设置，如数据库连接、应用名称等
settings = get_settings()
STATIC_DIR = Path(__file__).resolve().parent / "static"
# 创建日志记录器
# 用于记录应用运行时的信息和错误
logger = logging.getLogger("meteo_api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """
    应用生命周期管理器
    
    这是一个异步上下文管理器，在 FastAPI 应用启动和关闭时执行特定操作。
    使用 @asynccontextmanager 装饰器将传统的 startup/shutdown 事件合并为一个函数。
    
    启动阶段（yield 之前）：
    - 如果配置允许，自动创建数据库表
    - 可以添加其他初始化逻辑，如缓存预热、连接池初始化等
    
    关闭阶段（yield 之后）：
    - 可以添加清理逻辑，如关闭数据库连接、释放资源等
    
    Args:
        _app: FastAPI 应用实例（未使用，但必须作为参数）
        
    Yields:
        None: 在 yield 处暂停，等待应用运行。应用关闭后继续执行清理代码。
        
    Example:
        应用启动流程：
        1. uvicorn 启动服务器
        2. 调用 lifespan 函数的启动部分
        3. 初始化数据库表（如果配置允许）
        4. 开始接收 HTTP 请求
        
        应用关闭流程：
        1. 接收到关闭信号（如 Ctrl+C）
        2. 停止接收新请求
        3. 等待现有请求完成
        4. 执行 lifespan 函数的清理部分
        5. 完全关闭服务器
    """
    if settings.auto_create_tables:
        init_db()
    yield


# 创建 FastAPI 应用实例
# 配置应用的基本信息，这些信息会显示在自动生成的 API 文档中
app = FastAPI(
    title=settings.app_name,  # 应用标题，显示在 Swagger UI 顶部
    description=(
        "Dify-facing meteorological LLM application backend for hard "
        "calculation, file ingestion, business memory, case retrieval, and report context."
    ),  # 应用描述，说明 API 的用途和功能
    version=settings.app_version,  # 应用版本号
    lifespan=lifespan,  # 注册生命周期管理器
)
# 注册全局异常处理器
# 当应用中抛出 AppError 时，会自动使用 app_error_handler 处理
# 这确保了所有错误都以统一的格式返回给客户端
app.add_exception_handler(AppError, app_error_handler)
# 注册 API 路由
# 将所有定义在 router 中的端点添加到应用中
# router 包含了所有的 API 端点（如 /parse/micaps、/evaluate 等）
app.include_router(router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/app", include_in_schema=False)
def workbench_app() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.middleware("http")
async def request_log_middleware(request: Request, call_next):
    """
    HTTP 请求日志中间件
    
    这是一个 FastAPI 中间件，拦截所有 HTTP 请求和响应，记录请求的详细信息。
    主要用于监控 API 使用情况、性能分析和故障排查。
    
    中间件工作流程：
    1. 记录请求开始时间
    2. 调用下一个处理程序（可以是其他中间件或实际的路由处理函数）
    3. 等待响应返回
    4. 计算请求处理耗时
    5. 如果启用了请求日志，记录请求方法、路径、状态码和耗时
    6. 返回响应给客户端
    
    日志格式示例：
    "POST /parse/micaps -> 200 125.3ms"
    表示一个 POST 请求到 /parse/micaps 端点，返回状态码 200，耗时 125.3 毫秒
    
    Args:
        request: FastAPI 请求对象，包含请求方法、URL、头部等信息
        call_next: 调用链中的下一个处理程序（函数）
        
    Returns:
        Response: 处理后的响应对象，原样返回给客户端
        
    Note:
        - 只有在 settings.request_log_enabled 为 True 时才会记录日志
        - 使用 time.perf_counter() 获得高精度的时间测量
        - 耗时以毫秒（ms）为单位记录，保留一位小数
        - 日志级别为 INFO，适合生产环境的常规日志记录
    """
    started = time.perf_counter()
    response = await call_next(request)
    if settings.request_log_enabled:
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "%s %s -> %s %.1fms",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
    return response

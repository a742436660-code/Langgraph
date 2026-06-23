from __future__ import annotations
"""
Pydantic 数据模型定义模块

本模块定义了 API 请求和响应的数据验证模型，使用 Pydantic 库实现。
这些模型用于：
1. 自动验证请求参数的类型和格式
2. 生成 API 文档（Swagger/OpenAPI）
3. 提供清晰的接口契约.

它本身不解析文件、不算指标、不存数据库，只是告诉 FastAPI：

这个接口应该接收哪些字段
这些字段是什么类型
哪些字段可选
默认值是什么
数值范围有没有限制

主要包含以下几类模型：
- 文件处理相关：FilePayload, NetcdfPayload, IngestPayload
- 预报评估相关：EvaluatePayload, EvaluationCreatePayload
- 业务记忆相关：MemoryWritePayload
- 案例检索相关：CaseSearchPayload
- 报告上下文相关：ReportContextPayload
"""

from typing import Any

from pydantic import BaseModel, Field


class FilePayload(BaseModel):
    """
    通用文件处理请求载荷
    
    这是处理文件上传的基础模型，支持多种文件输入方式：
    1. 服务器本地文件路径（适用于 Dify 和 API 共享存储卷的场景）
    2. 原始文本内容（适用于 MICAPS 等文本格式文件）
    3. Base64 编码的内容（适用于二进制文件上传）
    
    Attributes:
        path: 服务器本地文件的路径。当 Dify 和此 API 共享存储卷时使用。
              如果提供，将直接从该路径读取文件，无需上传。
        content: 文件的原始内容。对于 MICAPS 文件是文本内容，
                对于其他文件可能是 base64 编码的内容（当 content_base64=true 时）。
        content_base64: 标识 content 字段是否为 base64 编码。
                       True 表示需要先解码，False 表示直接使用。
        encoding: 文件的字符编码。对于文本文件（如 MICAPS），
                 可以指定编码以正确解析。如果为 None，则自动检测。
        include_values: 是否在响应中包含文件的实际数据值。
                       对于大型文件，可能需要设置为 False 以减少响应大小。
        max_values: 允许返回的最大数据值数量。当实际数据量超过此值时，
                   即使 include_values=True 也会省略数据值。
                   默认值为 10000，最小值为 1。
    """
    path: str | None = Field(
        default=None,
        description="Path to a server-local file. Useful when Dify and this API share a volume.",
    )
    content: str | None = Field(
        default=None,
        description="Raw text content for MICAPS, or base64 content when content_base64=true.",
    )
    content_base64: bool = Field(default=False)
    encoding: str | None = Field(default=None)
    include_values: bool = Field(default=False)
    max_values: int = Field(default=10000, ge=1)


class NetcdfPayload(FilePayload):
    """
    NetCDF 文件处理请求载荷
    
    继承自 FilePayload，添加了 NetCDF 特有的参数。
    用于处理 NetCDF 格式的气象数据文件。
    
    Attributes:
        variable: 可选，指定要提取数据的变量名。NetCDF 文件可能包含多个
                 变量（如温度、湿度、风速等）。如果指定，响应中将包含
                 该变量的详细信息和可选的实际数据值。
                 如果不指定，只返回文件的元数据和结构信息。
    """
    variable: str | None = Field(default=None)


class EvaluatePayload(BaseModel):
    """
    预报评估请求载荷
    
    用于计算气象预报的准确性指标，通过对比观测值和预报值来评估预报质量。
    支持多种评估指标，如均方根误差（RMSE）、平均绝对误差（MAE）、
    威胁评分（TS）等。
    
    Attributes:
        observed: 观测值数组。可以是一维平面数组或嵌套的多维数组。
                 这些是实际测量到的气象数据，作为评估的基准。
        forecast: 预报值数组。必须与观测值具有相同的扁平化长度。
                 这些是气象模型预测的数据，需要与观测值进行对比。
        metrics: 可选，要计算的评估指标列表。支持的指标包括：
                - 'rmse': 均方根误差
                - 'mae': 平均绝对误差
                - 'bias': 偏差
                - 'ts': 威胁评分（Threat Score）
                如果为 None，则计算所有支持的指标。
        threshold: 事件阈值，用于 TS（威胁评分）计算。
                  例如，在降水评估中，可以设置阈值为 0.1mm，
                  只有超过此值的才被视为有效事件。默认值为 0.1。
        missing_values: 缺失值的标记列表。这些数据点将在评估中被忽略。
                       常见的缺失值标记包括 9999.0、-9999.0 等。
                       默认为 [9999.0, -9999.0]。
    """
    observed: Any = Field(description="Observed values as a flat or nested numeric array.")
    forecast: Any = Field(description="Forecast values with the same flattened length.")
    metrics: list[str] | None = Field(default=None)
    threshold: float = Field(default=0.1, description="Event threshold used by TS.")
    missing_values: list[float] = Field(default_factory=lambda: [9999.0, -9999.0])


class IngestPayload(NetcdfPayload):
    """
    数据入库请求载荷
    
    继承自 NetcdfPayload，添加了会话和用户相关的元数据字段。
    用于将解析后的气象数据存储到数据库中，并与特定的会话或用户关联。
    
    Attributes:
        session_id: 会话 ID，用于将数据与特定的对话会话关联。
                   可以为 None，表示不关联特定会话。
        user_id: 用户 ID，用于将数据与特定用户关联。
                可以为 None，表示不关联特定用户。
        question: 用户的原始问题或查询内容。用于记录数据入库的上下文。
        file_name: 原始文件名。用于标识数据来源。
    """
    session_id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)
    question: str | None = Field(default=None)
    file_name: str | None = Field(default=None)


class EvaluationCreatePayload(EvaluatePayload):
    """
    评估结果创建请求载荷
    
    继承自 EvaluatePayload，添加了会话和用户相关的元数据字段。
    用于将评估结果存储到数据库中，并与特定的会话或用户关联。
    
    Attributes:
        session_id: 会话 ID，用于将评估结果与特定的对话会话关联。
        user_id: 用户 ID，用于将评估结果与特定用户关联。
        question: 用户的原始问题或查询内容。用于记录评估的上下文。
    """
    session_id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)
    question: str | None = Field(default=None)


class MemoryWritePayload(BaseModel):
    """
    业务记忆写入请求载荷
    
    用于存储用户的偏好设置、历史记录或其他需要长期保存的信息。
    这些记忆数据可以在后续的对话中被检索和使用，提供个性化的服务。
    
    Attributes:
        session_id: 会话 ID，用于将记忆与特定的对话会话关联。
                   可以为 None，表示全局记忆或不关联特定会话。
        user_id: 用户 ID，用于将记忆与特定用户关联。
                可以为 None，表示全局记忆或不关联特定用户。
        memory_type: 记忆类型，描述记忆的用途。常见类型包括：
                    - 'preference': 用户偏好设置
                    - 'history': 历史操作记录
                    - 'context': 上下文信息
                    默认值为 'preference'。
        key: 记忆的键名，用于唯一标识和检索该条记忆。
            应该是简洁且具有描述性的字符串。
        value: 记忆的值，可以是任意结构的字典。
              存储实际的业务数据，如用户偏好、配置信息等。
    """
    session_id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)
    memory_type: str = Field(default="preference")
    key: str
    value: dict[str, Any]


class CaseSearchPayload(BaseModel):
    """
    案例检索请求载荷
    
    用于在历史案例数据库中搜索相似的气象案例。
    这对于天气预报员参考历史类似情况非常有用。
    
    Attributes:
        query: 搜索查询字符串。可以是自然语言描述、关键词或技术术语。
              系统会使用语义搜索找到最相关的案例。
        session_id: 会话 ID，用于记录搜索操作的上下文。
        user_id: 用户 ID，用于记录是谁执行了搜索。
        case_type: 可选，案例类型过滤器。可以限制搜索特定类型的案例，
                  如 'typhoon'（台风）、'rainstorm'（暴雨）等。
                  如果为 None，则搜索所有类型的案例。
        top_k: 返回的最相关案例数量。必须在 1 到 20 之间。
              默认值为 5。较大的值会返回更多结果，但可能降低相关性。
    """
    query: str
    session_id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)
    case_type: str | None = Field(default=None)
    top_k: int = Field(default=5, ge=1, le=20)


class KnowledgeSearchPayload(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)


class ReportContextPayload(BaseModel):
    """
    报告上下文构建请求载荷
    
    用于收集和组织生成气象报告所需的各种上下文信息。
    这些信息会被整合成完整的报告，提供给用户或预报员。
    
    Attributes:
        session_id: 会话 ID，用于将报告与会话关联。
        parse_result_id: 可选，文件解析结果的 ID。指向之前解析的
                        MICAPS 或 NetCDF 文件的存储记录。
        evaluation_id: 可选，评估结果的 ID。指向之前计算的
                      预报评估结果的存储记录。
        question: 用户的原始问题或报告需求描述。
        knowledge_refs: 知识库引用列表。包含从知识库中检索的相关文档或资料，
                       用于支撑报告的分析和结论。每个元素是一个字典，
                       包含引用的具体内容和元数据。
        case_results: 案例检索结果列表。包含从历史案例库中找到的相似案例，
                     用于参考和对比分析。每个元素是一个字典，
                     包含案例的详细信息和相似度评分。
    """
    session_id: str | None = Field(default=None)
    parse_result_id: str | None = Field(default=None)
    evaluation_id: str | None = Field(default=None)
    question: str | None = Field(default=None)
    knowledge_refs: list[dict[str, Any]] = Field(default_factory=list)
    case_results: list[dict[str, Any]] = Field(default_factory=list)


class ChatPayload(BaseModel):
    """
    LangGraph 统一聊天入口请求载荷。

    该模型把原来 Dify 工作流中分散的用户问题、文件输入、评估数组和
    知识库引用收敛到一个接口，由 LangGraph 根据输入内容决定后续流程。
    """
    message: str = Field(min_length=1, description="User question or instruction.")
    session_id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)

    path: str | None = Field(default=None)
    content: str | None = Field(default=None)
    content_base64: bool = Field(default=False)
    file_name: str | None = Field(default=None)
    variable: str | None = Field(default=None)
    encoding: str | None = Field(default=None)
    include_values: bool = Field(default=False)
    max_values: int = Field(default=10000, ge=1)

    observed: Any | None = Field(default=None)
    forecast: Any | None = Field(default=None)
    metrics: list[str] | None = Field(default=None)
    threshold: float = Field(default=0.1)
    missing_values: list[float] = Field(default_factory=lambda: [9999.0, -9999.0])

    knowledge_refs: list[dict[str, Any]] = Field(default_factory=list)
    top_k: int = Field(default=5, ge=1, le=20)


class ParseResultChatPayload(BaseModel):
    message: str = Field(min_length=1, description="User question or instruction.")
    parse_result_id: str = Field(min_length=1)
    session_id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)
    top_k: int = Field(default=5, ge=1, le=20)


class ChatResponse(BaseModel):
    """LangGraph 统一聊天入口响应。"""
    session_id: str
    route: str
    answer: str
    artifacts: dict[str, Any] = Field(default_factory=dict)

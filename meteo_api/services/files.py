from __future__ import annotations
"""
文件处理服务模块

本模块提供气象数据文件的入库和处理功能，包括：
1. MICAPS 钻石4格式文件的解析和存储
2. NetCDF 格式文件的解析和存储
3. 文件类型自动检测（基于扩展名和内容）
4. 文件去重（基于 SHA256 校验和）
5. 解析结果存储到数据库
6. 创建分析案例记录
7. 更新业务记忆（记录最近处理的文件）

该服务是 API 的核心功能之一，负责将用户上传的气象数据文件
转换为结构化信息并持久化存储，供后续的分析和报告生成使用。
"""

import base64
import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from meteo_api.core.config import get_settings
from meteo_api.core.errors import AppError
from meteo_api.micaps import micaps_to_payload, parse_micaps_diamond4_bytes
from meteo_api.netcdf import parse_netcdf_bytes
from meteo_api.repositories import AnalysisCaseRepository, FileRepository, MemoryRepository, SessionRepository


# MICAPS 文件常见的扩展名集合
# .micaps: 标准扩展名
# .000: MICAPS 常用扩展名（表示时效）
# .txt: 文本格式
# .dat: 数据文件格式
MICAPS_EXTENSIONS = {".micaps", ".000", ".txt", ".dat"}
# NetCDF 文件常见的扩展名集合
# .nc: 标准 NetCDF 扩展名
# .nc4: NetCDF-4 格式
# .cdf: Common Data Format
NETCDF_EXTENSIONS = {".nc", ".nc4", ".cdf"}


def decode_payload_content(content: str, content_base64: bool, encoding: str | None) -> bytes:
    """
    解码请求载荷中的文件内容
    
    根据内容是否为 base64 编码，将其转换为原始字节数据。
    这是处理 HTTP 上传文件的第一步。
    
    Args:
        content: 文件内容字符串。可能是 base64 编码的字符串或原始文本。
        content_base64: 标识 content 是否为 base64 编码。
                       True 表示需要 base64 解码，False 表示直接编码为字节。
        encoding: 文本编码名称。当 content_base64=False 时使用，
                 将文本字符串编码为字节。如果为 None，默认使用 UTF-8。
        
    Returns:
        bytes: 解码后的原始字节数据，可用于后续的文件类型检测和解析。
        
    Example:
        >>> # Base64 编码的文件
        >>> data = decode_payload_content("SGVsbG8=", True, None)
        >>> print(data)  # b'Hello'
        
        >>> # 普通文本
        >>> data = decode_payload_content("Hello", False, "utf-8")
        >>> print(data)  # b'Hello'
    """
    if content_base64:
        return base64.b64decode(content)
    return content.encode(encoding or "utf-8")


def detect_file_type(file_name: str | None, data: bytes) -> str:
    """
    检测文件类型（MICAPS 或 NetCDF）
    
    通过多种策略判断文件类型，按优先级从高到低：
    1. 文件扩展名匹配（最可靠）
    2. 文件头魔数（Magic Number）检测
    3. 文件内容前缀匹配
    
    检测逻辑：
    - 首先检查文件扩展名是否在已知列表中
    - 对于 NetCDF：检查是否以 "CDF" 或 HDF5 魔数开头
    - 对于 MICAPS：检查文件开头是否包含 "diamond 4"
    - 如果都无法识别，抛出异常
    
    Args:
        file_name: 文件名（可选）。用于提取扩展名进行判断。
                  可以为 None，此时仅依赖内容检测。
        data: 文件的原始字节数据。至少需要前 256 字节用于内容检测。
        
    Returns:
        str: 检测到的文件类型，可能的值：
            - 'netcdf': NetCDF 格式文件
            - 'micaps': MICAPS 钻石4格式文件
            
    Raises:
        AppError: 当文件类型无法识别时抛出，状态码 400，错误码 'unsupported_file_type'
        
    Example:
        >>> with open("temperature.nc", "rb") as f:
        ...     data = f.read()
        >>> file_type = detect_file_type("temperature.nc", data)
        >>> print(file_type)  # 'netcdf'
    """
    suffix = Path(file_name or "").suffix.lower()
    if suffix in NETCDF_EXTENSIONS or data.startswith(b"CDF") or data.startswith(b"\x89HDF"):
        return "netcdf"
    if suffix in MICAPS_EXTENSIONS:
        return "micaps"
    head = data[:256].decode("utf-8", errors="ignore").strip().lower()
    if head.startswith("diamond 4"):
        return "micaps"
    raise AppError(
        "Unsupported file type. Expected MICAPS diamond 4 or NetCDF.",
        status_code=400,
        code="unsupported_file_type",
    )


def _micaps_summary(parsed: dict[str, Any]) -> dict[str, Any]:
    """
    提取 MICAPS 解析结果的关键摘要信息
    
    从完整的 MICAPS 解析结果中提取最重要的字段，用于快速预览和存储。
    这样可以避免在数据库中存储过大的完整解析结果。
    
    Args:
        parsed: MICAPS 文件的完整解析结果字典，由 micaps_to_payload() 返回。
        
    Returns:
        dict: 包含以下关键字段的摘要字典：
            - description: 文件描述信息
            - datetime: 数据时间（年、月、日、时）
            - forecast_hour: 预报时效（小时）
            - level: 层次（如气压层）
            - grid: 网格参数（经纬度范围、步长、点数）
            - summary: 数据统计摘要（最小值、最大值、平均值、计数）
    """
    metadata = parsed.get("metadata", {})
    grid = metadata.get("grid", {})
    return {
        "description": parsed.get("description"),
        "datetime": metadata.get("datetime"),
        "forecast_hour": metadata.get("forecast_hour"),
        "level": metadata.get("level"),
        "grid": grid,
        "summary": metadata.get("summary"),
    }


def _netcdf_summary(parsed: dict[str, Any], variable: str | None) -> dict[str, Any]:
    """
    提取 NetCDF 解析结果的关键摘要信息
    
    从完整的 NetCDF 解析结果中提取数据集结构和变量统计信息。
    如果指定了特定变量，还会包含该变量的详细摘要。
    
    Args:
        parsed: NetCDF 文件的完整解析结果字典，由 parse_netcdf_bytes() 返回。
        variable: 可选，用户指定的变量名。如果提供，会额外包含该变量的详细摘要。
        
    Returns:
        dict: 包含以下信息的摘要字典：
            - dims: 数据集维度字典（维度名 -> 大小）
            - attrs: 数据集全局属性
            - selected_variable: 选中的变量名（如果指定）
            - selected_summary: 选中变量的详细摘要（如果指定）
            - variables: 所有变量的简化摘要字典，每个变量包含：
                - dims: 变量维度列表
                - shape: 变量形状
                - dtype: 数据类型
                - min/max/mean: 统计值
                - min_location/max_location: 极值位置
                - attrs: 变量属性
    """
    variables = parsed.get("variables", {})
    selected = variables.get(variable) if variable else None
    return {
        "dims": parsed.get("dims"),
        "attrs": parsed.get("attrs"),
        "selected_variable": variable,
        "selected_summary": selected,
        "variables": {
            name: {
                "dims": value.get("dims"),
                "shape": value.get("shape"),
                "dtype": value.get("dtype"),
                "min": value.get("min"),
                "max": value.get("max"),
                "mean": value.get("mean"),
                "min_location": value.get("min_location"),
                "max_location": value.get("max_location"),
                "attrs": value.get("attrs"),
            }
            for name, value in variables.items()
        },
    }


class FileIngestService:
    """
    文件入库服务类
    
    负责处理气象数据文件的完整入库流程，包括：
    1. 文件类型检测
    2. 文件存储（基于校验和去重）
    3. 文件解析（MICAPS 或 NetCDF）
    4. 解析结果存储
    5. 创建分析案例记录
    6. 更新业务记忆
    
    该类提供了两个主要入口方法：
    - ingest_bytes(): 从字节流入库（适用于 HTTP 上传）
    - ingest_path(): 从文件路径入库（适用于服务器本地文件）
    
    Attributes:
        db: SQLAlchemy 数据库会话对象，用于数据库操作。
        upload_dir: 文件上传目录的 Path 对象。如果未指定，
                   从配置中读取默认的上传目录。
    """
    def __init__(self, db: Session, upload_dir: Path | None = None):
        self.db = db
        self.upload_dir = upload_dir or get_settings().upload_dir

    def ingest_bytes(
        self,
        *,
        data: bytes,
        file_name: str,
        content_type: str | None = None,
        session_id: str | None = None,
        user_id: str | None = None,
        question: str | None = None,
        variable: str | None = None,
        encoding: str | None = None,
        include_values: bool = False,
        max_values: int = 10000,
        source: str = "upload",
    ) -> dict[str, Any]:
        """
        从字节流入库文件
        
        这是文件入库的主要方法，处理完整的入库流程。适用于从 HTTP 请求
        接收的文件字节流。
        
        入库流程：
        1. 获取或创建会话记录（关联用户和会话）
        2. 检测文件类型（MICAPS 或 NetCDF）
        3. 计算文件 SHA256 校验和（用于去重）
        4. 存储文件到磁盘（如果校验和不存在则写入）
        5. 创建文件记录到数据库
        6. 解析文件内容（调用相应的解析器）
        7. 提取摘要信息
        8. 创建解析结果记录
        9. 创建分析案例记录（用于后续检索）
        10. 更新业务记忆（记录最近处理的文件）
        11. 提交数据库事务
        
        Args:
            data: 文件的原始字节数据。
            file_name: 文件名。用于检测文件类型和提取扩展名。
            content_type: 可选，HTTP Content-Type 头部值。存储在数据库中以备查。
            session_id: 可选，会话 ID。如果提供，文件将关联到该会话；
                       否则创建新会话。
            user_id: 可选，用户 ID。用于关联文件到特定用户。
            question: 可选，用户的原始问题或查询。用于记录上下文。
            variable: 可选，NetCDF 文件中要提取的变量名。仅对 NetCDF 文件有效。
            encoding: 可选，文件编码。仅对 MICAPS 文件有效，
                     如果为 None 则自动检测。
            include_values: 是否在解析结果中包含实际数据值。
                           对于大型文件建议设为 False。
            max_values: 允许包含的最大数据值数量。超过此限制则省略数据。
            source: 文件来源标识。默认为 'upload'，表示用户上传。
                   其他可能的值：'path'（本地文件路径）。
        
        Returns:
            dict: 包含入库结果的字典，包括：
                - session_id: 会话 ID
                - file_id: 文件记录 ID
                - parse_result_id: 解析结果 ID
                - case_id: 分析案例 ID
                - file_type: 检测到的文件类型（'micaps' 或 'netcdf'）
                - file_name: 文件名
                - summary: 文件摘要信息
                - parsed: 完整的解析结果
        
        Example:
            >>> service = FileIngestService(db_session)
            >>> result = service.ingest_bytes(
            ...     data=file_content,
            ...     file_name="temperature.nc",
            ...     variable="temp",
            ...     session_id="session_123"
            ... )
            >>> print(result["file_id"])
        """
        session = SessionRepository(self.db).get_or_create(session_id, user_id, title=question)
        file_type = detect_file_type(file_name, data)
        checksum = hashlib.sha256(data).hexdigest()
        storage_path = self._store_file(data, checksum, Path(file_name).suffix)

        file_repo = FileRepository(self.db)
        file_record = file_repo.create_file(
            session_id=session.id,
            user_id=user_id,
            file_name=file_name,
            file_type=file_type,
            content_type=content_type,
            size_bytes=len(data),
            checksum=checksum,
            storage_path=str(storage_path),
            source=source,
        )

        if file_type == "micaps":
            parsed = micaps_to_payload(
                parse_micaps_diamond4_bytes(data, encoding=encoding),
                include_values=include_values,
                max_values=max_values,
            )
            summary = _micaps_summary(parsed)
            case_type = "micaps"
            title = f"MICAPS analysis: {parsed.get('description') or file_name}"
            keywords = ["MICAPS", "diamond 4", "grid", str(summary.get("forecast_hour"))]
        else:
            parsed = parse_netcdf_bytes(
                data,
                variable=variable,
                include_values=include_values,
                max_values=max_values,
            )
            summary = _netcdf_summary(parsed, variable)
            case_type = "netcdf"
            title = f"NetCDF analysis: {file_name}"
            keywords = ["NetCDF", *(parsed.get("variables") or {}).keys()]

        parse_record = file_repo.create_parse_result(
            file_id=file_record.id,
            format=parsed.get("format", file_type),
            summary=summary,
            raw_result=parsed,
        )
        case = AnalysisCaseRepository(self.db).create(
            session_id=session.id,
            user_id=user_id,
            case_type=case_type,
            title=title,
            query=question,
            keywords=keywords,
            payload={
                "file_id": file_record.id,
                "parse_result_id": parse_record.id,
                "summary": summary,
            },
        )
        MemoryRepository(self.db).upsert(
            session_id=session.id,
            user_id=user_id,
            memory_type="last_file",
            key=file_type,
            value={
                "file_id": file_record.id,
                "parse_result_id": parse_record.id,
                "file_name": file_name,
                "summary": summary,
            },
        )
        self.db.commit()

        return {
            "session_id": session.id,
            "file_id": file_record.id,
            "parse_result_id": parse_record.id,
            "case_id": case.id,
            "file_type": file_type,
            "file_name": file_name,
            "summary": summary,
            "parsed": parsed,
        }

    def ingest_path(
        self,
        *,
        path: str,
        session_id: str | None = None,
        user_id: str | None = None,
        question: str | None = None,
        variable: str | None = None,
        encoding: str | None = None,
        include_values: bool = False,
        max_values: int = 10000,
    ) -> dict[str, Any]:
        """
        从文件路径入库文件
        
        这是一个便捷方法，用于处理服务器本地文件系统上的文件。
        内部调用 ingest_bytes() 方法，将文件读取为字节流后进行处理。
        
        适用场景：
        - Dify 和 API 共享存储卷，文件已存在于服务器上
        - 批量处理本地目录中的文件
        - 测试和调试时使用本地文件
        
        Args:
            path: 文件的绝对或相对路径。
            session_id: 可选，会话 ID。
            user_id: 可选，用户 ID。
            question: 可选，用户的原始问题。
            variable: 可选，NetCDF 文件中要提取的变量名。
            encoding: 可选，MICAPS 文件编码。
            include_values: 是否包含实际数据值。
            max_values: 允许包含的最大数据值数量。
        
        Returns:
            dict: 与 ingest_bytes() 相同的返回结构。
        
        Example:
            >>> service = FileIngestService(db_session)
            >>> result = service.ingest_path(
            ...     path="/data/uploads/temperature.nc",
            ...     session_id="session_123"
            ... )
        """
        file_path = Path(path)
        return self.ingest_bytes(
            data=file_path.read_bytes(),
            file_name=file_path.name,
            session_id=session_id,
            user_id=user_id,
            question=question,
            variable=variable,
            encoding=encoding,
            include_values=include_values,
            max_values=max_values,
            source="path",
        )

    def _store_file(self, data: bytes, checksum: str, suffix: str) -> Path:
        """
        存储文件到磁盘（基于校验和去重）
        
        使用 SHA256 校验和作为文件名来实现文件去重。如果相同内容的文件
        已经存在，则不会重复存储，节省磁盘空间。
        
        存储策略：
        1. 确保上传目录存在（递归创建）
        2. 使用校验和 + 原始扩展名作为文件名
        3. 检查文件是否已存在，避免重复写入
        4. 返回文件的完整路径
        
        Args:
            data: 文件的原始字节数据。
            checksum: 文件的 SHA256 校验和（十六进制字符串）。
                   用作文件名的一部分以确保唯一性。
            suffix: 文件的原始扩展名（如 '.nc'、'.txt'）。
                   如果为空，使用 '.bin' 作为默认扩展名。
        
        Returns:
            Path: 存储文件的完整路径对象。
        
        Note:
            - 文件命名格式：{checksum}{suffix}，例如：
              'a1b2c3d4e5f6...nc'
            - 如果文件已存在（相同校验和），跳过写入操作
            - 这种方法可以自动处理重复上传，节省存储空间
        
        Example:
            >>> import hashlib
            >>> data = b"file content"
            >>> checksum = hashlib.sha256(data).hexdigest()
            >>> path = service._store_file(data, checksum, ".nc")
            >>> print(path)  # /uploads/a1b2c3d4e5f6....nc
        """
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        safe_suffix = suffix if suffix else ".bin"
        path = self.upload_dir / f"{checksum}{safe_suffix}"
        if not path.exists():
            path.write_bytes(data)
        return path


from __future__ import annotations
"""
MICAPS 数据文件解析模块

本模块提供对中国气象局 MICAPS（Meteorological Information Comprehensive 
Analysis and Process System）钻石4格式文件的解析功能。

MICAPS 钻石4格式是一种格点数据格式，常用于存储气象要素的网格数据，
如温度、降水、风速等。文件格式包括：
- 第一行：文件标识（diamond 4）和描述信息
- 第二行开始：19个字段的元数据头（时间、网格参数、等值线参数等）
- 后续数据：网格点的实际观测或预报值

该模块支持从字节流或文本字符串中解析 MICAPS 文件，并自动处理
多种字符编码（UTF-8、GBK、GB18030等）。
"""

import math
from dataclasses import dataclass
from typing import Any


# 支持的文本编码列表，按优先级排序
# utf-8-sig: 带 BOM 的 UTF-8
# utf-8: 标准 UTF-8
# gb18030: 中国国家标准编码（兼容 GBK）
# gbk: 简体中文常用编码
# latin1: 拉丁文编码（作为最后备选）
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin1")
# MICAPS 钻石4格式头部的固定字段数量
HEADER_FIELD_COUNT = 19


@dataclass(frozen=True)
class MicapsDiamond4:
    """
    MICAPS 钻石4格式数据的结构化表示
    
    这是一个不可变的数据类（frozen=True），存储解析后的完整 MICAPS 数据。
    
    Attributes:
        description: 文件描述信息，来自文件第一行的文本部分
        metadata: 包含所有元数据的字典，包括：
            - diamond: 格式版本号（固定为4）
            - encoding: 使用的字符编码
            - datetime: 日期时间信息（年、月、日、时）
            - forecast_hour: 预报时效（小时）
            - level: 层次（如气压层高度）
            - grid: 网格参数（经纬度范围、步长、点数等）
            - contour: 等值线绘制参数
            - extra_value_count: 额外数据值数量
            - summary: 数据统计摘要（最小值、最大值、平均值等）
        longitudes: 经度坐标数组，按网格点顺序排列
        latitudes: 纬度坐标数组，按网格点顺序排列
        values: 二维网格数据值，结构为 [纬度索引][经度索引]
    """
    description: str
    metadata: dict[str, Any]
    longitudes: list[float]
    latitudes: list[float]
    values: list[list[float]]


def decode_text(data: bytes, encoding: str | None = None) -> tuple[str, str]:
    """
    将字节数据解码为文本字符串，自动检测编码
    
    尝试使用多种编码方式解码 MICAPS 文件的字节数据，直到成功为止。
    如果指定了编码，则优先使用指定编码；否则按预定义顺序尝试所有编码。
    
    Args:
        data: 原始字节数据
        encoding: 可选，指定的编码名称。如果为 None，则自动检测
        
    Returns:
        tuple[str, str]: 包含两个元素的元组：
            - 解码后的文本字符串
            - 实际使用的编码名称
            
    Raises:
        ValueError: 当所有编码尝试都失败时抛出异常
    """
    encodings = (encoding,) if encoding else TEXT_ENCODINGS
    last_error: UnicodeDecodeError | None = None

    for candidate in encodings:
        try:
            return data.decode(candidate), candidate
        except UnicodeDecodeError as exc:
            last_error = exc

    assert last_error is not None
    raise ValueError(f"Could not decode MICAPS text: {last_error}") from last_error


def parse_float(token: str) -> float:
    """
    安全地将字符串标记转换为浮点数
    
    处理 MICAPS 文件中可能出现的特殊字符，如全角减号（－）和千位分隔符（,）。
    这些特殊字符在中文环境下常见，需要预处理才能正确解析。
    
    Args:
        token: 要转换的字符串标记
        
    Returns:
        float: 转换后的浮点数值
        
    Raises:
        ValueError: 当字符串无法转换为有效数字时抛出异常
    """
    normalized = token.replace("－", "-").replace(",", "")
    try:
        return float(normalized)
    except ValueError as exc:
        raise ValueError(f"Invalid numeric token in MICAPS file: {token!r}") from exc


def make_axis(start: float, step: float, count: int) -> list[float]:
    """
    生成等间距的坐标轴数组
    
    根据起始值、步长和点数生成一维坐标数组。用于构建经纬度坐标序列。
    每个值都四舍五入到小数点后10位，避免浮点数累积误差。
    
    Args:
        start: 起始值（如起始经度或纬度）
        step: 步长（如经度或纬度的间隔）
        count: 生成的点数
        
    Returns:
        list[float]: 等间距的坐标值列表
        
    Example:
        >>> make_axis(100.0, 0.5, 5)
        [100.0, 100.5, 101.0, 101.5, 102.0]
    """
    return [round(start + index * step, 10) for index in range(count)]


def summarize_values(values: list[list[float]]) -> dict[str, float | int | None]:
    """
    计算网格数据的统计摘要
    
    遍历二维网格数据，忽略 NaN 值，计算有效数据的基本统计信息。
    这对于快速了解气象数据的分布特征非常有用。
    
    Args:
        values: 二维网格数据值列表
        
    Returns:
        dict: 包含以下统计信息的字典：
            - count: 有效数据点的数量（不包括 NaN）
            - min: 最小值，如果没有有效数据则为 None
            - max: 最大值，如果没有有效数据则为 None
            - mean: 平均值，如果没有有效数据则为 None
    """
    flat = [value for row in values for value in row if not math.isnan(value)]
    if not flat:
        return {
            "count": 0,
            "min": None,
            "max": None,
            "mean": None,
        }
    return {
        "count": len(flat),
        "min": min(flat),
        "max": max(flat),
        "mean": sum(flat) / len(flat),
    }


def parse_micaps_diamond4_bytes(data: bytes, encoding: str | None = None) -> MicapsDiamond4:
    """
    从字节流解析 MICAPS 钻石4格式文件
    
    这是外部调用的主要入口函数之一，用于处理上传的 MICAPS 文件字节流。
    自动检测文件编码，然后调用文本解析函数。
    
    Args:
        data: MICAPS 文件的原始字节数据
        encoding: 可选，指定的编码名称。如果为 None，则自动检测
        
    Returns:
        MicapsDiamond4: 解析后的结构化数据对象
        
    Example:
        >>> # 从 HTTP 上传的文件中读取
        >>> upload_file = await request.form()
        >>> content = await upload_file.read()
        >>> result = parse_micaps_diamond4_bytes(content)
    """
    text, used_encoding = decode_text(data, encoding=encoding)
    return parse_micaps_diamond4_text(text, encoding=used_encoding)


def parse_micaps_diamond4_text(text: str, encoding: str | None = None) -> MicapsDiamond4:
    """
    从文本字符串解析 MICAPS 钻石4格式文件
    
    这是核心的解析函数，负责将 MICAPS 文件的文本内容转换为结构化数据。
    解析过程包括：
    1. 验证文件格式（必须以 "diamond 4" 开头）
    2. 提取文件描述信息
    3. 解析19个字段的元数据头部
    4. 读取网格数据值
    5. 构建坐标轴和元数据字典
    
    MICAPS 钻石4格式的头部字段说明：
    - 字段1-4: 年、月、日、时（数据时间）
    - 字段5: 预报时效（小时）
    - 字段6: 层次（如气压层）
    - 字段7-8: 经度步长、纬度步长
    - 字段9-10: 起始经度、结束经度
    - 字段11-12: 起始纬度、结束纬度
    - 字段13-14: 经度点数、纬度点数
    - 字段15-18: 等值线间隔、起始值、结束值、平滑系数
    - 字段19: 加粗等值线值
    
    Args:
        text: MICAPS 文件的文本内容
        encoding: 使用的字符编码（用于记录在元数据中）
        
    Returns:
        MicapsDiamond4: 包含完整解析结果的数据对象
        
    Raises:
        ValueError: 当文件格式不正确、数据不完整或数值无效时抛出异常
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("MICAPS file is empty.")

    first_line = lines[0].split()
    if len(first_line) < 2 or first_line[0].lower() != "diamond" or first_line[1] != "4":
        raise ValueError("Only MICAPS diamond 4 files are supported.")

    description = " ".join(first_line[2:]).strip()
    numeric_tokens = " ".join(lines[1:]).split()
    if len(numeric_tokens) < HEADER_FIELD_COUNT:
        raise ValueError(
            "MICAPS diamond 4 header is incomplete; expected at least "
            f"{HEADER_FIELD_COUNT} numeric fields after the first line."
        )

    header = [parse_float(token) for token in numeric_tokens[:HEADER_FIELD_COUNT]]
    (
        year,
        month,
        day,
        hour,
        forecast_hour,
        level,
        lon_step,
        lat_step,
        start_lon,
        end_lon,
        start_lat,
        end_lat,
        lon_count,
        lat_count,
        contour_interval,
        contour_start,
        contour_end,
        smooth_coefficient,
        bold_value,
    ) = header

    nlon = int(lon_count)
    nlat = int(lat_count)
    if nlon <= 0 or nlat <= 0:
        raise ValueError(f"Invalid grid shape in MICAPS header: {nlon} x {nlat}")

    expected_values = nlon * nlat
    value_tokens = numeric_tokens[HEADER_FIELD_COUNT:]
    if len(value_tokens) < expected_values:
        raise ValueError(
            f"MICAPS grid has {len(value_tokens)} value(s), "
            f"but header expects {expected_values}."
        )

    flat_values = [parse_float(token) for token in value_tokens[:expected_values]]
    rows = [
        flat_values[index * nlon : (index + 1) * nlon]
        for index in range(nlat)
    ]
    metadata: dict[str, Any] = {
        "diamond": 4,
        "encoding": encoding,
        "datetime": {
            "year": int(year),
            "month": int(month),
            "day": int(day),
            "hour": int(hour),
        },
        "forecast_hour": int(forecast_hour),
        "level": int(level),
        "grid": {
            "lon_step": lon_step,
            "lat_step": lat_step,
            "start_lon": start_lon,
            "end_lon": end_lon,
            "start_lat": start_lat,
            "end_lat": end_lat,
            "lon_count": nlon,
            "lat_count": nlat,
        },
        "contour": {
            "interval": contour_interval,
            "start": contour_start,
            "end": contour_end,
            "smooth_coefficient": smooth_coefficient,
            "bold_value": bold_value,
        },
        "extra_value_count": max(0, len(value_tokens) - expected_values),
        "summary": summarize_values(rows),
    }
    return MicapsDiamond4(
        description=description,
        metadata=metadata,
        longitudes=make_axis(start_lon, lon_step, nlon),
        latitudes=make_axis(start_lat, lat_step, nlat),
        values=rows,
    )


def micaps_to_payload(
    parsed: MicapsDiamond4,
    include_values: bool = False,
    max_values: int = 10000,
) -> dict[str, Any]:
    """
    将解析后的 MICAPS 数据转换为 API 响应载荷
    
    这是将内部数据结构转换为适合 JSON 序列化的字典格式的函数。
    可以选择性地包含实际的网格数据值，但会受到最大值的限制，
    以避免返回过大的响应数据。
    
    Args:
        parsed: 已解析的 MicapsDiamond4 数据对象
        include_values: 是否包含实际的网格数据值
        max_values: 允许包含的最大值数量，超过此限制则省略数据
        
    Returns:
        dict: 包含以下信息的字典：
            - format: 固定为 "MICAPS diamond 4"
            - description: 文件描述信息
            - metadata: 完整的元数据字典
            - coordinates: 坐标信息（经度和纬度数组）
            - values_included: 是否包含了实际值
            - values: 实际网格数据（如果满足条件）
            - values_omitted_reason: 省略值的原因说明（如果适用）
            
    Example:
        >>> parsed = parse_micaps_diamond4_bytes(file_content)
        >>> payload = micaps_to_payload(parsed, include_values=True)
        >>> print(payload["metadata"]["summary"]["max"])
    """
    total_values = parsed.metadata["grid"]["lon_count"] * parsed.metadata["grid"]["lat_count"]
    payload: dict[str, Any] = {
        "format": "MICAPS diamond 4",
        "description": parsed.description,
        "metadata": parsed.metadata,
        "coordinates": {
            "longitudes": parsed.longitudes,
            "latitudes": parsed.latitudes,
        },
        "values_included": include_values and total_values <= max_values,
    }
    if include_values and total_values <= max_values:
        payload["values"] = parsed.values
    elif include_values:
        payload["values_omitted_reason"] = (
            f"Grid contains {total_values} values, above max_values={max_values}."
        )
    return payload


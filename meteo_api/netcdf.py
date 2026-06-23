from __future__ import annotations
"""
NetCDF 文件解析模块

本模块提供对 NetCDF（Network Common Data Form）格式气象数据文件的解析功能。
NetCDF 是一种常用于存储科学数据的自描述文件格式，广泛应用于气象、海洋等领域。
该模块基于 xarray 库实现，支持从文件路径或字节流中读取 NetCDF 数据，
并将其转换为适合 API 返回的 JSON 格式。
"""

import math
from pathlib import Path
import tempfile
from typing import Any


def _require_xarray():
    """
    检查并导入 xarray 库
    
    这是一个防御性导入函数，确保在调用 NetCDF 相关功能时，
    必要的依赖库（xarray 和 NetCDF 后端）已经安装。
    如果未安装，会抛出清晰的错误信息指导用户安装依赖。
    
    Returns:
        xr: xarray 模块对象
        
    Raises:
        RuntimeError: 当 xarray 未安装时抛出，包含安装指导信息
    """
    try:
        import xarray as xr  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "NetCDF parsing requires xarray and a NetCDF backend. "
            "Install dependencies with: pip install -r requirements.txt"
        ) from exc
    return xr


def _safe_number(value: Any) -> Any:
    """
    安全地将值转换为数字类型，处理无效数值
    
    将输入值尝试转换为 float 类型。如果转换失败或结果为 NaN/Inf，
    则返回字符串表示或 None，确保返回值可以安全地序列化为 JSON。
    
    Args:
        value: 任意类型的输入值
        
    Returns:
        float: 有效的数字值
        str: 无法转换为数字时的字符串表示
        None: 当值为 NaN 或 Inf 时返回 None
    """
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isnan(numeric) or math.isinf(numeric):
        return None
    return numeric


def _json_safe_value(value: Any) -> Any:
    """
    将任意值转换为 JSON 安全的格式
    
    递归处理各种数据类型，确保所有值都可以被 JSON 序列化器正确处理。
    特别处理 numpy 类型、浮点数特殊值（NaN/Inf）、列表和元组等。
    
    处理规则：
    - numpy 标量：通过 .item() 方法转换为 Python 原生类型
    - float：检查 NaN/Inf，转换为 None
    - 基本类型（str, int, bool, None）：直接返回
    - 列表/元组：递归处理每个元素
    - 具有 tolist 方法的对象（如 numpy 数组）：先转换为列表再处理
    - 其他类型：转换为字符串
    
    Args:
        value: 任意类型的输入值
        
    Returns:
        JSON 安全的值（str, int, float, bool, None, list）
    """
    if hasattr(value, "item"):
        try:
            return _json_safe_value(value.item())
        except Exception:
            pass
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [_json_safe_value(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe_value(item) for item in value]
    if hasattr(value, "tolist"):
        return _json_safe_value(value.tolist())
    return str(value)


def _attrs_to_json(attrs: dict[str, Any]) -> dict[str, Any]:
    """
    将 NetCDF 属性字典转换为 JSON 安全格式
    
    NetCDF 文件的变量和数据集可能包含各种元数据属性（如单位、描述等）。
    此函数遍历所有属性，使用 _json_safe_value 确保每个值都可以安全序列化。
    
    Args:
        attrs: NetCDF 属性字典，键为属性名，值为属性值
        
    Returns:
        dict: 所有值都已转换为 JSON 安全格式的字典
    """
    result: dict[str, Any] = {}
    for key, value in attrs.items():
        result[key] = _json_safe_value(value)
    return result


def _extreme_location(data_array: Any, kind: str) -> dict[str, Any] | None:
    """
    查找数据数组中极值（最大值或最小值）的位置信息
    
    在给定的数据数组中找到最大值或最小值的索引位置和对应的坐标值。
    这对于气象数据分析非常有用，例如找到最高温度或最低气压的位置。
    
    处理流程：
    1. 将数据转换为 numpy 数组
    2. 过滤掉无效值（NaN/Inf）
    3. 找到极值的扁平化索引
    4. 将扁平化索引转换为多维索引
    5. 提取该位置对应的所有坐标值
    
    Args:
        data_array: xarray DataArray 对象，包含多维数据
        kind: 查找类型，'max' 查找最大值，'min' 查找最小值
        
    Returns:
        dict: 包含以下键的字典：
            - indices: 极值在各维度上的索引位置
            - coordinates: 极值位置的坐标值字典
        None: 如果所有值都是无效的或发生错误时返回 None
    """
    try:
        import numpy as np

        values = np.asarray(data_array.values, dtype=float)
        finite_values = np.where(np.isfinite(values), values, np.nan)
        if np.isnan(finite_values).all():
            return None
        flat_index = (
            np.nanargmax(finite_values)
            if kind == "max"
            else np.nanargmin(finite_values)
        )
        unravelled = np.unravel_index(flat_index, finite_values.shape)
        indexers = {
            dim: int(index)
            for dim, index in zip(data_array.dims, unravelled)
        }
        selected = data_array.isel(indexers)
        coordinates: dict[str, Any] = {}
        for coord_name, coord in selected.coords.items():
            if coord.size == 1:
                coordinates[coord_name] = _json_safe_value(coord.values)

        return {
            "indices": indexers,
            "coordinates": coordinates,
        }
    except Exception:
        return None


def _variable_summary(data_array: Any) -> dict[str, Any]:
    """
    生成数据变量的统计摘要信息
    
    对单个数据变量（DataArray）进行全面分析，包括维度、形状、数据类型、
    属性以及基本统计信息（最小值、最大值、平均值）和极值位置。
    
    Args:
        data_array: xarray DataArray 对象
        
    Returns:
        dict: 包含以下信息的字典：
            - dims: 维度名称列表
            - shape: 各维度的大小
            - dtype: 数据类型
            - attrs: 变量属性（JSON 安全格式）
            - min: 最小值（如果数据非空）
            - max: 最大值（如果数据非空）
            - mean: 平均值（如果数据非空）
            - min_location: 最小值位置信息
            - max_location: 最大值位置信息
    """
    summary: dict[str, Any] = {
        "dims": list(data_array.dims),
        "shape": list(data_array.shape),
        "dtype": str(data_array.dtype),
        "attrs": _attrs_to_json(dict(data_array.attrs)),
    }
    if data_array.size:
        try:
            summary["min"] = _safe_number(data_array.min(skipna=True).item())
            summary["max"] = _safe_number(data_array.max(skipna=True).item())
            summary["mean"] = _safe_number(data_array.mean(skipna=True).item())
            summary["min_location"] = _extreme_location(data_array, "min")
            summary["max_location"] = _extreme_location(data_array, "max")
        except Exception:
            pass
    return summary


def _dataset_to_payload(
    dataset: Any,
    variable: str | None = None,
    include_values: bool = False,
    max_values: int = 10000,
) -> dict[str, Any]:
    """
    将整个 NetCDF 数据集转换为 API 响应载荷
    
    这是核心的数据转换函数，负责将 xarray Dataset 对象转换为适合
    JSON 序列化的字典结构。可以选择性地包含特定变量的实际数据值。
    
    转换内容包括：
    - 数据集全局属性
    - 维度信息（名称和大小）
    - 坐标变量摘要
    - 数据变量摘要
    - 可选的指定变量实际值
    
    Args:
        dataset: xarray Dataset 对象
        variable: 可选，指定要包含实际值的变量名
        include_values: 是否包含变量的实际数据值
        max_values: 允许包含的最大值数量，超过此限制则省略数据
        
    Returns:
        dict: 包含完整数据集信息的字典，结构如下：
            - format: 固定为 "NetCDF"
            - attrs: 全局属性
            - dims: 维度字典
            - coords: 坐标变量摘要
            - variables: 数据变量摘要
            - selected_variable: 选中的变量名（如果指定）
            - values_included: 是否包含了实际值
            - values: 实际数据值（如果满足条件）
            - values_omitted_reason: 省略值的原因说明（如果适用）
            
    Raises:
        ValueError: 当指定的变量名不存在于数据集中时抛出
    """
    payload: dict[str, Any] = {
        "format": "NetCDF",
        "attrs": _attrs_to_json(dict(dataset.attrs)),
        "dims": {name: int(size) for name, size in dataset.sizes.items()},
        "coords": {
            name: _variable_summary(coord)
            for name, coord in dataset.coords.items()
        },
        "variables": {
            name: _variable_summary(data_array)
            for name, data_array in dataset.data_vars.items()
        },
    }

    if variable:
        if variable not in dataset:
            available = list(dataset.data_vars)
            raise ValueError(
                f"Variable {variable!r} was not found. Available data variables: {available}"
            )
        data_array = dataset[variable]
        payload["selected_variable"] = variable
        payload["values_included"] = include_values and data_array.size <= max_values
        if include_values and data_array.size <= max_values:
            payload["values"] = _json_safe_value(data_array.values.tolist())
        elif include_values:
            payload["values_omitted_reason"] = (
                f"Variable contains {data_array.size} values, above max_values={max_values}."
            )
    else:
        payload["values_included"] = False

    return payload


def parse_netcdf_path(
    path: str | Path,
    variable: str | None = None,
    include_values: bool = False,
    max_values: int = 10000,
) -> dict[str, Any]:
    """
    从文件路径解析 NetCDF 文件
    
    这是外部调用的主要入口函数之一，用于读取磁盘上的 NetCDF 文件
    并返回其结构化信息。使用 xarray 打开文件，自动处理文件关闭。
    
    Args:
        path: NetCDF 文件的路径（字符串或 Path 对象）
        variable: 可选，指定要包含实际值的变量名
        include_values: 是否包含变量的实际数据值
        max_values: 允许包含的最大值数量
        
    Returns:
        dict: 解析后的数据集信息，格式与 _dataset_to_payload 相同
        
    Example:
        >>> result = parse_netcdf_path("temperature.nc", variable="temp")
        >>> print(result["variables"]["temp"]["min"])
    """
    xr = _require_xarray()
    with xr.open_dataset(path) as dataset:
        return _dataset_to_payload(
            dataset,
            variable=variable,
            include_values=include_values,
            max_values=max_values,
        )


def parse_netcdf_bytes(
    data: bytes,
    variable: str | None = None,
    include_values: bool = False,
    max_values: int = 10000,
) -> dict[str, Any]:
    """
    从字节流解析 NetCDF 文件
    
    这是外部调用的主要入口函数之一，用于处理上传的 NetCDF 文件字节流。
    常见场景是从 HTTP 请求中接收文件内容。函数会创建临时文件来存储
    字节数据，然后使用 xarray 读取，最后自动清理临时文件。
    
    使用临时目录而非直接在内存中处理的原因是 xarray 需要文件路径
    来打开 NetCDF 文件。
    
    Args:
        data: NetCDF 文件的原始字节数据
        variable: 可选，指定要包含实际值的变量名
        include_values: 是否包含变量的实际数据值
        max_values: 允许包含的最大值数量
        
    Returns:
        dict: 解析后的数据集信息，格式与 _dataset_to_payload 相同
        
    Example:
        >>> # 从 HTTP 上传的文件中读取
        >>> upload_file = await request.form()
        >>> content = await upload_file.read()
        >>> result = parse_netcdf_bytes(content)
    """
    xr = _require_xarray()
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir) / "upload.nc"
        temp_path.write_bytes(data)
        with xr.open_dataset(temp_path) as dataset:
            return _dataset_to_payload(
                dataset,
                variable=variable,
                include_values=include_values,
                max_values=max_values,
            )

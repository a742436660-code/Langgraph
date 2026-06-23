from __future__ import annotations
"""
报告上下文构建服务模块

本模块提供生成气象报告所需的上下文信息组装功能，包括：
1. MICAPS 文件分析简报上下文
2. NetCDF 文件解释上下文
3. 预报评估报告上下文

该服务从数据库中提取解析结果、评估结果等信息，
结合知识库引用和案例检索结果，构建完整的 LLM 提示上下文，
用于生成专业的气象报告。
"""

from typing import Any

from sqlalchemy.orm import Session

from meteo_api.core.errors import AppError
from meteo_api.repositories import EvaluationRepository, FileRepository, ReportRepository


class ReportContextService:
    """
    报告上下文构建服务类
    
    负责为不同类型的气象报告构建 LLM 提示上下文。通过整合多种数据源，
    生成结构化的提示信息，指导 LLM 生成专业的 meteorological 报告。
    
    支持的报告类型：
    - MICAPS 业务简报：基于 MICAPS 文件分析结果生成简明扼要的天气简报
    - NetCDF 数据解释：解释 NetCDF 文件的变量、维度、统计信息等
    - 预报评估报告：基于评估指标生成预报质量分析报告
    
    Attributes:
        db: SQLAlchemy 数据库会话对象，用于数据库操作。
    """
    def __init__(self, db: Session):
        self.db = db

    def build_micaps_context(
        self,
        *,
        session_id: str | None,
        parse_result_id: str,
        question: str | None = None,
        knowledge_refs: list[dict[str, Any]] | None = None,
        case_results: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        构建 MICAPS 文件分析简报的上下文
        
        从数据库中获取 MICAPS 文件的解析结果，结合用户问题、知识库引用
        和历史案例，构建用于生成天气简报的 LLM 提示上下文。
        
        工作流程：
        1. 根据 parse_result_id 查询解析结果
        2. 验证解析结果存在性
        3. 组装 LLM 提示上下文（包含文件摘要、指令等）
        4. 创建报告记录到数据库
        5. 返回报告 ID 和 LLM 上下文
        
        Args:
            session_id: 可选，会话 ID。将报告关联到特定会话。
            parse_result_id: 解析结果 ID。必须提供，指向之前存储的
                           MICAPS 文件解析结果。
            question: 可选，用户的原始问题或报告需求描述。
            knowledge_refs: 可选，知识库引用列表。包含从知识库中检索的
                          相关文档或规则，用于支撑报告分析。
            case_results: 可选，历史案例检索结果列表。包含相似的历史案例，
                        用于参考和对比分析。
        
        Returns:
            dict: 包含报告上下文的字典，包括：
                - report_id: 新创建的报告记录 ID
                - llm_context: LLM 提示上下文字典，包含：
                    - question: 用户问题
                    - parse_result_id: 解析结果 ID
                    - file_summary: 文件摘要信息
                    - knowledge_refs: 知识库引用
                    - case_results: 案例结果
                    - llm_instructions: LLM 生成报告的指令列表
        
        Raises:
            AppError: 当 parse_result_id 对应的解析结果不存在时抛出，
                     状态码 404，错误码 'parse_result_not_found'
        
        Example:
            >>> service = ReportContextService(db_session)
            >>> context = service.build_micaps_context(
            ...     session_id="session_123",
            ...     parse_result_id="parse_456",
            ...     question="请分析今天的降水情况",
            ...     knowledge_refs=[{"content": "降水等级标准..."}],
            ...     case_results=[{"title": "类似降水过程..."}]
            ... )
            >>> print(context["report_id"])
        
        Note:
            - LLM 指令要求用中文撰写简明的气象简报
            - 报告应包含时间、预报时效、网格范围、极值、影响和结论
            - 只能使用解析值、检索的业务规则和历史案例，不得编造数据
        """
        parse_result = FileRepository(self.db).get_parse_result(parse_result_id)
        if not parse_result:
            raise AppError("Parse result not found.", status_code=404, code="parse_result_not_found")
        payload = {
            "question": question,
            "parse_result_id": parse_result_id,
            "file_summary": parse_result.summary,
            "knowledge_refs": knowledge_refs or [],
            "case_results": case_results or [],
            "llm_instructions": [
                "Write a concise meteorological briefing in Chinese.",
                "Use only parsed values, retrieved business rules, and historical cases.",
                "Include time, forecast hour, grid range, min/max/mean, impact, and conclusion.",
            ],
        }
        report = ReportRepository(self.db).create(
            session_id=session_id,
            report_type="micaps_briefing",
            title="MICAPS business briefing context",
            source_ref_id=parse_result_id,
            input_payload=payload,
        )
        self.db.commit()
        return {"report_id": report.id, "llm_context": payload}

    def build_nc_context(
        self,
        *,
        session_id: str | None,
        parse_result_id: str,
        question: str | None = None,
        knowledge_refs: list[dict[str, Any]] | None = None,
        case_results: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        构建 NetCDF 文件解释的上下文
        
        从数据库中获取 NetCDF 文件的解析结果，结合用户问题和历史案例，
        构建用于生成数据解释报告的 LLM 提示上下文。
        
        工作流程：
        1. 根据 parse_result_id 查询解析结果
        2. 验证解析结果存在性
        3. 组装 LLM 提示上下文（包含 NetCDF 摘要、指令等）
        4. 创建报告记录到数据库
        5. 返回报告 ID 和 LLM 上下文
        
        Args:
            session_id: 可选，会话 ID。将报告关联到特定会话。
            parse_result_id: 解析结果 ID。必须提供，指向之前存储的
                           NetCDF 文件解析结果。
            question: 可选，用户的原始问题或报告需求描述。
            case_results: 可选，历史案例检索结果列表。包含相似的历史案例。
        
        Returns:
            dict: 包含报告上下文的字典，结构与 build_micaps_context 类似，
                 但 llm_context 中包含的是 netcdf_summary 而非 file_summary。
        
        Raises:
            AppError: 当 parse_result_id 对应的解析结果不存在时抛出。
        
        Example:
            >>> service = ReportContextService(db_session)
            >>> context = service.build_nc_context(
            ...     session_id="session_123",
            ...     parse_result_id="parse_789",
            ...     question="请解释这个NetCDF文件的内容"
            ... )
            >>> print(context["llm_context"]["netcdf_summary"])
        
        Note:
            - LLM 指令要求解释变量、维度、单位、统计信息和极值位置
            - 严禁编造解析 payload 中不存在的单位或变量
            - 报告应该客观准确，基于实际解析的数据
        """
        parse_result = FileRepository(self.db).get_parse_result(parse_result_id)
        if not parse_result:
            raise AppError("Parse result not found.", status_code=404, code="parse_result_not_found")
        payload = {
            "question": question,
            "parse_result_id": parse_result_id,
            "netcdf_summary": parse_result.summary,
            "knowledge_refs": knowledge_refs or [],
            "case_results": case_results or [],
            "llm_instructions": [
                "Explain variables, dimensions, units, min/max/mean, and extreme-value locations.",
                "Do not invent units or variables that are absent from the parsed payload.",
            ],
        }
        report = ReportRepository(self.db).create(
            session_id=session_id,
            report_type="netcdf_explanation",
            title="NetCDF explanation context",
            source_ref_id=parse_result_id,
            input_payload=payload,
        )
        self.db.commit()
        return {"report_id": report.id, "llm_context": payload}

    def build_evaluation_context(
        self,
        *,
        session_id: str | None,
        evaluation_id: str,
        question: str | None = None,
        knowledge_refs: list[dict[str, Any]] | None = None,
        case_results: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        构建预报评估报告的上下文
        
        从数据库中获取预报评估的结果，结合用户问题和历史案例，
        构建用于生成预报质量分析报告的 LLM 提示上下文。
        
        工作流程：
        1. 根据 evaluation_id 查询评估结果
        2. 验证评估结果存在性
        3. 组装 LLM 提示上下文（包含评估指标、指令等）
        4. 创建报告记录到数据库
        5. 返回报告 ID 和 LLM 上下文
        
        Args:
            session_id: 可选，会话 ID。将报告关联到特定会话。
            evaluation_id: 评估运行 ID。必须提供，指向之前存储的
                         预报评估结果。
            question: 可选，用户的原始问题或报告需求描述。
            case_results: 可选，历史案例检索结果列表。包含相似的评估案例。
        
        Returns:
            dict: 包含报告上下文的字典，包括：
                - report_id: 新创建的报告记录 ID
                - llm_context: LLM 提示上下文字典，包含：
                    - question: 用户问题
                    - evaluation_id: 评估 ID
                    - evaluation_result: 评估结果（包含 MAE、RMSE 等指标）
                    - case_results: 案例结果
                    - llm_instructions: LLM 生成报告的指令列表
        
        Raises:
            AppError: 当 evaluation_id 对应的评估结果不存在时抛出，
                     状态码 404，错误码 'evaluation_not_found'
        
        Example:
            >>> service = ReportContextService(db_session)
            >>> context = service.build_evaluation_context(
            ...     session_id="session_123",
            ...     evaluation_id="eval_456",
            ...     question="请分析这次预报的准确性"
            ... )
            >>> print(context["llm_context"]["evaluation_result"]["mae"])
        
        Note:
            - LLM 指令要求用中文撰写简明的预报验证报告
            - 必须使用精确的 MAE、RMSE、CORR、TS 和 contingency 值
            - 报告应解释业务含义并给出质量结论
            - 不得修改或近似评估指标的值，必须使用原始数据
        """
        evaluation = EvaluationRepository(self.db).get(evaluation_id)
        if not evaluation:
            raise AppError("Evaluation run not found.", status_code=404, code="evaluation_not_found")
        payload = {
            "question": question,
            "evaluation_id": evaluation_id,
            "evaluation_result": evaluation.result,
            "knowledge_refs": knowledge_refs or [],
            "case_results": case_results or [],
            "llm_instructions": [
                "Write a concise forecast verification report in Chinese.",
                "Use the exact MAE, RMSE, CORR, TS, and contingency values.",
                "Explain business meaning and quality conclusion.",
            ],
        }
        report = ReportRepository(self.db).create(
            session_id=session_id,
            report_type="evaluation_report",
            title="Forecast verification report context",
            source_ref_id=evaluation_id,
            input_payload=payload,
        )
        self.db.commit()
        return {"report_id": report.id, "llm_context": payload}

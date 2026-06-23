from __future__ import annotations
"""
预报评估服务模块

本模块提供气象预报准确性评估功能，包括：
1. 计算多种评估指标（MAE、RMSE、CORR、TS等）
2. 存储评估结果到数据库
3. 创建分析案例记录（用于后续检索）
4. 更新业务记忆（记录用户的评估偏好）

该服务通过对比观测值和预报值，量化预报的准确性，
为预报员提供客观的质量评估依据。
"""

from typing import Any

from sqlalchemy.orm import Session

from meteo_api.metrics import evaluate_metrics
from meteo_api.repositories import AnalysisCaseRepository, EvaluationRepository, MemoryRepository, SessionRepository


class EvaluationService:
    """
    预报评估服务类
    
    负责处理气象预报的准确性评估流程，包括：
    1. 调用指标计算函数进行评估
    2. 存储评估结果和输入数据
    3. 创建分析案例记录
    4. 记录用户的评估偏好（如阈值设置）
    
    Attributes:
        db: SQLAlchemy 数据库会话对象，用于数据库操作。
    """
    def __init__(self, db: Session):
        self.db = db

    def evaluate_and_save(
        self,
        *,
        observed: Any,
        forecast: Any,
        metrics: list[str] | None,
        threshold: float,
        missing_values: list[float],
        session_id: str | None = None,
        user_id: str | None = None,
        question: str | None = None,
    ) -> dict[str, Any]:
        """
        执行预报评估并保存结果
        
        这是评估服务的核心方法，完成完整的评估流程：
        1. 获取或创建会话记录
        2. 调用指标计算函数（evaluate_metrics）
        3. 创建评估运行记录（存储输入和输出）
        4. 创建分析案例记录（用于案例检索）
        5. 更新业务记忆（记录用户偏好的阈值）
        6. 提交数据库事务
        
        支持的评估指标：
        - MAE (Mean Absolute Error): 平均绝对误差，衡量预报偏差的平均大小
        - RMSE (Root Mean Square Error): 均方根误差，对大误差更敏感
        - CORR (Correlation): 相关系数，衡量预报与观测的趋势一致性
        - TS (Threat Score): 威胁评分，衡量事件预报的准确性
        - 其他 contingency table 指标（命中率、漏报率等）
        
        Args:
            observed: 观测值数组。可以是一维平面数组或嵌套的多维数组。
                     这些是实际测量到的气象数据，作为评估的基准真值。
            forecast: 预报值数组。必须与观测值具有相同的扁平化长度。
                     这些是气象模型预测的数据，需要与观测值进行对比。
            metrics: 可选，要计算的评估指标列表。如果为 None，
                    则计算所有支持的指标。常见值：['mae', 'rmse', 'corr', 'ts']。
            threshold: 事件阈值，用于 TS（威胁评分）计算。
                      例如，在降水评估中，设置为 0.1 表示只有降水量
                      超过 0.1mm 才被视为有效事件。默认值为 0.1。
            missing_values: 缺失值的标记列表。这些数据点将在评估中被忽略。
                           常见的缺失值标记包括 9999.0、-9999.0 等。
            session_id: 可选，会话 ID。如果提供，评估结果将关联到该会话；
                       否则创建新会话。
            user_id: 可选，用户 ID。用于关联评估到特定用户。
            question: 可选，用户的原始问题或查询。用于记录评估的上下文。
        
        Returns:
            dict: 包含评估结果的字典，包括：
                - session_id: 会话 ID
                - evaluation_id: 评估运行记录 ID
                - case_id: 分析案例 ID
                - 各种评估指标的值（如 mae、rmse、corr、ts 等）
                
        Example:
            >>> service = EvaluationService(db_session)
            >>> result = service.evaluate_and_save(
            ...     observed=[10.5, 12.3, 11.8, 13.1],
            ...     forecast=[10.2, 12.5, 11.5, 13.3],
            ...     metrics=['mae', 'rmse'],
            ...     threshold=0.1,
            ...     session_id="session_123"
            ... )
            >>> print(f"MAE: {result['mae']}")
            >>> print(f"RMSE: {result['rmse']}")
        
        Note:
            - 观测值和预报值必须在数量上匹配，否则会抛出异常
            - 缺失值会被自动过滤，不参与指标计算
            - 评估结果会永久存储在数据库中，可通过 evaluation_id 查询
            - 业务记忆会记录用户最后使用的阈值，方便下次使用
        """
        session = SessionRepository(self.db).get_or_create(session_id, user_id, title=question)
        result = evaluate_metrics(
            observed=observed,
            forecast=forecast,
            metrics=metrics,
            threshold=threshold,
            missing_values=missing_values,
        )
        run = EvaluationRepository(self.db).create(
            session_id=session.id,
            user_id=user_id,
            question=question,
            observed=observed,
            forecast=forecast,
            metrics_requested=metrics,
            threshold=threshold,
            missing_values=missing_values,
            result=result,
        )
        case = AnalysisCaseRepository(self.db).create(
            session_id=session.id,
            user_id=user_id,
            case_type="evaluation",
            title="Forecast verification run",
            query=question,
            keywords=["MAE", "RMSE", "CORR", "TS", str(threshold)],
            payload={"evaluation_id": run.id, "result": result},
        )
        MemoryRepository(self.db).upsert(
            session_id=session.id,
            user_id=user_id,
            memory_type="evaluation_preference",
            key="last_threshold",
            value={"threshold": threshold, "evaluation_id": run.id},
        )
        self.db.commit()
        return {
            "session_id": session.id,
            "evaluation_id": run.id,
            "case_id": case.id,
            **result,
        }


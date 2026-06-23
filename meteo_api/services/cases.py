from __future__ import annotations
"""
案例检索服务模块

本模块提供历史气象案例的搜索功能，包括：
1. 基于关键词和文本查询的案例检索
2. 支持按案例类型过滤
3. 支持按会话和用户过滤
4. 返回相似度评分和案例详情

该服务帮助预报员快速找到历史上相似的气象案例，
为当前预报工作提供参考和借鉴。
"""

from sqlalchemy.orm import Session

from meteo_api.repositories import AnalysisCaseRepository


class CaseSearchService:
    """
    案例检索服务类
    
    负责在历史案例数据库中进行搜索，支持多种过滤条件和排序策略。
    使用数据库的全文搜索或向量相似度搜索功能（取决于具体实现）。
    
    Attributes:
        db: SQLAlchemy 数据库会话对象，用于数据库操作。
    """
    def __init__(self, db: Session):
        self.db = db

    def search(
        self,
        *,
        query: str,
        session_id: str | None = None,
        user_id: str | None = None,
        case_type: str | None = None,
        top_k: int = 5,
    ) -> dict:
        """
        搜索历史气象案例
        
        根据查询字符串在案例数据库中搜索相似的案例。支持多种过滤条件，
        并返回按相关性排序的结果列表。
        
        搜索策略：
        - 使用查询字符串匹配案例的标题、关键词、问题等字段
        - 可以限制搜索特定类型的案例（如 MICAPS、NetCDF、评估等）
        - 可以限制搜索特定会话或用户的案例
        - 返回最相关的 top_k 个结果
        
        Args:
            query: 搜索查询字符串。可以是自然语言描述、关键词或技术术语。
                  例如："台风降水"、"高温预报"、"RMSE评估"等。
            session_id: 可选，会话 ID。如果提供，仅搜索该会话下的案例。
                       通常用于在当前对话上下文中查找相关案例。
            user_id: 可选，用户 ID。如果提供，仅搜索该用户的案例。
                    用于个性化搜索结果。
            case_type: 可选，案例类型过滤器。可能的值：
                      - 'micaps': MICAPS 文件分析案例
                      - 'netcdf': NetCDF 文件分析案例
                      - 'evaluation': 预报评估案例
                      如果为 None，则搜索所有类型的案例。
            top_k: 返回的最相关案例数量。必须在合理范围内（如 1-20）。
                  默认值为 5。较大的值会返回更多结果，但可能降低平均相关性。
        
        Returns:
            dict: 包含搜索结果的字典，结构如下：
                - query: 原始查询字符串（回显）
                - results: 案例列表，每个案例包含：
                    - case_id: 案例 ID
                    - case_type: 案例类型
                    - title: 案例标题
                    - score: 相关性评分（越高越相关）
                    - keywords: 案例关键词列表
                    - payload: 案例的附加数据（如文件 ID、解析结果 ID 等）
                    - created_at: 案例创建时间（ISO 格式字符串）
        
        Example:
            >>> service = CaseSearchService(db_session)
            >>> result = service.search(
            ...     query="台风降水预报",
            ...     case_type="micaps",
            ...     top_k=3
            ... )
            >>> for case in result["results"]:
            ...     print(f"{case['title']} (score: {case['score']})")
        
        Note:
            - 搜索结果的相关性评分由底层搜索引擎决定
            - 如果没有任何匹配的案例，results 列表为空
            - 建议结合业务记忆使用，自动推荐相关案例
        """
        results = AnalysisCaseRepository(self.db).search(
            query=query,
            session_id=session_id,
            user_id=user_id,
            case_type=case_type,
            top_k=top_k,
        )
        return {
            "query": query,
            "results": [
                {
                    "case_id": record.id,
                    "case_type": record.case_type,
                    "title": record.title,
                    "score": score,
                    "keywords": record.keywords,
                    "payload": record.payload,
                    "created_at": record.created_at.isoformat(),
                }
                for record, score in results
            ],
        }


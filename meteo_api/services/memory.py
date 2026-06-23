from __future__ import annotations
"""
业务记忆服务模块

本模块提供用户偏好和历史记录的持久化存储功能，包括：
1. 写入和更新业务记忆（如用户偏好、最近操作等）
2. 查询会话相关的记忆列表
3. 支持按记忆类型和键名进行组织

业务记忆用于在多次对话之间保持上下文，提供个性化的服务体验。
例如，记录用户常用的评估阈值、偏好的文件格式等。
"""

from typing import Any

from sqlalchemy.orm import Session

from meteo_api.repositories import MemoryRepository, SessionRepository


class MemoryService:
    """
    业务记忆服务类
    
    负责管理用户的业务记忆数据，支持记忆的写入、更新和查询。
    记忆数据可以用于：
    - 记录用户偏好设置（如默认阈值、常用参数）
    - 保存最近的操作历史（如最后处理的文件）
    - 存储会话级别的临时状态
    
    Attributes:
        db: SQLAlchemy 数据库会话对象，用于数据库操作。
    """
    def __init__(self, db: Session):
        self.db = db

    def write(
        self,
        *,
        session_id: str | None,
        user_id: str | None,
        memory_type: str,
        key: str,
        value: dict[str, Any],
    ) -> dict[str, Any]:
        """
        接收用户要保存的记忆
        ↓
确认会话存在
        ↓
写入或更新记忆
        ↓
提交数据库
        ↓
返回结果

        写入或更新业务记忆
        
        将用户的偏好设置或状态信息保存到数据库中。如果相同 session_id、
        user_id、memory_type 和 key 的记忆已存在，则更新其值；
        否则创建新的记忆记录。
        
        使用场景：
        - 记录用户最后使用的评估阈值
        - 保存最近处理的文件信息
        - 存储用户的个性化配置
        - 记录会话级别的状态信息
        
        Args:
            session_id: 可选，会话 ID。将记忆关联到特定会话。
                       如果为 None，记忆可能是全局的或不关联特定会话。
            user_id: 可选，用户 ID。将记忆关联到特定用户。
                    如果为 None，记忆可能是全局的或不关联特定用户。
            memory_type: 记忆类型，描述记忆的用途。常见类型：
                        - 'preference': 用户偏好设置
                        - 'last_file': 最近处理的文件
                        - 'evaluation_preference': 评估偏好
                        - 'context': 上下文信息
            key: 记忆的键名，用于唯一标识该条记忆（在同一类型下）。
                应该是简洁且具有描述性的字符串，如 'last_threshold'、
                'micaps'、'netcdf' 等。
            value: 记忆的值，必须是字典类型。存储实际的业务数据，
                  如 {'threshold': 0.1}、{'file_id': 'xxx'} 等。
        
        Returns:
            dict: 包含记忆信息的字典，包括：
                - id: 记忆记录 ID
                - session_id: 会话 ID
                - user_id: 用户 ID
                - memory_type: 记忆类型
                - key: 记忆键名
                - value: 记忆值
        
        Example:
            >>> service = MemoryService(db_session)
            >>> result = service.write(
            ...     session_id="session_123",
            ...     user_id="user_456",
            ...     memory_type="evaluation_preference",
            ...     key="last_threshold",
            ...     value={"threshold": 0.1}
            ... )
            >>> print(f"Memory ID: {result['id']}")
        
        Note:
            - 相同的 (session_id, user_id, memory_type, key) 组合会被视为同一条记忆
            - 重复写入会覆盖之前的值（upsert 语义）
            - 记忆数据会永久存储在数据库中，除非手动删除
        """
        session = SessionRepository(self.db).get_or_create(session_id, user_id)
        record = MemoryRepository(self.db).upsert(
            session_id=session.id,
            user_id=user_id,
            memory_type=memory_type,
            key=key,
            value=value,
        )
        self.db.commit()
        return {
            "id": record.id,
            "session_id": session.id,
            "user_id": user_id,
            "memory_type": memory_type,
            "key": key,
            "value": value,
        }

    def list(self, session_id: str, user_id: str | None = None) -> dict[str, Any]:
        """
        列出会话相关的所有业务记忆
        
        查询指定会话下的所有记忆记录，可以选择性地过滤特定用户的记忆。
        用于在对话开始时加载用户的偏好和历史状态。
        
        Args:
            session_id: 会话 ID。必须提供，用于限定查询范围。
            user_id: 可选，用户 ID。如果提供，仅返回该用户的记忆；
                    如果为 None，返回该会话下所有用户的记忆。
        
        Returns:
            dict: 包含记忆列表的字典，结构如下：
                - session_id: 会话 ID（回显）
                - user_id: 用户 ID（回显，可能为 None）
                - memories: 记忆记录列表，每个记忆包含：
                    - id: 记忆记录 ID
                    - memory_type: 记忆类型
                    - key: 记忆键名
                    - value: 记忆值（字典）
                    - updated_at: 最后更新时间（ISO 格式字符串）
        
        Example:
            >>> service = MemoryService(db_session)
            >>> result = service.list(
            ...     session_id="session_123",
            ...     user_id="user_456"
            ... )
            >>> for memory in result["memories"]:
            ...     print(f"{memory['key']}: {memory['value']}")
        
        Note:
            - 记忆按更新时间排序（最新的在前或最后，取决于数据库实现）
            - 如果会话没有任何记忆，memories 列表为空
            - 可以结合 write() 方法实现记忆的增删改查完整功能
        """
        records = MemoryRepository(self.db).list_for_session(session_id, user_id=user_id)
        return {
            "session_id": session_id,
            "user_id": user_id,
            "memories": [
                {
                    "id": record.id,
                    "memory_type": record.memory_type,
                    "key": record.key,
                    "value": record.value,
                    "updated_at": record.updated_at.isoformat(),
                }
                for record in records
            ],
        }


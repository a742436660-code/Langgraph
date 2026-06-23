from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from meteo_api.models import (
    AnalysisCase,
    BusinessMemory,
    EvaluationRun,
    KnowledgeChunk,
    KnowledgeDocument,
    ParseResult,
    Report,
    SessionRecord,
    UploadedFile,
)

"""
models/records.py       定义数据库里有哪些表
repositories/records.py 定义怎么操作这些表
services/*.py           组织具体业务流程
routes.py               接收 HTTP 请求



"""


"""
这个函数用于把文本拆成关键词集合。

比如：

"MICAPS diamond 4 降水格点"
可能会变成类似：

{"micaps", "diamond", "4", "降水格点"}
它主要给 AnalysisCaseRepository.search() 用，也就是历史案例检索。
这里不是向量检索，而是关键词重叠匹配。

"""

def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {token.lower() for token in re.findall(r"[\w\-\.\u4e00-\u9fff]+", text)}


class SessionRepository:
    def __init__(self, db: Session):
        self.db = db

    def get(self, session_id: str) -> SessionRecord | None:
        return self.db.get(SessionRecord, session_id)

    def get_or_create(
        self,
        session_id: str | None = None,
        user_id: str | None = None,
        title: str | None = None,
    ) -> SessionRecord:
        if session_id:
            existing = self.get(session_id)
            if existing:
                return existing
        if session_id:
            record = SessionRecord(id=session_id, user_id=user_id, title=title)
        else:
            record = SessionRecord(user_id=user_id, title=title)
        self.db.add(record)
        self.db.flush()
        return record


class FileRepository:
    def __init__(self, db: Session):
        self.db = db

    def create_file(
        self,
        *,
        session_id: str | None,
        user_id: str | None,
        file_name: str,
        file_type: str,
        content_type: str | None,
        size_bytes: int,
        checksum: str,
        storage_path: str | None,
        source: str,
    ) -> UploadedFile:
        record = UploadedFile(
            session_id=session_id,
            user_id=user_id,
            file_name=file_name,
            file_type=file_type,
            content_type=content_type,
            size_bytes=size_bytes,
            checksum=checksum,
            storage_path=storage_path,
            source=source,
        )
        self.db.add(record)
        self.db.flush()
        return record

    def create_parse_result(
        self,
        *,
        file_id: str,
        format: str,
        summary: dict[str, Any],
        raw_result: dict[str, Any],
    ) -> ParseResult:
        record = ParseResult(
            file_id=file_id,
            format=format,
            summary=summary,
            raw_result=raw_result,
        )
        self.db.add(record)
        self.db.flush()
        return record

    def get_parse_result(self, parse_result_id: str) -> ParseResult | None:
        return self.db.get(ParseResult, parse_result_id)


class EvaluationRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(
        self,
        *,
        session_id: str | None,
        user_id: str | None,
        question: str | None,
        observed: Any,
        forecast: Any,
        metrics_requested: list[str] | None,
        threshold: float,
        missing_values: list[float],
        result: dict[str, Any],
    ) -> EvaluationRun:
        record = EvaluationRun(
            session_id=session_id,
            user_id=user_id,
            question=question,
            observed=observed,
            forecast=forecast,
            metrics_requested=metrics_requested,
            threshold=threshold,
            missing_values=missing_values,
            result=result,
        )
        self.db.add(record)
        self.db.flush()
        return record

    def get(self, evaluation_id: str) -> EvaluationRun | None:
        return self.db.get(EvaluationRun, evaluation_id)


class MemoryRepository:
    def __init__(self, db: Session):
        self.db = db

    def upsert(
        self,
        *,
        session_id: str | None,
        user_id: str | None,
        memory_type: str,
        key: str,
        value: dict[str, Any],
    ) -> BusinessMemory:
        statement = select(BusinessMemory).where(
            BusinessMemory.session_id == session_id,
            BusinessMemory.user_id == user_id,
            BusinessMemory.memory_type == memory_type,
            BusinessMemory.key == key,
        )
        existing = self.db.execute(statement).scalar_one_or_none()
        if existing:
            existing.value = value
            self.db.flush()
            return existing
        record = BusinessMemory(
            session_id=session_id,
            user_id=user_id,
            memory_type=memory_type,
            key=key,
            value=value,
        )
        self.db.add(record)
        self.db.flush()
        return record

    def list_for_session(
        self,
        session_id: str | None,
        user_id: str | None = None,
    ) -> list[BusinessMemory]:
        statement = select(BusinessMemory)
        if session_id:
            statement = statement.where(BusinessMemory.session_id == session_id)
        if user_id:
            statement = statement.where(BusinessMemory.user_id == user_id)
        return list(self.db.execute(statement).scalars())


class AnalysisCaseRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(
        self,
        *,
        session_id: str | None,
        user_id: str | None,
        case_type: str,
        title: str,
        query: str | None,
        keywords: Iterable[str],
        payload: dict[str, Any],
    ) -> AnalysisCase:
        record = AnalysisCase(
            session_id=session_id,
            user_id=user_id,
            case_type=case_type,
            title=title,
            query=query,
            keywords=list(keywords),
            payload=payload,
        )
        self.db.add(record)
        self.db.flush()
        return record

    def search(
        self,
        *,
        query: str,
        session_id: str | None = None,
        user_id: str | None = None,
        case_type: str | None = None,
        top_k: int = 5,
    ) -> list[tuple[AnalysisCase, float]]:
        statement = select(AnalysisCase).order_by(AnalysisCase.created_at.desc()).limit(200)
        if session_id:
            statement = statement.where(AnalysisCase.session_id == session_id)
        if user_id:
            statement = statement.where(AnalysisCase.user_id == user_id)
        if case_type:
            statement = statement.where(AnalysisCase.case_type == case_type)

        query_tokens = _tokens(query)
        scored: list[tuple[AnalysisCase, float]] = []
        for record in self.db.execute(statement).scalars():
            case_tokens = _tokens(record.title) | _tokens(record.query)
            case_tokens |= {str(token).lower() for token in (record.keywords or [])}
            overlap = len(query_tokens & case_tokens)
            substring_bonus = 1 if record.query and query.lower() in record.query.lower() else 0
            score = float(overlap + substring_bonus)
            if score > 0 or not query_tokens:
                scored.append((record, score))

        scored.sort(key=lambda item: (item[1], item[0].created_at), reverse=True)
        return scored[:top_k]


class ReportRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(
        self,
        *,
        session_id: str | None,
        report_type: str,
        title: str,
        source_ref_id: str | None,
        input_payload: dict[str, Any],
        text: str | None = None,
    ) -> Report:
        record = Report(
            session_id=session_id,
            report_type=report_type,
            title=title,
            source_ref_id=source_ref_id,
            input_payload=input_payload,
            text=text,
        )
        self.db.add(record)
        self.db.flush()
        return record


class KnowledgeRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_document(self, document_id: str) -> KnowledgeDocument | None:
        return self.db.get(KnowledgeDocument, document_id)

    def find_document_by_hash(self, content_hash: str) -> KnowledgeDocument | None:
        statement = select(KnowledgeDocument).where(KnowledgeDocument.content_hash == content_hash)
        return self.db.execute(statement).scalar_one_or_none()

    def list_documents(self) -> list[KnowledgeDocument]:
        statement = select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc())
        return list(self.db.execute(statement).scalars())

    def create_document(
        self,
        *,
        title: str,
        source: str | None,
        content_hash: str,
        tags: list[str],
        doc_metadata: dict[str, Any],
    ) -> KnowledgeDocument:
        document = KnowledgeDocument(
            title=title,
            source=source,
            content_hash=content_hash,
            tags=tags,
            doc_metadata=doc_metadata,
        )
        self.db.add(document)
        self.db.flush()
        return document

    def create_chunk(
        self,
        *,
        document_id: str,
        chunk_index: int,
        chroma_id: str,
        content: str,
        content_hash: str,
        char_count: int,
        chunk_metadata: dict[str, Any],
    ) -> KnowledgeChunk:
        chunk = KnowledgeChunk(
            document_id=document_id,
            chunk_index=chunk_index,
            chroma_id=chroma_id,
            content=content,
            content_hash=content_hash,
            char_count=char_count,
            chunk_metadata=chunk_metadata,
        )
        self.db.add(chunk)
        self.db.flush()
        return chunk

    def list_chunks(self) -> list[KnowledgeChunk]:
        statement = select(KnowledgeChunk).order_by(KnowledgeChunk.created_at.asc())
        return list(self.db.execute(statement).scalars())

    def list_chunks_for_document(self, document_id: str) -> list[KnowledgeChunk]:
        statement = (
            select(KnowledgeChunk)
            .where(KnowledgeChunk.document_id == document_id)
            .order_by(KnowledgeChunk.chunk_index.asc())
        )
        return list(self.db.execute(statement).scalars())

    def update_chunk_count(self, document: KnowledgeDocument, chunk_count: int) -> None:
        document.chunk_count = chunk_count
        self.db.flush()

    def delete_document(self, document: KnowledgeDocument) -> None:
        self.db.delete(document)
        self.db.flush()

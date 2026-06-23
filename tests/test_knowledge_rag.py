from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
import math
import sys
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meteo_api.api.routes import get_knowledge_service
from meteo_api.core.database import Base, create_db_engine, get_db
from meteo_api.graph.service import ChatGraphService, get_chat_service
from meteo_api.main import app
from meteo_api.models import records  # noqa: F401
from meteo_api.services.knowledge import KnowledgeService


class FakeLLM:
    def invoke(self, _messages):
        return SimpleNamespace(content="知识库测试回答")


class FakeEmbeddingService:
    terms = ["降水", "等级", "mae", "rmse", "netcdf", "温度"]

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            lower = text.lower()
            vector = [float(lower.count(term)) for term in self.terms]
            vector.append(float(len(text)) / 1000.0)
            vectors.append(vector)
        return vectors


class FakeVectorStore:
    def __init__(self):
        self.records: dict[str, dict[str, Any]] = {}

    def add(
        self,
        *,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None:
        for item_id, embedding, document, metadata in zip(ids, embeddings, documents, metadatas):
            self.records[item_id] = {
                "embedding": embedding,
                "document": document,
                "metadata": metadata,
            }

    def query(self, *, embedding: list[float], top_k: int) -> list[dict[str, Any]]:
        scored = []
        for item_id, record in self.records.items():
            score = _cosine(embedding, record["embedding"])
            if score > 0:
                scored.append((score, item_id, record))
        scored.sort(reverse=True)
        return [
            {
                "id": item_id,
                "content": record["document"],
                "metadata": record["metadata"],
                "score": score,
            }
            for score, item_id, record in scored[:top_k]
        ]

    def delete(self, ids: list[str]) -> None:
        for item_id in ids:
            self.records.pop(item_id, None)

    def reset(self) -> None:
        self.records.clear()


def _cosine(left: list[float], right: list[float]) -> float:
    numerator = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if not left_norm or not right_norm:
        return 0.0
    return numerator / (left_norm * right_norm)


@pytest.fixture
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'knowledge.db'}")
    Base.metadata.create_all(bind=engine)
    testing_session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        future=True,
    )
    embedding = FakeEmbeddingService()
    vector_store = FakeVectorStore()

    def override_get_db() -> Generator[Session, None, None]:
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    def override_knowledge_service(db: Session = Depends(get_db)) -> KnowledgeService:
        return KnowledgeService(db, embedding_service=embedding, vector_store=vector_store)

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_chat_service] = lambda: ChatGraphService(llm=FakeLLM())
    app.dependency_overrides[get_knowledge_service] = override_knowledge_service
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_knowledge_ingest_search_list_delete(client: TestClient):
    content = "降水等级标准：小雨、中雨、大雨、暴雨用于业务预警判断。"
    response = client.post(
        "/knowledge/ingest",
        data={"title": "降水等级规则", "source": "unit-test", "tags": "降水,等级"},
        files={"file": ("rain.md", content.encode("utf-8"), "text/markdown")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["document_id"]
    assert body["chunk_count"] == 1
    assert body["duplicate"] is False

    documents = client.get("/knowledge/documents")
    assert documents.status_code == 200
    assert documents.json()["documents"][0]["title"] == "降水等级规则"

    search = client.post("/knowledge/search", json={"query": "降水等级怎么判断", "top_k": 3})
    assert search.status_code == 200
    results = search.json()["results"]
    assert results
    assert "降水等级标准" in results[0]["content"]

    delete = client.delete(f"/knowledge/documents/{body['document_id']}")
    assert delete.status_code == 200
    assert delete.json()["deleted"] is True

    search_after_delete = client.post("/knowledge/search", json={"query": "降水等级怎么判断", "top_k": 3})
    assert search_after_delete.status_code == 200
    assert search_after_delete.json()["results"] == []


def test_chat_includes_knowledge_refs_from_database_fallback(client: TestClient):
    content = "降水等级标准：24 小时降水量达到 50 毫米以上通常可称为暴雨。"
    ingest = client.post(
        "/knowledge/ingest",
        data={"title": "降水等级规则", "source": "unit-test"},
        files={"file": ("rain.txt", content.encode("utf-8"), "text/plain")},
    )
    assert ingest.status_code == 200

    response = client.post(
        "/chat",
        json={
            "message": "降水等级怎么判断？",
            "session_id": "knowledge-chat",
            "user_id": "knowledge-user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    refs = body["artifacts"]["llm_context"]["knowledge_refs"]
    assert refs
    assert refs[0]["title"] == "降水等级规则"
    assert "50 毫米" in refs[0]["content"]

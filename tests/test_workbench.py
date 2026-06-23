from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from meteo_api.core.database import Base, create_db_engine, get_db
from meteo_api.graph.service import ChatGraphService, get_chat_service
from meteo_api.main import app
from meteo_api.models import records  # noqa: F401


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_MICAPS = PROJECT_ROOT / "samples" / "sample_micaps_diamond4.txt"


class FakeLLM:
    def invoke(self, _messages):
        return SimpleNamespace(content="测试中文分析回答")


@pytest.fixture
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'workbench.db'}")
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        future=True,
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_chat_service] = lambda: ChatGraphService(llm=FakeLLM())
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_static_workbench_served(client: TestClient):
    app_response = client.get("/app")
    js_response = client.get("/static/app.js")
    css_response = client.get("/static/app.css")

    assert app_response.status_code == 200
    assert "气象分析工作台" in app_response.text
    assert js_response.status_code == 200
    assert css_response.status_code == 200


def test_chat_file_upload_analyzes_and_writes_memory(client: TestClient):
    with SAMPLE_MICAPS.open("rb") as file_obj:
        response = client.post(
            "/chat/file",
            data={
                "message": "请分析这个 MICAPS 文件",
                "session_id": "workbench-session",
                "user_id": "workbench-user",
                "include_values": "false",
            },
            files={"file": ("sample_micaps_diamond4.txt", file_obj, "text/plain")},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "workbench-session"
    assert body["route"] == "micaps"
    assert body["answer"] == "测试中文分析回答"
    assert body["artifacts"]["parse_result_id"]
    assert body["artifacts"]["report_id"]

    memory = client.get("/sessions/workbench-session/memory?user_id=workbench-user")
    assert memory.status_code == 200
    memories = memory.json()["memories"]
    assert memories
    assert memories[0]["memory_type"] == "last_file"
    assert memories[0]["value"]["parse_result_id"] == body["artifacts"]["parse_result_id"]


def test_chat_parse_result_reuses_ingested_result(client: TestClient):
    ingest = client.post(
        "/files/ingest",
        json={
            "path": str(SAMPLE_MICAPS),
            "session_id": "parse-result-session",
            "user_id": "workbench-user",
            "question": "先入库",
        },
    )
    assert ingest.status_code == 200
    parse_result_id = ingest.json()["parse_result_id"]

    response = client.post(
        "/chat/parse-result",
        json={
            "message": "继续分析这个文件",
            "parse_result_id": parse_result_id,
            "session_id": "parse-result-session",
            "user_id": "workbench-user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "micaps"
    assert body["answer"] == "测试中文分析回答"
    assert body["artifacts"]["parse_result_id"] == parse_result_id
    assert body["artifacts"]["report_id"]

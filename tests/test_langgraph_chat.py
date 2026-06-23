from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SAMPLE_MICAPS = PROJECT_ROOT / "samples" / "sample_micaps_diamond4.txt"

from meteo_api.core.database import Base, create_db_engine, get_db
from meteo_api.core.errors import AppError
from meteo_api.graph.service import ChatGraphService, get_chat_service
from meteo_api.main import app
from meteo_api.models import records  # noqa: F401


class FakeLLM:
    def invoke(self, messages):
        prompt = getattr(messages[-1], "content", str(messages[-1]))
        if "流程类型：evaluation" in prompt:
            return SimpleNamespace(content="这是预报评估回答。")
        if "流程类型：micaps" in prompt:
            return SimpleNamespace(content="这是 MICAPS 文件分析回答。")
        return SimpleNamespace(content="这是通用气象问答回答。")


def _missing_llm():
    raise AppError(
        "DeepSeek API key is not configured.",
        status_code=503,
        code="llm_not_configured",
    )


@pytest.fixture
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'chat.db'}")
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


@pytest.fixture
def missing_key_client(tmp_path: Path) -> Generator[TestClient, None, None]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'missing-key.db'}")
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
    app.dependency_overrides[get_chat_service] = lambda: ChatGraphService(llm_factory=_missing_llm)
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_chat_micaps_path_builds_artifacts(client: TestClient):
    response = client.post(
        "/chat",
        json={
            "message": "请分析这个 MICAPS 降水格点文件并生成简报",
            "session_id": "chat-micaps",
            "user_id": "chat-user",
            "path": str(SAMPLE_MICAPS),
            "include_values": False,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "chat-micaps"
    assert body["route"] == "micaps"
    assert body["answer"] == "这是 MICAPS 文件分析回答。"
    assert body["artifacts"]["parse_result_id"]
    assert body["artifacts"]["case_results"]
    assert body["artifacts"]["report_id"]
    assert body["artifacts"]["llm_context"]["file_summary"]["summary"]["max"] == 6.0


def test_chat_evaluation_builds_artifacts(client: TestClient):
    response = client.post(
        "/chat",
        json={
            "message": "请计算 MAE、RMSE、CORR、TS，并给出业务解释",
            "session_id": "chat-eval",
            "user_id": "chat-user",
            "observed": [1, 2, 3],
            "forecast": [1.5, 2.5, 2.0],
            "metrics": ["mae", "rmse", "corr", "ts"],
            "threshold": 2,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "evaluation"
    assert body["answer"] == "这是预报评估回答。"
    assert body["artifacts"]["evaluation_id"]
    assert body["artifacts"]["case_results"]
    assert body["artifacts"]["llm_context"]["evaluation_result"]["metrics"]["ts"] == 1.0


def test_chat_general_question_does_not_trigger_file_or_evaluation(client: TestClient):
    response = client.post(
        "/chat",
        json={
            "message": "请解释 MICAPS diamond 4 文件中 forecast_hour 的含义",
            "session_id": "chat-general",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "general"
    assert body["answer"] == "这是通用气象问答回答。"
    assert "parse_result_id" not in body["artifacts"]
    assert "evaluation_id" not in body["artifacts"]


def test_chat_missing_key_returns_503_but_tools_still_work(missing_key_client: TestClient):
    response = missing_key_client.post(
        "/chat",
        json={
            "message": "请解释 MICAPS diamond 4",
            "session_id": "missing-key",
        },
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_not_configured"

    tools_response = missing_key_client.post(
        "/evaluate",
        json={
            "observed": [1, 2, 3],
            "forecast": [1.5, 2.5, 2.0],
            "metrics": ["mae"],
        },
    )
    assert tools_response.status_code == 200
    assert tools_response.json()["metrics"]["mae"] == pytest.approx(2 / 3)


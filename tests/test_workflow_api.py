from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from meteo_api.core.database import Base, create_db_engine, get_db
from meteo_api.main import app
from meteo_api.models import records  # noqa: F401


@pytest.fixture
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'api.db'}")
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
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_files_ingest_cases_memory_and_report_context(client: TestClient):
    ingest = client.post(
        "/files/ingest",
        json={
            "path": "samples/sample_micaps_diamond4.txt",
            "session_id": "api-session",
            "user_id": "api-user",
            "question": "请分析 MICAPS diamond 4 降水格点",
            "include_values": False,
        },
    )

    assert ingest.status_code == 200
    ingest_body = ingest.json()
    assert ingest_body["file_type"] == "micaps"
    assert ingest_body["summary"]["grid"]["lon_count"] == 3

    cases = client.post(
        "/cases/search",
        json={
            "session_id": "api-session",
            "query": "MICAPS 降水格点 diamond 4",
            "top_k": 3,
        },
    )
    assert cases.status_code == 200
    assert cases.json()["results"]

    memory = client.get("/sessions/api-session/memory")
    assert memory.status_code == 200
    assert memory.json()["memories"]

    report = client.post(
        "/reports/micaps",
        json={
            "session_id": "api-session",
            "parse_result_id": ingest_body["parse_result_id"],
            "question": "生成业务简报",
            "case_results": cases.json()["results"],
        },
    )
    assert report.status_code == 200
    assert report.json()["llm_context"]["file_summary"]["summary"]["max"] == 6.0


def test_evaluations_endpoint_saves_case_and_report_context(client: TestClient):
    evaluation = client.post(
        "/evaluations",
        json={
            "session_id": "eval-session",
            "user_id": "api-user",
            "question": "计算 MAE RMSE CORR TS",
            "observed": [1, 2, 3],
            "forecast": [1.5, 2.5, 2.0],
            "metrics": ["mae", "rmse", "corr", "ts"],
            "threshold": 2,
        },
    )

    assert evaluation.status_code == 200
    evaluation_body = evaluation.json()
    assert evaluation_body["metrics"]["ts"] == 1.0

    cases = client.post(
        "/cases/search",
        json={"session_id": "eval-session", "query": "MAE RMSE TS 评估"},
    )
    assert cases.status_code == 200
    assert cases.json()["results"]

    report = client.post(
        "/reports/evaluation",
        json={
            "session_id": "eval-session",
            "evaluation_id": evaluation_body["evaluation_id"],
            "question": "生成评估报告",
        },
    )
    assert report.status_code == 200
    assert report.json()["llm_context"]["evaluation_result"]["metrics"]["mae"] == evaluation_body["metrics"]["mae"]


def test_memory_write_endpoint(client: TestClient):
    response = client.post(
        "/memory",
        json={
            "session_id": "memory-session",
            "user_id": "api-user",
            "memory_type": "preference",
            "key": "report_style",
            "value": {"style": "short_briefing"},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "memory-session"
    assert body["value"] == {"style": "short_briefing"}

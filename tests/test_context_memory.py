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

from meteo_api.core.database import Base, create_db_engine, get_db
from meteo_api.graph.service import ChatGraphService, get_chat_service
from meteo_api.main import app
from meteo_api.models import records  # noqa: F401


class FakeLLM:
    def invoke(self, _messages):
        return SimpleNamespace(content="上下文测试回答")


@pytest.fixture
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'context.db'}")
    Base.metadata.create_all(bind=engine)
    testing_session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        future=True,
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = testing_session()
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


def _sample_netcdf(path: Path) -> Path:
    import numpy as np
    import xarray as xr

    dataset = xr.Dataset(
        {
            "tp": (("lat", "lon"), np.array([[0.0, 1.0], [2.0, 3.0]])),
            "t2m": (("lat", "lon"), np.array([[280.0, 281.0], [282.0, 283.0]])),
        },
        coords={"lat": [30.0, 31.0], "lon": [110.0, 111.0]},
    )
    dataset.to_netcdf(path)
    return path


def _upload_nc(client: TestClient, path: Path, session_id: str = "ctx-file") -> dict:
    with path.open("rb") as file_obj:
        response = client.post(
            "/chat/file",
            data={
                "message": "请分析这个 NetCDF 文件",
                "session_id": session_id,
                "user_id": "ctx-user",
                "variable": "tp",
            },
            files={"file": ("sample.nc", file_obj, "application/x-netcdf")},
        )
    assert response.status_code == 200
    return response.json()


def test_chat_reuses_recent_file_context(client: TestClient, tmp_path: Path):
    upload = _upload_nc(client, _sample_netcdf(tmp_path / "sample.nc"))
    parse_result_id = upload["artifacts"]["parse_result_id"]

    response = client.post(
        "/chat",
        json={
            "message": "继续分析这个文件",
            "session_id": "ctx-file",
            "user_id": "ctx-user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "netcdf"
    assert body["artifacts"]["parse_result_id"] == parse_result_id
    assert body["artifacts"]["context_memory"]["type"] == "active_artifact"


def test_chat_switches_netcdf_variable_from_context(client: TestClient, tmp_path: Path):
    upload = _upload_nc(client, _sample_netcdf(tmp_path / "sample.nc"), session_id="ctx-variable")
    parse_result_id = upload["artifacts"]["parse_result_id"]

    response = client.post(
        "/chat",
        json={
            "message": "换成 t2m 分析",
            "session_id": "ctx-variable",
            "user_id": "ctx-user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["artifacts"]["parse_result_id"] == parse_result_id
    assert body["artifacts"]["summary"]["selected_variable"] == "t2m"
    assert body["artifacts"]["summary"]["selected_summary"]["max"] == 283.0
    assert body["artifacts"]["llm_context"]["netcdf_summary"]["selected_variable"] == "t2m"


def test_general_question_does_not_reuse_recent_file(client: TestClient, tmp_path: Path):
    _upload_nc(client, _sample_netcdf(tmp_path / "sample.nc"), session_id="ctx-general")

    response = client.post(
        "/chat",
        json={
            "message": "解释 NetCDF 数据维度是什么意思",
            "session_id": "ctx-general",
            "user_id": "ctx-user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "general"
    assert "parse_result_id" not in body["artifacts"]


def test_chat_reuses_recent_evaluation_context(client: TestClient, tmp_path: Path):
    first = client.post(
        "/chat",
        json={
            "message": "请生成预报质量评估报告",
            "session_id": "ctx-eval",
            "user_id": "ctx-user",
            "observed": [1, 2, 3],
            "forecast": [1.5, 2.5, 2.0],
            "metrics": ["mae", "rmse", "corr", "ts"],
            "threshold": 2,
        },
    )
    assert first.status_code == 200
    evaluation_id = first.json()["artifacts"]["evaluation_id"]

    response = client.post(
        "/chat",
        json={
            "message": "继续解释这个评分",
            "session_id": "ctx-eval",
            "user_id": "ctx-user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "evaluation"
    assert body["artifacts"]["evaluation_id"] == evaluation_id


def test_clear_context_stops_recent_file_reuse(client: TestClient, tmp_path: Path):
    _upload_nc(client, _sample_netcdf(tmp_path / "sample.nc"), session_id="ctx-clear")

    clear = client.post("/sessions/ctx-clear/context/clear?user_id=ctx-user")
    assert clear.status_code == 200

    response = client.post(
        "/chat",
        json={
            "message": "继续分析这个文件",
            "session_id": "ctx-clear",
            "user_id": "ctx-user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "general"
    assert "parse_result_id" not in body["artifacts"]

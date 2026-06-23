from pathlib import Path

import numpy as np
import xarray as xr
from fastapi.testclient import TestClient

from meteo_api.main import app


client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_root_endpoint_lists_available_routes():
    response = client.get("/")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["docs"] == "/docs"
    assert body["endpoints"]["evaluate"] == "POST /evaluate"


def test_openapi_documents_file_uploads():
    response = client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    micaps_content = paths["/parse_micaps"]["post"]["requestBody"]["content"]
    nc_content = paths["/parse_nc"]["post"]["requestBody"]["content"]
    assert "multipart/form-data" in micaps_content
    assert "multipart/form-data" in nc_content
    assert (
        micaps_content["multipart/form-data"]["schema"]["properties"]["file"]["format"]
        == "binary"
    )


def test_parse_micaps_endpoint():
    response = client.post(
        "/parse_micaps",
        json={
            "content": (
                "diamond 4 demo grid\n"
                "2024 5 1 8 24 500 1 1 100 102 20 21 3 2 1 0 10 1 0\n"
                "1 2 3\n"
                "4 5 6\n"
            ),
            "include_values": True,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["metadata"]["grid"]["lon_count"] == 3
    assert body["values"] == [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]


def test_parse_nc_endpoint(tmp_path: Path):
    path = tmp_path / "sample.nc"
    dataset = xr.Dataset(
        {"rain": (("lat", "lon"), np.array([[0.0, 1.0], [2.0, 3.0]]))},
        coords={"lat": [30.0, 31.0], "lon": [110.0, 111.0]},
    )
    dataset.to_netcdf(path)

    response = client.post(
        "/parse_nc",
        json={"path": str(path), "variable": "rain", "include_values": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["values"] == [[0.0, 1.0], [2.0, 3.0]]
    assert body["variables"]["rain"]["max_location"]["coordinates"] == {
        "lat": 31.0,
        "lon": 111.0,
    }


def test_evaluate_endpoint():
    response = client.post(
        "/evaluate",
        json={
            "observed": [1, 2, 3],
            "forecast": [1.5, 2.5, 2.0],
            "threshold": 2,
        },
    )

    assert response.status_code == 200
    assert response.json()["metrics"]["ts"] == 1.0

from pathlib import Path

from meteo_api.netcdf import parse_netcdf_path


def test_parse_netcdf_selected_variable(tmp_path: Path):
    import numpy as np
    import xarray as xr

    path = tmp_path / "sample.nc"
    dataset = xr.Dataset(
        {
            "rain": (("lat", "lon"), np.array([[0.0, 1.0], [2.0, 3.0]])),
        },
        coords={
            "lat": [30.0, 31.0],
            "lon": [110.0, 111.0],
        },
        attrs={"source": "unit-test"},
    )
    dataset.to_netcdf(path)

    payload = parse_netcdf_path(path, variable="rain", include_values=True)

    assert payload["dims"] == {"lat": 2, "lon": 2}
    assert payload["attrs"] == {"source": "unit-test"}
    assert payload["variables"]["rain"]["shape"] == [2, 2]
    assert payload["variables"]["rain"]["max_location"] == {
        "indices": {"lat": 1, "lon": 1},
        "coordinates": {"lat": 31.0, "lon": 111.0},
    }
    assert payload["variables"]["rain"]["min_location"] == {
        "indices": {"lat": 0, "lon": 0},
        "coordinates": {"lat": 30.0, "lon": 110.0},
    }
    assert payload["values"] == [[0.0, 1.0], [2.0, 3.0]]

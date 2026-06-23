from meteo_api.micaps import micaps_to_payload, parse_micaps_diamond4_text


def test_parse_micaps_diamond4_grid():
    text = """diamond 4 demo grid
2024 5 1 8 24 500 1 1 100 102 20 21 3 2 1 0 10 1 0
1 2 3
4 5 6
"""

    parsed = parse_micaps_diamond4_text(text, encoding="utf-8")
    payload = micaps_to_payload(parsed, include_values=True)

    assert payload["description"] == "demo grid"
    assert payload["metadata"]["datetime"] == {
        "year": 2024,
        "month": 5,
        "day": 1,
        "hour": 8,
    }
    assert payload["coordinates"]["longitudes"] == [100, 101, 102]
    assert payload["coordinates"]["latitudes"] == [20, 21]
    assert payload["values"] == [[1, 2, 3], [4, 5, 6]]
    assert payload["metadata"]["summary"]["mean"] == 3.5


def test_parse_micaps_omits_large_values():
    text = """diamond 4 demo grid
2024 5 1 8 24 500 1 1 100 102 20 21 3 2 1 0 10 1 0
1 2 3 4 5 6
"""

    parsed = parse_micaps_diamond4_text(text)
    payload = micaps_to_payload(parsed, include_values=True, max_values=5)

    assert payload["values_included"] is False
    assert "values_omitted_reason" in payload


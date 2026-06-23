from meteo_api.metrics import evaluate_metrics


def test_evaluate_default_metrics():
    result = evaluate_metrics(
        observed=[1, 2, 3, 9999],
        forecast=[1.5, 2.5, 2.0, 0],
        threshold=2,
        missing_values=[9999],
    )

    assert result["sample_count"] == 4
    assert result["valid_count"] == 3
    assert result["dropped_count"] == 1
    assert round(result["metrics"]["mae"], 6) == 0.666667
    assert round(result["metrics"]["rmse"], 6) == 0.707107
    assert round(result["metrics"]["corr"], 6) == 0.5
    assert result["metrics"]["ts"] == 1.0
    assert result["contingency"] == {
        "hits": 2,
        "misses": 0,
        "false_alarms": 0,
        "correct_negatives": 1,
    }


def test_nested_arrays_are_flattened():
    result = evaluate_metrics(
        observed=[[1, 2], [3, 4]],
        forecast=[[1, 2], [3, 5]],
        metrics=["mae"],
    )

    assert result["metrics"]["mae"] == 0.25

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Sequence


NumberTree = Any


@dataclass(frozen=True)
class MetricResult:
    name: str
    value: float | None


def flatten_numbers(values: NumberTree) -> list[float]:
    """Flatten nested numeric lists/tuples into a single list of floats."""
    flattened: list[float] = []

    def walk(item: Any) -> None:
        if isinstance(item, (list, tuple)):
            for child in item:
                walk(child)
            return
        if isinstance(item, bool):
            raise ValueError("Boolean values are not valid numeric inputs.")
        try:
            flattened.append(float(item))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Non-numeric value found: {item!r}") from exc

    walk(values)
    return flattened


def clean_pairs(
    observed: Sequence[float],
    forecast: Sequence[float],
    missing_values: Iterable[float] | None = None,
) -> tuple[list[float], list[float], int]:
    if len(observed) != len(forecast):
        raise ValueError(
            f"Observed and forecast arrays must have the same length: "
            f"{len(observed)} != {len(forecast)}"
        )

    missing = {float(value) for value in (missing_values or [])}
    clean_observed: list[float] = []
    clean_forecast: list[float] = []
    dropped = 0

    for obs, fcst in zip(observed, forecast):
        if (
            math.isnan(obs)
            or math.isnan(fcst)
            or math.isinf(obs)
            or math.isinf(fcst)
            or obs in missing
            or fcst in missing
        ):
            dropped += 1
            continue
        clean_observed.append(obs)
        clean_forecast.append(fcst)

    return clean_observed, clean_forecast, dropped


def mean_absolute_error(observed: Sequence[float], forecast: Sequence[float]) -> float | None:
    if not observed:
        return None
    return sum(abs(fcst - obs) for obs, fcst in zip(observed, forecast)) / len(observed)


def root_mean_square_error(
    observed: Sequence[float],
    forecast: Sequence[float],
) -> float | None:
    if not observed:
        return None
    mse = sum((fcst - obs) ** 2 for obs, fcst in zip(observed, forecast)) / len(observed)
    return math.sqrt(mse)


def pearson_corr(observed: Sequence[float], forecast: Sequence[float]) -> float | None:
    n = len(observed)
    if n < 2:
        return None

    mean_obs = sum(observed) / n
    mean_fcst = sum(forecast) / n
    obs_anom = [value - mean_obs for value in observed]
    fcst_anom = [value - mean_fcst for value in forecast]
    numerator = sum(obs * fcst for obs, fcst in zip(obs_anom, fcst_anom))
    obs_denominator = math.sqrt(sum(value * value for value in obs_anom))
    fcst_denominator = math.sqrt(sum(value * value for value in fcst_anom))

    if obs_denominator == 0 or fcst_denominator == 0:
        return None
    return numerator / (obs_denominator * fcst_denominator)


def threat_score(
    observed: Sequence[float],
    forecast: Sequence[float],
    threshold: float,
) -> tuple[float | None, dict[str, int]]:
    hits = misses = false_alarms = correct_negatives = 0

    for obs, fcst in zip(observed, forecast):
        obs_event = obs >= threshold
        fcst_event = fcst >= threshold
        if obs_event and fcst_event:
            hits += 1
        elif obs_event and not fcst_event:
            misses += 1
        elif not obs_event and fcst_event:
            false_alarms += 1
        else:
            correct_negatives += 1

    denominator = hits + misses + false_alarms
    value = None if denominator == 0 else hits / denominator
    return value, {
        "hits": hits,
        "misses": misses,
        "false_alarms": false_alarms,
        "correct_negatives": correct_negatives,
    }


def evaluate_metrics(
    observed: NumberTree,
    forecast: NumberTree,
    metrics: Sequence[str] | None = None,
    threshold: float = 0.1,
    missing_values: Iterable[float] | None = None,
) -> dict[str, Any]:
    raw_observed = flatten_numbers(observed)
    raw_forecast = flatten_numbers(forecast)
    clean_observed, clean_forecast, dropped = clean_pairs(
        raw_observed,
        raw_forecast,
        missing_values=missing_values,
    )
    requested = [metric.lower() for metric in (metrics or ["mae", "rmse", "corr", "ts"])]
    unsupported = sorted(set(requested) - {"mae", "rmse", "corr", "ts"})
    if unsupported:
        raise ValueError(f"Unsupported metric(s): {', '.join(unsupported)}")

    results: dict[str, Any] = {}
    contingency: dict[str, int] | None = None

    for metric in requested:
        if metric == "mae":
            results["mae"] = mean_absolute_error(clean_observed, clean_forecast)
        elif metric == "rmse":
            results["rmse"] = root_mean_square_error(clean_observed, clean_forecast)
        elif metric == "corr":
            results["corr"] = pearson_corr(clean_observed, clean_forecast)
        elif metric == "ts":
            results["ts"], contingency = threat_score(
                clean_observed,
                clean_forecast,
                threshold=threshold,
            )

    payload: dict[str, Any] = {
        "metrics": results,
        "sample_count": len(raw_observed),
        "valid_count": len(clean_observed),
        "dropped_count": dropped,
    }
    if "ts" in requested:
        payload["threshold"] = threshold
        payload["contingency"] = contingency
    return payload


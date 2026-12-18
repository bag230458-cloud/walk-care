"""분석 결과의 공통 요약 빌더 (오른발 NPZ 실행기와 양발 CSV 실행기 공유)."""
from __future__ import annotations

from typing import Any


def channel_summary(channel: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "sensor", "available", "quality", "quality_reasons", "rag_eligible",
        "saturation_ratio", "near_saturation_ratio", "contact_high_adc", "contact_low_adc",
        "initial_contact_at_start", "open_contact_at_end", "tainted_open_at_end",
        "contact_ratio", "contact_count_all", "gait_contact_count",
        "gap_affected_contact_event_count", "nonfinite_affected_contact_event_count",
        "discontinuity_excluded_interval_count", "nonfinite_sample_count",
        "contact_duration_ms", "contact_interval_ms", "threshold_sensitivity",
        "periodicity_autocorr",
    )
    return {key: channel.get(key) for key in keys}


def gyro_summary(gyro: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "available", "quality", "quality_reasons", "rag_eligible", "input_source",
        "gyro_bias_correction", "magnitude_rad_s", "high_activity_threshold_rad_s",
        "high_activity_ratio", "rest_threshold_rad_s", "rest_min_ms", "rest_ratio",
        "stop_period_count", "stop_duration_ms", "stop_periods", "stop_period_note",
        "gyro_contact_alignment",
    )
    return {key: gyro.get(key) for key in keys}


def side_summary(side: dict[str, Any]) -> dict[str, Any]:
    if not side.get("available"):
        return {"available": False, "reason": side.get("reason", "side_missing")}
    return {
        "available": True,
        "heel": channel_summary(side.get("heel") or {}),
        "ball": channel_summary(side.get("ball") or {}),
        "heel_ball_pattern": side.get("heel_ball_pattern"),
        "gyro": gyro_summary(side.get("gyro") or {}),
    }


def build_summary(
    analysis: dict[str, Any],
    *,
    generated_from: str,
    scope: str,
    input_meta: dict[str, Any],
    limitations: list[str],
) -> dict[str, Any]:
    rag = analysis["rag_evidence"]
    return {
        "schema_version": "balance_summary_v3",
        "generated_from": generated_from,
        "scope": scope,
        "analysis_schema_version": analysis["schema_version"],
        "generated_at_unix_sec": analysis["generated_at_unix_sec"],
        "not_for_diagnosis": True,
        "input": input_meta,
        "time": {
            "n_samples": analysis["time"]["n_samples"],
            "t_ms_first": analysis["time"]["t_ms_first"],
            "t_ms_last": analysis["time"]["t_ms_last"],
            "duration_ms": analysis["time"]["duration_ms"],
            "median_dt_ms": analysis["time"]["median_dt_ms"],
            "gap_threshold_ms": analysis["time"].get("gap_threshold_ms"),
            "gap_count": analysis["time"].get("gap_count"),
            "total_gap_missing_ms": analysis["time"].get("total_gap_missing_ms"),
            "gaps": analysis["time"].get("gaps"),
        },
        "rag_eligible_metric_groups": rag["rag_eligible_metric_groups"],
        "rag_excluded_metric_groups": [item["metric_group"] for item in rag["excluded"]],
        "rag_excluded": rag["excluded"],
        "sides": {
            "left": side_summary(analysis["sides"].get("left") or {}),
            "right": side_summary(analysis["sides"].get("right") or {}),
        },
        "bilateral": analysis["bilateral"],
        "pressure_load": analysis["pressure_load"],
        "sensor_design_validation": analysis.get("sensor_design_validation"),
        "limitations": limitations,
    }

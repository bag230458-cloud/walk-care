from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[4]
MODULE_DIR = ROOT / "ml/experiments/balance_stability"
OUT = MODULE_DIR / "outputs"
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

from balance_features import (  # noqa: E402
    DEFAULT_CONFIG,
    _pair_heel_ball,
    analyze_balance,
    detect_contact_events,
)


def _time(duration_ms: int, dt_ms: int = 20) -> np.ndarray:
    return np.arange(0, duration_ms + 1, dt_ms, dtype=np.float64)


def _pulses(t_ms: np.ndarray, intervals: list[tuple[float, float]], high: float = 4000.0, low: float = 0.0) -> np.ndarray:
    out = np.full(len(t_ms), low, dtype=np.float64)
    for start, end in intervals:
        out[(t_ms >= start) & (t_ms < end)] = high
    return out


def _gyro_constant(t_ms: np.ndarray, x: float = 0.0) -> np.ndarray:
    out = np.zeros((len(t_ms), 3), dtype=np.float64)
    out[:, 0] = x
    return out


def _valid_config(**overrides):
    opts = {
        "pressure_calibration_confirmed": True,
        "pressure_thresholds_validated": True,
        "gyro_calibration_confirmed": True,
        "gyro_axis_calibration_confirmed": True,
        "gyro_rest_threshold_validated": True,
        "gyro_activity_threshold_validated": True,
    }
    opts.update(overrides)
    return replace(DEFAULT_CONFIG, **opts)


def test_contact_hysteresis_min_duration_and_initial_contact_exclusion():
    t = _time(520)
    values = np.zeros(len(t), dtype=np.float64)
    for ms, value in {
        40: 3000, 60: 1500, 80: 1100, 100: 1024,
        200: 3000, 220: 4095, 240: 3000, 260: 0,
        340: 3000, 360: 0,
    }.items():
        values[int(ms // 20)] = value
    result = detect_contact_events(t, values, high=2048, low=1024, min_ms=60)
    assert len(result["events"]) == 2
    assert result["events"][0]["start_ms"] == 40.0
    assert result["events"][0]["end_ms"] == 100.0
    assert result["events"][0]["duration_ms"] == 60.0
    assert result["events"][0]["start_index"] == 2
    assert result["events"][0]["end_index"] == 5
    assert result["events"][0]["started_at_recording_start"] is False
    assert bool(result["state"][4]) is True
    assert bool(result["state"][5]) is False
    assert all(event["start_ms"] != 340.0 for event in result["events"])
    assert bool(result["state"][17]) is True
    assert bool(result["state"][18]) is False

    t_initial = _time(300)
    initial = np.zeros(len(t_initial), dtype=np.float64)
    initial[:3] = 3500
    initial[3:] = 0
    initial_result = detect_contact_events(t_initial, initial, high=2048, low=1024, min_ms=60)
    assert len(initial_result["events"]) == 1
    assert initial_result["events"][0]["started_at_recording_start"] is True
    initial_analysis = analyze_balance(t_initial, right={"heel": initial})
    right_heel = initial_analysis["sides"]["right"]["heel"]
    assert right_heel["contact_count_all"] == 1
    assert right_heel["gait_contact_count"] == 0
    assert right_heel["initial_contact_at_start"] is True
    assert right_heel["quality"] == "unavailable"


def test_valid_synthetic_pressure_gyro_and_heel_ball_pairs_enable_rag():
    t = _time(5200)
    heel_intervals = [(500, 800), (1500, 1800), (2500, 2800), (3500, 3800), (4500, 4800)]
    ball_intervals = [(620, 900), (1620, 1900), (2620, 2900), (3620, 3900), (4620, 4900)]
    right = {
        "heel": _pulses(t, heel_intervals),
        "ball": _pulses(t, ball_intervals),
        "gyro": _gyro_constant(t),
    }
    analysis = analyze_balance(t, right=right, config=_valid_config())
    side = analysis["sides"]["right"]
    assert side["heel"]["quality"] == "valid"
    assert side["heel"]["rag_eligible"] is True
    assert side["heel"]["gait_contact_count"] == 5
    assert side["heel"]["saturation_ratio"] == 0.0
    assert side["heel"]["contact_duration_ms"]["mean"] == pytest.approx(300.0)
    assert side["ball"]["quality"] == "valid"
    assert side["heel_ball_pattern"]["available"] is True
    assert side["heel_ball_pattern"]["pair_count"] == 5
    assert side["heel_ball_pattern"]["delay_ms"]["mean"] == pytest.approx(120.0)
    assert side["heel_ball_pattern"]["quality"] == "valid"
    assert side["heel_ball_pattern"]["rag_eligible"] is True
    comparison = side["heel_ball_pattern"]["legacy_pairing_comparison"]
    assert comparison["legacy_pair_count"] == 5
    assert comparison["legacy_cross_cycle_pair_count"] == 0
    assert comparison["new_valid_pair_count"] == 5
    assert comparison["reassigned_valid_pair_count"] == 0
    assert analysis["sides"]["left"]["available"] is False
    assert analysis["bilateral"]["available"] is False
    assert analysis["pressure_load"]["available"] is False
    assert analysis["rag_evidence"]["rag_eligible_metric_groups"] == [
        "right_heel_contact_timing",
        "right_ball_contact_timing",
        "right_gyro_activity_rest",
        "right_gyro_pressure_alignment",
        "right_heel_ball_onset_timing",
    ]

    default_analysis = analyze_balance(t, right=right)
    default_side = default_analysis["sides"]["right"]
    assert default_side["heel"]["quality"] == "limited"
    assert default_side["heel"]["rag_eligible"] is False
    assert default_side["heel_ball_pattern"]["quality"] == "limited"
    assert default_side["heel_ball_pattern"]["rag_eligible"] is False
    assert "pressure_calibration_unconfirmed" in default_side["heel"]["quality_reasons"]
    assert "pressure_thresholds_unvalidated" in default_side["heel"]["quality_reasons"]
    assert default_analysis["rag_evidence"]["rag_eligible_metric_groups"] == []


def test_heel_ball_pairing_rejects_cross_cycle_legacy_pairs_and_reassigns():
    t = _time(6000)
    heel = _pulses(t, [(500, 700), (900, 1100), (1500, 1700), (2500, 2700)])
    ball = _pulses(t, [(1000, 1200), (1600, 1800), (2000, 2200)])
    analysis = analyze_balance(
        t,
        right={"heel": heel, "ball": ball, "gyro": _gyro_constant(t)},
        config=_valid_config(),
    )
    pair = analysis["sides"]["right"]["heel_ball_pattern"]
    comparison = pair["legacy_pairing_comparison"]
    assert comparison["legacy_pair_count"] == 3
    assert comparison["legacy_cross_cycle_pair_count"] == 2
    assert comparison["legacy_valid_pair_count"] == 1
    assert pair["pair_count"] == 2
    assert comparison["new_valid_pair_count"] == 2
    assert comparison["reassigned_valid_pair_count"] == 2
    assert pair["rejected_pair_count"] == 2
    assert pair["rejected_reason_counts"] == {"ball_onset_not_before_next_heel_onset": 2}
    assert pair["unpaired_heel_count"] == 2
    assert pair["delay_ms"]["count"] == 2
    assert pair["delay_ms"]["mean"] == pytest.approx(100.0)
    assert pair["quality"] == "valid"
    assert pair["rag_eligible"] is True
    for item in pair["pairs"]:
        assert item["next_heel_start_ms"] is None or item["ball_start_ms"] < item["next_heel_start_ms"]
    for item in pair["rejected_pairs"]:
        assert item["candidate_ball_start_ms"] >= item["next_heel_start_ms"]


def test_heel_ball_pair_spanning_gap_is_rejected():
    heels = [
        {"start_ms": 500.0, "end_ms": 600.0},
        {"start_ms": 1500.0, "end_ms": 1600.0},
        {"start_ms": 3000.0, "end_ms": 3100.0},
        {"start_ms": 4500.0, "end_ms": 4600.0},
    ]
    balls = [
        {"start_ms": 1400.0, "end_ms": 1500.0},
        {"start_ms": 1700.0, "end_ms": 1800.0},
        {"start_ms": 3200.0, "end_ms": 3300.0},
        {"start_ms": 4700.0, "end_ms": 4800.0},
    ]
    result = _pair_heel_ball(
        heels, balls, 1000.0, heel_quality="valid", ball_quality="valid",
        gaps=[{"from_ms": 600.0, "to_ms": 1300.0}],
    )
    assert result["pair_count"] == 3
    assert result["rejected_pair_count"] == 1
    assert result["rejected_reason_counts"] == {"pair_interval_contains_time_gap": 1}
    assert result["unpaired_heel_count"] == 1
    assert result["delay_ms"]["mean"] == pytest.approx(200.0)
    assert [p["heel_start_ms"] for p in result["pairs"]] == [1500.0, 3000.0, 4500.0]


def test_saturation_and_too_few_events_are_excluded_from_rag():
    t = _time(5200)
    saturated = _pulses(t, [(300, 800), (1300, 1800), (2300, 2800), (3300, 3800), (4300, 4800)], high=4095.0)
    saturated_analysis = analyze_balance(t, right={"heel": saturated}, config=_valid_config())
    saturated_heel = saturated_analysis["sides"]["right"]["heel"]
    assert saturated_heel["saturation_ratio"] > 0.30
    assert saturated_heel["quality"] == "limited"
    assert saturated_heel["rag_eligible"] is False
    assert any(reason.startswith("pressure_saturation_ratio_") for reason in saturated_heel["quality_reasons"])
    assert saturated_analysis["rag_evidence"]["rag_eligible_metric_groups"] == []

    short_t = _time(2000)
    one_event = _pulses(short_t, [(500, 800)])
    few = analyze_balance(short_t, right={"heel": one_event}, config=_valid_config())
    few_heel = few["sides"]["right"]["heel"]
    assert few_heel["gait_contact_count"] == 1
    assert few_heel["quality"] == "unavailable"
    assert few_heel["rag_eligible"] is False
    assert "too_few_contact_events" in few_heel["quality_reasons"]


def test_half_second_gap_invalidates_contact_instead_of_inflating_to_600ms():
    t = np.concatenate([_time(1000), _time(2000) + 1500.0])
    values = _pulses(t, [(100, 200), (300, 400), (500, 600), (2000, 2100), (3000, 3100)])
    values[(t >= 900) & (t <= 1000)] = 4000
    analysis = analyze_balance(
        t, right={"heel": values, "gyro": _gyro_constant(t)}, config=_valid_config(),
    )
    assert len(analysis["time"]["gaps"]) == 1
    gap = analysis["time"]["gaps"][0]
    assert gap["gap_ms"] == pytest.approx(500.0)
    assert gap["missing_ms"] == pytest.approx(480.0)
    assert analysis["time"]["gap_threshold_ms"] == pytest.approx(30.0)
    side = analysis["sides"]["right"]
    heel = side["heel"]
    assert heel["gap_affected_contact_event_count"] == 1
    assert heel["gait_contact_count"] == 5
    assert heel["contact_duration_ms"]["count"] == 5
    assert heel["contact_duration_ms"]["mean"] == pytest.approx(100.0)
    assert heel["contact_duration_ms"]["max"] == pytest.approx(100.0)
    assert heel["contact_interval_ms"]["count"] == 3
    assert heel["contact_interval_ms"]["max"] == pytest.approx(1000.0)
    assert heel["discontinuity_excluded_interval_count"] == 1
    assert heel["periodicity_autocorr"]["reason"] == "sample_time_gaps_present"
    assert heel["quality"] == "limited"
    assert "sample_time_gaps_1" in heel["quality_reasons"]
    assert heel["rag_eligible"] is False
    assert side["gyro"]["quality"] == "limited"
    assert "sample_time_gaps_1" in side["gyro"]["quality_reasons"]
    assert analysis["rag_evidence"]["rag_eligible_metric_groups"] == []


def test_nonfinite_missing_samples_invalidate_contact_and_regularity_intervals():
    t = _time(4200)
    values = _pulses(t, [(100, 200), (300, 400), (500, 600), (2000, 2100), (3000, 3100)])
    values[(t >= 800) & (t <= 1000)] = 4000
    values[(t >= 900) & (t <= 1200)] = np.nan
    values[(t >= 1220) & (t <= 1400)] = 4000
    analysis = analyze_balance(t, right={"heel": values}, config=_valid_config())
    heel = analysis["sides"]["right"]["heel"]
    assert heel["nonfinite_sample_count"] == 16
    assert heel["nonfinite_affected_contact_event_count"] == 1
    assert heel["gait_contact_count"] == 5
    assert heel["contact_duration_ms"]["count"] == 5
    assert heel["contact_duration_ms"]["max"] == pytest.approx(100.0)
    assert heel["contact_interval_ms"]["count"] == 3
    assert heel["contact_interval_ms"]["max"] == pytest.approx(1000.0)
    assert heel["discontinuity_excluded_interval_count"] == 1
    assert heel["periodicity_autocorr"]["reason"] == "missing_values_present"
    assert heel["quality"] == "limited"
    assert "nonfinite_values_16" in heel["quality_reasons"]
    assert heel["rag_eligible"] is False
    assert analysis["rag_evidence"]["rag_eligible_metric_groups"] == []


def test_time_gaps_downgrade_quality_and_remove_rag_eligibility():
    t = np.concatenate([_time(2400), _time(1600) + 4500.0])
    heel = _pulses(t, [(300, 600), (1200, 1500), (5000, 5300)])
    analysis = analyze_balance(t, right={"heel": heel, "gyro": _gyro_constant(t)}, config=_valid_config())
    assert len(analysis["time"]["gaps"]) == 1
    assert len(analysis["time"]["gaps_over_max_ms"]) == 1
    side = analysis["sides"]["right"]
    assert side["heel"]["quality"] == "limited"
    assert any(reason == "sample_time_gaps_1" for reason in side["heel"]["quality_reasons"])
    assert side["gyro"]["quality"] == "limited"
    assert any(reason == "sample_time_gaps_1" for reason in side["gyro"]["quality_reasons"])
    assert analysis["rag_evidence"]["rag_eligible_metric_groups"] == []


def test_gyro_low_rotation_periods_alignment_and_nonfinite_gate():
    t = _time(6000)
    gyro = np.zeros((len(t), 3), dtype=np.float64)
    active = (t >= 2000) & (t < 4000)
    gyro[active, 0] = 1.0
    gyro[~active, 0] = 0.05
    heel = _pulses(t, [(2000, 2300), (3000, 3300), (3400, 3700)])
    analysis = analyze_balance(t, right={"heel": heel, "gyro": gyro}, config=_valid_config())
    side = analysis["sides"]["right"]
    gyro_out = side["gyro"]
    assert gyro_out["quality"] == "valid"
    assert gyro_out["rag_eligible"] is True
    assert gyro_out["input_source"] == "gyro_raw"
    assert gyro_out["stop_period_count"] == 2
    assert [p["duration_ms"] for p in gyro_out["stop_periods"]] == pytest.approx([1980.0, 2000.0])
    assert gyro_out["rest_ratio"] == pytest.approx((100 + 101) / len(t))
    alignment = gyro_out["gyro_contact_alignment"]
    assert alignment["available"] is True
    assert alignment["quality"] == "valid"
    assert alignment["rag_eligible"] is True
    assert alignment["contact_events_checked"] == 3
    assert alignment["aligned_event_count"] == 3
    assert alignment["aligned_event_rate"] == pytest.approx(1.0)
    assert "right_gyro_pressure_alignment" in analysis["rag_evidence"]["rag_eligible_metric_groups"]

    bad_gyro = gyro.copy()
    bad_gyro[0, 0] = np.nan
    bad_analysis = analyze_balance(t, right={"heel": heel, "gyro": bad_gyro}, config=_valid_config())
    bad_out = bad_analysis["sides"]["right"]["gyro"]
    assert bad_out["available"] is False
    assert bad_out["quality"] == "unavailable"
    assert bad_out["rag_eligible"] is False
    assert "nonfinite_gyro_values" in bad_out["quality_reasons"]
    assert "right_gyro_activity_rest" not in bad_analysis["rag_evidence"]["rag_eligible_metric_groups"]


def test_bilateral_support_basis_and_gait_metrics_are_distinct():
    t = _time(6000)
    left_heel = _pulses(t, [(400, 700), (1600, 1900), (2800, 3100), (4000, 4300)])
    right_heel = _pulses(t, [(1000, 1200), (2200, 2400), (3400, 3600), (4600, 4800)])
    left_ball = _pulses(t, [(600, 1300), (1800, 2500), (3000, 3700), (4200, 4900)])
    right_ball = _pulses(t, [(1100, 1300), (2300, 2500), (3500, 3700), (4700, 4900)])
    gyro = _gyro_constant(t, x=0.3)
    left = {"heel": left_heel, "ball": left_ball, "gyro": gyro}
    right = {"heel": right_heel, "ball": right_ball, "gyro": gyro}
    analysis = analyze_balance(t, right=right, left=left, config=_valid_config())
    bilateral = analysis["bilateral"]
    assert bilateral["available"] is True
    assert bilateral["quality"] == "valid"
    assert bilateral["rag_eligible"] is True
    assert set(bilateral["rag_eligible_groups"]) == {
        "bilateral_heel_gait_timing", "bilateral_heel_only_support",
        "bilateral_observed_sites_support", "bilateral_gyro_activity_ratio",
    }
    gait = bilateral["gait_timing"]
    assert gait["quality"] == "valid"
    assert gait["left_right_heel_contact_duration_asymmetry_ms"] == pytest.approx(100.0)
    assert gait["left_right_heel_contact_duration_asymmetry_pct"] == pytest.approx(100.0 / 300.0 * 100.0)
    assert gait["left_right_alternating_step_interval_ms"]["count"] == 7
    assert gait["left_step_interval_ms"]["count"] == 3
    assert gait["right_step_interval_ms"]["count"] == 3
    assert gait["left_step_interval_ms"]["mean"] == pytest.approx(1200.0)
    assert gait["right_step_interval_ms"]["mean"] == pytest.approx(1200.0)

    heel_support = bilateral["heel_only_support"]
    observed_support = bilateral["observed_sites_support"]
    assert heel_support["quality"] == "valid"
    assert observed_support["quality"] == "valid"
    assert heel_support["basis"] == "heel_contact_only_not_whole_foot"
    assert observed_support["basis"] == "heel_or_ball_contact_at_two_measured_sites_not_whole_plantar_foot"
    assert heel_support["heel_double_support_ratio"] == pytest.approx(0.0)
    assert observed_support["observed_sites_double_support_ratio"] > 0.0
    assert observed_support["left_observed_site_contact_ratio"] > heel_support["left_heel_contact_ratio"]
    assert observed_support["right_observed_site_contact_ratio"] > heel_support["right_heel_contact_ratio"]
    assert bilateral["gyro_activity_ratio"]["left_right_gyro_activity_ratio"] == pytest.approx(1.0)
    assert "bilateral_heel_gait_timing" in analysis["rag_evidence"]["rag_eligible_metric_groups"]
    assert "bilateral_heel_only_support" in analysis["rag_evidence"]["rag_eligible_metric_groups"]
    assert "bilateral_observed_sites_support" in analysis["rag_evidence"]["rag_eligible_metric_groups"]
    assert "bilateral_gyro_activity_ratio" in analysis["rag_evidence"]["rag_eligible_metric_groups"]

    default_analysis = analyze_balance(t, right=right, left=left)
    default_bilateral = default_analysis["bilateral"]
    assert default_bilateral["available"] is True
    assert default_bilateral["quality"] == "limited"
    assert default_bilateral["rag_eligible"] is False
    assert all(default_bilateral[group]["rag_eligible"] is False for group in ("gait_timing", "heel_only_support", "observed_sites_support", "gyro_activity_ratio"))
    assert "bilateral_heel_gait_timing" not in default_analysis["rag_evidence"]["rag_eligible_metric_groups"]

    right_only = analyze_balance(t, right=right, config=_valid_config())
    missing = right_only["bilateral"]
    assert missing["available"] is False
    assert missing["reason"] == "left_foot_data_missing"
    assert missing["gait_timing"]["left_right_heel_contact_duration_asymmetry_ms"] is None
    assert missing["heel_only_support"]["heel_double_support_ratio"] is None
    assert missing["observed_sites_support"]["observed_sites_double_support_ratio"] is None
    assert missing["gyro_activity_ratio"]["left_right_gyro_activity_ratio"] is None
    excluded = {item["metric_group"]: item for item in right_only["rag_evidence"]["excluded"]}
    for group in ("bilateral_heel_gait_timing", "bilateral_heel_only_support", "bilateral_observed_sites_support", "bilateral_gyro_activity_ratio"):
        assert excluded[group]["reasons"] == ["left_foot_data_missing"]
        assert excluded[group]["rag_eligible"] is False


def test_gap_withholds_bilateral_support_ratios_and_excludes_intervals():
    t = np.concatenate([_time(1800), _time(1600) + 2300.0])
    left_heel = _pulses(t, [(300, 600), (3800, 4100)])
    right_heel = _pulses(t, [(1200, 1500), (4700, 5000)])
    left = {"heel": left_heel, "gyro": _gyro_constant(t, x=0.3)}
    right = {"heel": right_heel, "gyro": _gyro_constant(t, x=0.3)}
    analysis = analyze_balance(t, right=right, left=left, config=_valid_config())
    bilateral = analysis["bilateral"]
    assert bilateral["available"] is True
    assert bilateral["heel_only_support"]["available"] is False
    assert bilateral["heel_only_support"]["reason"] == "sample_time_gaps_present_support_ratio_withheld"
    assert bilateral["heel_only_support"]["heel_double_support_ratio"] is None
    assert bilateral["observed_sites_support"]["available"] is False
    assert bilateral["gait_timing"]["available"] is False or bilateral["gait_timing"]["quality"] == "limited"
    assert bilateral["rag_eligible"] is False
    assert analysis["rag_evidence"]["rag_eligible_metric_groups"] == []


def test_sensor_site_and_saturation_ablation_are_diagnostic_only():
    t = _time(4000)
    heel = _pulses(t, [(300, 600), (1100, 1400), (1900, 2200), (2700, 3000)], high=4095.0)
    ball = _pulses(t, [(300, 600), (1100, 1400), (1900, 2200), (2700, 3000)], high=4095.0)
    analysis = analyze_balance(
        t, right={"heel": heel, "ball": ball, "gyro": _gyro_constant(t)}, config=_valid_config(),
    )
    design = analysis["sensor_design_validation"]
    assert design["not_for_rag_evidence"] is True
    side = design["sides"]["right"]
    site = side["site_effect"]
    assert site["available"] is True
    assert site["full_plantar_contact_available"] is False
    assert site["heel_contact_ratio"] == pytest.approx(site["ball_contact_ratio"])
    assert site["both_heel_and_ball_contact_ratio"] == pytest.approx(site["heel_contact_ratio"])
    assert site["either_heel_or_ball_contact_ratio"] == pytest.approx(site["heel_contact_ratio"])
    for part in ("heel", "ball"):
        ablation = side["saturation_ablation"][part]
        assert ablation["raw_gait_contact_count"] == 4
        assert ablation["masked_gait_contact_count"] == 0
        assert ablation["masked_quality"] == "unavailable"
        assert ablation["masked_missing_ratio"] == pytest.approx(site["heel_contact_ratio"])
    excluded = {item["metric_group"]: item for item in analysis["rag_evidence"]["excluded"]}
    assert excluded["sensor_site_saturation_diagnostics"]["quality"] == "diagnostic_only"
    assert excluded["sensor_site_saturation_diagnostics"]["rag_eligible"] is False
    eligible = analysis["rag_evidence"]["rag_eligible_metric_groups"]
    assert eligible == ["right_gyro_activity_rest"]
    for group in ("right_heel_contact_timing", "right_ball_contact_timing", "right_heel_ball_onset_timing", "right_gyro_pressure_alignment"):
        assert group not in eligible


def test_actual_right_foot_summary_keeps_unvalidated_metrics_out_of_rag():
    path = OUT / "right_foot_balance_summary.json"
    assert path.exists(), "run run_balance_analysis.py first"
    summary = json.loads(path.read_text(encoding="utf-8"))
    assert summary["scope"] == "actual_right_foot_single_session_exploratory_balance_features"
    assert summary["input"]["left_present"] is False
    assert summary["input"]["right_gyro_input"] == "gyro_bias_corrected"
    assert summary["input"]["independent_ground_truth"] is False
    assert summary["input"]["pressure_calibration_confirmed"] is False
    assert summary["time"]["gap_count"] == 0
    assert summary["time"]["gap_threshold_ms"] == pytest.approx(30.0)
    assert summary["rag_eligible_metric_groups"] == []
    assert summary["rag_excluded"]
    assert all(item["rag_eligible"] is False for item in summary["rag_excluded"])
    right = summary["sides"]["right"]
    assert right["heel"]["quality"] == "limited"
    assert right["heel"]["rag_eligible"] is False
    assert right["heel"]["saturation_ratio"] == pytest.approx(0.4663768, abs=1e-6)
    assert right["heel"]["gait_contact_count"] == 58
    assert right["ball"]["quality"] == "limited"
    assert right["ball"]["rag_eligible"] is False
    assert right["ball"]["saturation_ratio"] == pytest.approx(0.7455072, abs=1e-6)
    assert right["ball"]["gait_contact_count"] == 22
    pair = right["heel_ball_pattern"]
    assert pair["available"] is True
    assert pair["pair_count"] == 18
    assert pair["candidate_pair_count_before_cycle_gate"] == 18
    assert pair["rejected_pair_count"] == 4
    assert pair["rejected_reason_counts"] == {"ball_onset_not_before_next_heel_onset": 4}
    assert pair["legacy_pairing_comparison"]["legacy_pair_count"] == 18
    assert pair["legacy_pairing_comparison"]["legacy_cross_cycle_pair_count"] == 4
    assert pair["legacy_pairing_comparison"]["legacy_valid_pair_count"] == 14
    assert pair["legacy_pairing_comparison"]["new_valid_pair_count"] == 18
    assert pair["legacy_pairing_comparison"]["reassigned_valid_pair_count"] == 4
    assert pair["delay_ms"]["count"] == 18
    assert pair["delay_ms"]["mean"] == pytest.approx(226.6666667, abs=1e-5)
    assert pair["delay_ms"]["median"] == pytest.approx(120.0)
    assert pair["quality"] == "limited"
    assert pair["rag_eligible"] is False
    assert right["gyro"]["quality"] == "limited"
    assert right["gyro"]["rag_eligible"] is False
    assert right["gyro"]["gyro_contact_alignment"]["rag_eligible"] is False
    bilateral = summary["bilateral"]
    assert bilateral["available"] is False
    assert bilateral["reason"] == "left_foot_data_missing"
    assert bilateral["gait_timing"]["left_right_heel_contact_duration_asymmetry_ms"] is None
    assert bilateral["heel_only_support"]["heel_double_support_ratio"] is None
    assert bilateral["observed_sites_support"]["observed_sites_double_support_ratio"] is None
    assert bilateral["rag_eligible"] is False
    assert summary["pressure_load"]["available"] is False
    assert summary["pressure_load"]["rag_eligible"] is False
    assert summary["pressure_load"]["quality"] == "blocked"
    design = summary["sensor_design_validation"]["sides"]["right"]
    assert design["site_effect"]["full_plantar_contact_available"] is False
    assert design["site_effect"]["heel_contact_ratio"] == pytest.approx(0.4869565, abs=1e-6)
    assert design["site_effect"]["ball_contact_ratio"] == pytest.approx(0.9698551, abs=1e-6)
    assert design["site_effect"]["heel_vs_ball_contact_ratio_delta_pp"] == pytest.approx(-48.289855, abs=1e-5)
    assert design["saturation_ablation"]["heel"]["raw_gait_contact_count"] == 58
    assert design["saturation_ablation"]["heel"]["masked_gait_contact_count"] == 0
    assert design["saturation_ablation"]["ball"]["raw_gait_contact_count"] == 22
    assert design["saturation_ablation"]["ball"]["masked_gait_contact_count"] == 7
    assert summary["not_for_diagnosis"] is True
    excluded_groups = set(summary["rag_excluded_metric_groups"])
    assert {
        "left_foot", "right_heel_contact_timing", "right_ball_contact_timing",
        "right_gyro_activity_rest", "right_gyro_pressure_alignment",
        "right_heel_ball_onset_timing", "bilateral_heel_gait_timing",
        "bilateral_heel_only_support", "bilateral_observed_sites_support",
        "bilateral_gyro_activity_ratio", "pressure_load_distribution",
        "sensor_site_saturation_diagnostics",
    } <= excluded_groups

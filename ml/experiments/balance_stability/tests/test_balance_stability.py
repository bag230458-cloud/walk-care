from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
OUT = ROOT / "ml/experiments/balance_stability/outputs"


def load_summary():
    return json.loads((OUT / "right_foot_feasibility_summary.json").read_text(encoding="utf-8"))


def test_summary_marks_only_quality_and_exploratory_rotation_available():
    s = load_summary()
    assert s["scope"] == "right_foot_actual_single_session_feasibility_review"
    assert s["pressure_quality"]["status"] == "verified_data_quality_only"
    assert abs(s["pressure_quality"]["sensors"]["right_heel"]["saturation_4095_ratio"] - 0.4663768) < 1e-5
    assert abs(s["pressure_quality"]["sensors"]["right_ball"]["saturation_4095_ratio"] - 0.7455072) < 1e-5
    assert s["pressure_quality"]["window_saturation"]["windows_with_both_saturation_below_0_10"] == 0
    assert s["rotation_exploratory"]["status"] == "exploratory_right_foot_only"
    assert s["rotation_exploratory"]["mount_axis_verified"] is False


def test_bilateral_and_clinical_fields_are_null_with_reasons_not_fabricated():
    s = load_summary()
    for key in ("bilateral_pressure_distribution", "left_right_contact_time_difference", "left_right_contact_time_asymmetry_pct", "bilateral_pressure_asymmetry_index", "heel_to_ball_pressure_transition_time", "step_interval_and_regularity", "cadence_and_gait_speed", "foot_rotation_yaw_or_turning_angle", "balance_instability_indicators", "gps_speed_or_location"):
        assert key in s["not_available"]
        assert s["not_available"][key]["available"] is False
        assert s["not_available"][key]["reason"]
    rag = s["rag_evidence_contract"]
    assert rag["current_status"] == "feasibility_only_not_validated"
    pb = rag["pressure_balance"]
    assert pb["available_for_clinical_use"] is False
    for k in ("left_load_ratio", "right_load_ratio", "heel_ball_ratio_right", "left_right_asymmetry_index", "heel_to_ball_transition_ms_right"):
        assert pb[k] is None
    assert rag["instability"]["validated_flag"] is None
    assert rag["rotation"]["available_for_exploratory_use"] is True
    assert rag["rotation"]["yaw_or_turning_available"] is False
    assert any("문장으로 채우지" in x for x in rag["rag_use_rules"])


def test_schema_declares_no_diagnosis_and_requires_quality():
    schema = json.loads((OUT / "rag_evidence_schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["not_for_diagnosis"]["const"] is True
    assert "quality" in schema["required"] and "review_flags" in schema["required"]
    assert schema["properties"]["crisis_review"]["properties"]["requires_human_review"]["type"] == "boolean"
    assert schema["properties"]["welfare_recommendation_context"]["properties"]["eligibility_confirmed"]["const"] is False

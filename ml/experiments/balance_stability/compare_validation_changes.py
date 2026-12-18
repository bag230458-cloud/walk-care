#!/usr/bin/env python3
"""수정 전(v2 스냅샷)과 수정 후(v3) 실제 오른발 분석 결과를 비교해 JSON으로 저장한다."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

MODULE_DIR = Path(__file__).resolve().parent
OUT_DIR = MODULE_DIR / "outputs"
BEFORE_SUMMARY = OUT_DIR / "before_validation" / "right_foot_balance_summary_v2.json"
BEFORE_FULL = OUT_DIR / "before_validation" / "right_foot_balance_analysis_v2.json"
AFTER_SUMMARY = OUT_DIR / "right_foot_balance_summary.json"
AFTER_FULL = OUT_DIR / "right_foot_balance_analysis.json"
OUT = OUT_DIR / "validation_change_comparison.json"


def _delta(after: float | None, before: float | None) -> float | None:
    if after is None or before is None:
        return None
    return float(after - before)


def main() -> int:
    before_summary = json.loads(BEFORE_SUMMARY.read_text(encoding="utf-8"))
    before_full = json.loads(BEFORE_FULL.read_text(encoding="utf-8"))
    after_summary = json.loads(AFTER_SUMMARY.read_text(encoding="utf-8"))
    after_full = json.loads(AFTER_FULL.read_text(encoding="utf-8"))

    before_pair = before_summary["right_heel_ball_pattern"]
    after_right = after_summary["sides"]["right"]
    after_pair = after_right["heel_ball_pattern"]
    before_delay = before_pair["delay_ms"]
    after_delay = after_pair["delay_ms"]
    comparison = after_pair["legacy_pairing_comparison"]
    before_bilateral = before_summary["bilateral"]
    after_bilateral = after_summary["bilateral"]
    before_design = before_summary.get("sensor_design_validation")
    after_design = after_summary["sensor_design_validation"]["sides"]["right"]

    result: dict[str, Any] = {
        "schema_version": "balance_validation_change_comparison_v1",
        "before_snapshot": str(BEFORE_SUMMARY.relative_to(MODULE_DIR)),
        "after_summary": str(AFTER_SUMMARY.relative_to(MODULE_DIR)),
        "actual_data_invariants": {
            "heel_gait_contact_count": {
                "before": before_summary["right_heel"]["gait_contact_count"],
                "after": after_right["heel"]["gait_contact_count"],
                "delta": _delta(after_right["heel"]["gait_contact_count"], before_summary["right_heel"]["gait_contact_count"]),
            },
            "ball_gait_contact_count": {
                "before": before_summary["right_ball"]["gait_contact_count"],
                "after": after_right["ball"]["gait_contact_count"],
                "delta": _delta(after_right["ball"]["gait_contact_count"], before_summary["right_ball"]["gait_contact_count"]),
            },
            "heel_saturation_ratio": {
                "before": before_summary["right_heel"]["saturation_ratio"],
                "after": after_right["heel"]["saturation_ratio"],
                "delta": _delta(after_right["heel"]["saturation_ratio"], before_summary["right_heel"]["saturation_ratio"]),
            },
            "ball_saturation_ratio": {
                "before": before_summary["right_ball"]["saturation_ratio"],
                "after": after_right["ball"]["saturation_ratio"],
                "delta": _delta(after_right["ball"]["saturation_ratio"], before_summary["right_ball"]["saturation_ratio"]),
            },
            "note": "실제 데이터의 원시 접촉 이벤트 수와 포화율은 동일하며, 아래 변경은 페어링·게이트·추가 진단 해석의 변화다.",
        },
        "heel_ball_pairing": {
            "before": {
                "pair_count": before_pair["pair_count"],
                "delay_mean_ms": before_delay["mean"],
                "delay_median_ms": before_delay["median"],
                "delay_min_ms": before_delay["min"],
                "delay_max_ms": before_delay["max"],
                "delay_cv": before_delay["cv"],
                "quality": before_pair["quality"],
            },
            "after": {
                "pair_count": after_pair["pair_count"],
                "delay_mean_ms": after_delay["mean"],
                "delay_median_ms": after_delay["median"],
                "delay_min_ms": after_delay["min"],
                "delay_max_ms": after_delay["max"],
                "delay_cv": after_delay["cv"],
                "quality": after_pair["quality"],
            },
            "delta": {
                "pair_count": _delta(after_pair["pair_count"], before_pair["pair_count"]),
                "delay_mean_ms": _delta(after_delay["mean"], before_delay["mean"]),
                "delay_median_ms": _delta(after_delay["median"], before_delay["median"]),
                "delay_min_ms": _delta(after_delay["min"], before_delay["min"]),
                "delay_max_ms": _delta(after_delay["max"], before_delay["max"]),
                "delay_cv": _delta(after_delay["cv"], before_delay["cv"]),
            },
            "legacy_pair_count": comparison["legacy_pair_count"],
            "legacy_cross_cycle_pair_count": comparison["legacy_cross_cycle_pair_count"],
            "legacy_valid_pair_count": comparison["legacy_valid_pair_count"],
            "new_valid_pair_count": comparison["new_valid_pair_count"],
            "reassigned_valid_pair_count": comparison["reassigned_valid_pair_count"],
            "rejected_pair_count": after_pair["rejected_pair_count"],
            "rejected_reason_counts": after_pair["rejected_reason_counts"],
            "interpretation": "기존 18쌍 중 4쌍은 다음 heel 접촉이 먼저 시작해 교차주기로 제외했다. 같은 주기의 올바른 heel에 다시 연결된 4쌍이 있어 유효 쌍 수는 18로 유지되지만 구성과 지연 통계는 달라졌다.",
        },
        "time_gap_and_missing_gates": {
            "before_gap_rule": {
                "max_time_gap_ms": before_full["config"].get("max_time_gap_ms"),
                "actual_gap_count_in_summary": before_summary["input"].get("time_gaps_over_max_ms"),
            },
            "after_gap_rule": {
                "gap_threshold_ms": after_full["time"]["gap_threshold_ms"],
                "actual_gap_count": after_full["time"]["gap_count"],
                "total_gap_missing_ms": after_full["time"].get("total_gap_missing_ms"),
                "gap_affected_contact_event_count_right_heel": after_right["heel"]["gap_affected_contact_event_count"],
                "nonfinite_affected_contact_event_count_right_heel": after_right["heel"]["nonfinite_affected_contact_event_count"],
            },
            "synthetic_half_second_gap_regression": {
                "test": "ml/experiments/balance_stability/tests/test_balance_features.py::test_half_second_gap_invalidates_contact_instead_of_inflating_to_600ms",
                "before_behavior_removed": "500ms gap inside contact was counted as 600ms event and did not block valid/RAG",
                "after_behavior": "gap event invalidated (gap_affected_contact_event_count=1), duration stats max=100ms, interval spanning gap excluded, quality limited, RAG excluded",
            },
            "synthetic_nonfinite_missing_regression": {
                "test": "ml/experiments/balance_stability/tests/test_balance_features.py::test_nonfinite_missing_samples_invalidate_contact_and_regularity_intervals",
                "after_behavior": "nonfinite-spanning contact invalidated, intervals spanning missing block excluded, autocorrelation withheld, quality limited, RAG excluded",
            },
        },
        "support_basis_separation": {
            "before_bilateral_fields": [key for key in before_bilateral.keys() if "support" in key or "single" in key],
            "after_bilateral_blocks": ["gait_timing", "heel_only_support", "observed_sites_support", "gyro_activity_ratio"],
            "after_heel_only_basis": after_bilateral["heel_only_support"].get("basis"),
            "after_observed_sites_basis": after_bilateral["observed_sites_support"].get("basis"),
            "actual_bilateral_available_before": before_bilateral.get("available"),
            "actual_bilateral_available_after": after_bilateral.get("available"),
            "actual_reason": after_bilateral.get("reason"),
            "full_plantar_contact_available": False,
            "synthetic_difference": {
                "test": "ml/experiments/balance_stability/tests/test_balance_features.py::test_bilateral_support_basis_and_gait_metrics_are_distinct",
                "heel_only_double_support_ratio": 0.0,
                "observed_sites_double_support_ratio_gt_zero": True,
            },
        },
        "sensor_site_and_saturation_diagnostics": {
            "present_before": before_design is not None,
            "after_right_site_effect": after_design["site_effect"],
            "after_right_saturation_ablation": {
                part: {
                    "raw_gait_contact_count": after_design["saturation_ablation"][part]["raw_gait_contact_count"],
                    "masked_gait_contact_count": after_design["saturation_ablation"][part]["masked_gait_contact_count"],
                    "raw_contact_duration_ms": after_design["saturation_ablation"][part]["raw_contact_duration_ms"],
                    "masked_contact_duration_ms": after_design["saturation_ablation"][part]["masked_contact_duration_ms"],
                    "masked_quality": after_design["saturation_ablation"][part]["masked_quality"],
                }
                for part in ("heel", "ball")
            },
        },
        "rag_gate": {
            "before_eligible_groups": before_summary["rag_eligible_metric_groups"],
            "after_eligible_groups": after_summary["rag_eligible_metric_groups"],
            "before_excluded_groups": before_summary["rag_excluded_metric_groups"],
            "after_excluded_groups": after_summary["rag_excluded_metric_groups"],
            "before_excluded_count": len(before_summary["rag_excluded_metric_groups"]),
            "after_excluded_count": len(after_summary["rag_excluded_metric_groups"]),
            "regression_test": "ml/experiments/balance_stability/tests/test_csv_analysis.py::test_ingest_side_quality_issues_block_rag_even_with_nominally_valid_config",
        },
        "conclusion": "실제 데이터에서 RAG 허용 지표는 수정 전후 모두 0개다. 페어링은 교차주기 4쌍을 제거·재연결했고, 0.5초 결측은 접촉/간격/규칙성에서 제외되며, 지지 비율은 heel-only와 두 관측 지점 기준으로 분리했고, 포화·측정 위치 영향 진단을 추가했다.",
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(OUT.relative_to(MODULE_DIR)), "pairing_delta": result["heel_ball_pairing"]["delta"], "rag_after": result["rag_gate"]["after_eligible_groups"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

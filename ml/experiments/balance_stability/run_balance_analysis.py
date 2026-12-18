#!/usr/bin/env python3
"""현재 오른발 실측 처리 데이터에 독립 균형·안정성 특징 분석을 실행한다.

- 입력: ml/experiments/right_foot/outputs/actual_processed.npz (읽기 전용)
- 출력: outputs/right_foot_balance_analysis.json, outputs/right_foot_balance_summary.json,
        outputs/figures_balance/*.png
- 기존 모델·백엔드·프론트엔드·기존 산출물은 수정하지 않는다.
- 실측 정답이 없으므로 성능 수치를 만들지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from balance_features import analyze_balance
from summary_utils import build_summary
from visualize_balance import generate_all_figures

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "ml/experiments/right_foot/outputs/actual_processed.npz"
OUT_DIR = Path(__file__).resolve().parent / "outputs"
OUT_FULL = OUT_DIR / "right_foot_balance_analysis.json"
OUT_SUMMARY = OUT_DIR / "right_foot_balance_summary.json"
FIG_DIR = OUT_DIR / "figures_balance"


def main() -> int:
    data = np.load(SRC, allow_pickle=False)
    t_ms = data["t_ms"].astype(np.float64)
    fsr = data["fsr_adc"].astype(np.float64)
    gyro_raw = data["gyro_rad_s"].astype(np.float64)
    gyro_bc = data["gyro_bias_corrected_rad_s"].astype(np.float64)
    if fsr.shape != (len(t_ms), 2):
        raise ValueError(f"fsr_adc shape mismatch: {fsr.shape}")
    if gyro_bc.shape != (len(t_ms), 3) or gyro_raw.shape != (len(t_ms), 3):
        raise ValueError("gyro shape mismatch")
    right: dict[str, Any] = {
        "heel": fsr[:, 0],
        "ball": fsr[:, 1],
        "gyro": gyro_raw,
        "gyro_bias_corrected": gyro_bc,
    }
    analysis = analyze_balance(
        t_ms,
        right=right,
        left=None,
        source=str(SRC.relative_to(ROOT)),
        participant_id="anonymous_single_session",
    )
    input_meta = {
        "input_type": "processed_npz",
        "n_samples": analysis["time"]["n_samples"],
        "duration_ms": analysis["time"]["duration_ms"],
        "time_gap_count": analysis["time"].get("gap_count"),
        "gap_threshold_ms": analysis["time"].get("gap_threshold_ms"),
        "left_present": bool((analysis["sides"].get("left") or {}).get("available")),
        "right_gyro_input": ((analysis["sides"].get("right") or {}).get("gyro") or {}).get("input_source"),
        "independent_ground_truth": False,
        "pressure_calibration_confirmed": bool(analysis["config"]["pressure_calibration_confirmed"]),
        "pressure_thresholds_validated": bool(analysis["config"]["pressure_thresholds_validated"]),
    }
    summary = build_summary(
        analysis,
        generated_from=str(SRC.relative_to(ROOT)),
        scope="actual_right_foot_single_session_exploratory_balance_features",
        input_meta=input_meta,
        limitations=[
            "single_person_single_session_right_foot_only",
            "no_left_foot_no_bilateral_balance",
            "severe_fsr_saturation_no_validated_load_distribution",
            "no_independent_contact_gait_or_balance_labels",
            "fsr_thresholds_gyro_axes_and_thresholds_unvalidated",
            "exploratory_contact_events_and_rest_periods_are_not_clinical_or_crisis_evidence",
        ],
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_FULL.write_text(json.dumps(analysis, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    OUT_SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    figure_paths = generate_all_figures(t_ms, {"right": right}, analysis, FIG_DIR)
    right_side = summary["sides"]["right"]
    print(json.dumps({
        "outputs": [str(OUT_FULL.relative_to(ROOT)), str(OUT_SUMMARY.relative_to(ROOT))],
        "figures": [str(p.relative_to(ROOT)) for p in figure_paths],
        "rag_eligible_metric_groups": summary["rag_eligible_metric_groups"],
        "right_heel": {"quality": right_side["heel"]["quality"], "gait_contact_count": right_side["heel"]["gait_contact_count"], "saturation_ratio": right_side["heel"]["saturation_ratio"]},
        "right_ball": {"quality": right_side["ball"]["quality"], "gait_contact_count": right_side["ball"]["gait_contact_count"], "saturation_ratio": right_side["ball"]["saturation_ratio"]},
        "heel_ball_pairing": {
            "legacy_pair_count": right_side["heel_ball_pattern"]["legacy_pairing_comparison"]["legacy_pair_count"],
            "legacy_cross_cycle_pair_count": right_side["heel_ball_pattern"]["legacy_pairing_comparison"]["legacy_cross_cycle_pair_count"],
            "valid_pair_count": right_side["heel_ball_pattern"]["pair_count"],
            "reassigned_valid_pair_count": right_side["heel_ball_pattern"]["legacy_pairing_comparison"]["reassigned_valid_pair_count"],
        },
        "bilateral_available": summary["bilateral"]["available"],
        "pressure_load_available": summary["pressure_load"]["available"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

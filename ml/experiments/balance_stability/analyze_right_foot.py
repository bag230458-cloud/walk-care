#!/usr/bin/env python3
"""기존 오른발 실측 처리 데이터로 보행 균형·안정성 분석 가능성만 점검한다.

- 읽기 전용: ml/experiments/right_foot/outputs/actual_processed.npz
- 모델 재학습·수정·백엔드/프론트엔드 변경 없음
- 양발이 필요한 지표는 왼발 데이터가 없으므로 null과 사유를 남긴다.
- 임상적 균형/낙상 위험 점수를 만들지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "ml/experiments/right_foot/outputs/actual_processed.npz"
OUT_DIR = Path(__file__).resolve().parent / "outputs"
OUT_JSON = OUT_DIR / "right_foot_feasibility_summary.json"
OUT_CSV = OUT_DIR / "right_foot_window_quality.csv"
FSR_MAX = 4095.0
SAT_THRESHOLD = FSR_MAX


def mean_std(v: np.ndarray) -> dict:
    v = np.asarray(v, dtype=np.float64)
    return {"mean": float(np.mean(v)), "std": float(np.std(v)), "median": float(np.median(v)), "p05": float(np.percentile(v, 5)), "p95": float(np.percentile(v, 95)), "min": float(np.min(v)), "max": float(np.max(v))}


def main() -> int:
    data = np.load(SRC)
    t_ms = data["t_ms"].astype(np.float64)
    fsr = data["fsr_adc"].astype(np.float64)
    fsr_windows = data["fsr_windows"].astype(np.float64)
    gyro = data["gyro_rad_s"].astype(np.float64)
    gyro_bc = data["gyro_bias_corrected_rad_s"].astype(np.float64)
    rel_sec = data["rel_sec"].astype(np.float64)
    n_samples = int(len(t_ms))
    n_windows = int(fsr_windows.shape[0])
    dt = float(np.median(np.diff(t_ms)) / 1000.0)
    heel = fsr[:, 0]; ball = fsr[:, 1]
    heel_sat = heel >= SAT_THRESHOLD
    ball_sat = ball >= SAT_THRESHOLD
    heel_win_sat = (fsr_windows[:, 0, :] >= SAT_THRESHOLD).mean(axis=1)
    ball_win_sat = (fsr_windows[:, 1, :] >= SAT_THRESHOLD).mean(axis=1)
    both_unsat = (~heel_sat) & (~ball_sat)
    both_pos = both_unsat & ((heel + ball) > 0)
    ball_share = ball[both_pos] / (heel[both_pos] + ball[both_pos]) if both_pos.any() else np.array([])
    gyro_mag = np.linalg.norm(gyro, axis=1)
    gyro_bc_mag = np.linalg.norm(gyro_bc, axis=1)
    ang_acc = np.linalg.norm(np.diff(gyro, axis=0), axis=1) / dt
    # 창별 지표(기존 68창: 샘플 0..99, 50..149, ... 시작 인덱스 k*50)
    win_starts = np.arange(n_windows) * 50
    win_gyro_mean = np.array([gyro_mag[s:s + 100].mean() for s in win_starts])
    win_gyro_std = np.array([gyro_mag[s:s + 100].std() for s in win_starts])
    win_gyro_bc_mean = np.array([gyro_bc_mag[s:s + 100].mean() for s in win_starts])
    # CSV per window
    header = "window_index,start_sample,grid_start_rel_sec,heel_saturation_ratio,ball_saturation_ratio,heel_mean_adc,ball_mean_adc,gyro_magnitude_mean_rad_s,gyro_magnitude_std_rad_s,gyro_bias_corrected_magnitude_mean_rad_s\n"
    rows = ["window_index,start_sample,grid_start_rel_sec,heel_saturation_ratio,ball_saturation_ratio,heel_mean_adc,ball_mean_adc,gyro_magnitude_mean_rad_s,gyro_magnitude_std_rad_s,gyro_bias_corrected_magnitude_mean_rad_s"]
    for k in range(n_windows):
        s = k * 50
        rows.append(f"{k},{s},{float(rel_sec[s]):.3f},{float(heel_win_sat[k]):.6f},{float(ball_win_sat[k]):.6f},{float(fsr_windows[k,0].mean()):.4f},{float(fsr_windows[k,1].mean()):.4f},{float(win_gyro_mean[k]):.6f},{float(win_gyro_std[k]):.6f},{float(win_gyro_bc_mean[k]):.6f}")
    OUT_CSV.write_text("\n".join(rows) + "\n", encoding="utf-8")

    pressure_quality = {
        "status": "verified_data_quality_only",
        "n_samples": n_samples,
        "n_windows": n_windows,
        "sampling_interval_sec": dt,
        "sensors": {
            "right_heel": {"adc_min": float(heel.min()), "adc_max": float(heel.max()), "adc_mean": float(heel.mean()), "adc_median": float(np.median(heel)), "saturation_4095_ratio": float(heel_sat.mean()), "above_4000_ratio": float((heel >= 4000).mean()), "non_saturated_samples": int((~heel_sat).sum()), "non_saturated_mean": float(heel[~heel_sat].mean()) if (~heel_sat).any() else None, "non_saturated_median": float(np.median(heel[~heel_sat])) if (~heel_sat).any() else None},
            "right_ball": {"adc_min": float(ball.min()), "adc_max": float(ball.max()), "adc_mean": float(ball.mean()), "adc_median": float(np.median(ball)), "saturation_4095_ratio": float(ball_sat.mean()), "above_4000_ratio": float((ball >= 4000).mean()), "non_saturated_samples": int((~ball_sat).sum()), "non_saturated_mean": float(ball[~ball_sat].mean()) if (~ball_sat).any() else None, "non_saturated_median": float(np.median(ball[~ball_sat])) if (~ball_sat).any() else None},
        },
        "both_sensors_non_saturated_samples": int(both_unsat.sum()),
        "both_sensors_non_saturated_positive_sum_samples": int(both_pos.sum()),
        "non_saturated_only_exploratory_ball_share": ({"mean": float(ball_share.mean()), "median": float(np.median(ball_share)), "n": int(len(ball_share))} if len(ball_share) else None),
        "window_saturation": {
            "heel_ratio": mean_std(heel_win_sat), "ball_ratio": mean_std(ball_win_sat),
            "windows_with_both_saturation_below_0_10": int(((heel_win_sat < 0.10) & (ball_win_sat < 0.10)).sum()),
            "windows_with_both_saturation_below_0_20": int(((heel_win_sat < 0.20) & (ball_win_sat < 0.20)).sum()),
            "windows_with_both_saturation_below_0_50": int(((heel_win_sat < 0.50) & (ball_win_sat < 0.50)).sum()),
            "windows_with_both_saturation_at_or_above_0_50": int(((heel_win_sat >= 0.50) & (ball_win_sat >= 0.50)).sum()),
        },
        "warning": "heel 46.64% and ball 74.55% of samples at FSR ADC 4095. Only 3/68 windows have both sensors below 50% saturation and 0/68 below 10%. Reliable heel/ball load distribution or heel-to-ball timing cannot be claimed from this file.",
    }
    rotation = {
        "status": "exploratory_right_foot_only",
        "mount_axis_verified": False,
        "raw_gyro_magnitude_rad_s": mean_std(gyro_mag),
        "bias_corrected_gyro_magnitude_rad_s": mean_std(gyro_bc_mag),
        "angular_acceleration_norm_rad_s2": mean_std(ang_acc),
        "window_gyro_magnitude_mean_rad_s": mean_std(win_gyro_mean),
        "window_gyro_magnitude_std_rad_s": mean_std(win_gyro_std),
        "window_gyro_bias_corrected_magnitude_mean_rad_s": mean_std(win_gyro_bc_mean),
        "note": "Right-foot gyro magnitude and frame-to-frame angular change only. Sensor-to-foot axes are unverified (initial gravity tilt ~56.7 deg from z), so no yaw/turn angle, left-right rotation asymmetry, or clinical instability label is derived.",
    }
    not_available = {
        "bilateral_pressure_distribution": {"available": False, "reason": "left_foot_data_missing; only right-foot FSR channels exist"},
        "left_right_contact_time_difference": {"available": False, "reason": "left_foot_data_missing"},
        "left_right_contact_time_asymmetry_pct": {"available": False, "reason": "left_foot_data_missing"},
        "bilateral_pressure_asymmetry_index": {"available": False, "reason": "left_foot_data_missing"},
        "heel_to_ball_pressure_transition_time": {"available": False, "reason": "pressure_saturation_unreliable (heel 46.6%, ball 74.6%; 0/68 windows both below 10% saturation) and no independent contact labels"},
        "step_interval_and_regularity": {"available": False, "reason": "no validated bilateral gait events; right pressure saturated; no independent observed step/contact timestamps"},
        "cadence_and_gait_speed": {"available": False, "reason": "no bilateral step events and no GPS/location data in current dataset"},
        "foot_rotation_yaw_or_turning_angle": {"available": False, "reason": "right-foot only; sensor mounting axis unverified; no left foot"},
        "balance_instability_indicators": {"available": False, "reason": "no validated balance/fall outcome labels or clinically validated thresholds; right-foot pressure unreliable; left foot missing"},
        "gps_speed_or_location": {"available": False, "reason": "GPS is collected separately by smartphone and is not present in current data"},
    }
    # 제안: crisis/RAG에 넘길 때 사용할 수 있는 증거 필드(현재 값은 null/제한)
    rag = {
        "schema": "balance_stability_evidence_v1",
        "current_status": "feasibility_only_not_validated",
        "evidence_id_example": "bs-right-foot-session-1",
        "quality": {"source": "actual_right_foot_processed_npz", "single_foot_only": True, "pressure_saturation_high": True, "independent_labels": False},
        "pressure_balance": {"available_for_clinical_use": False, "left_load_ratio": None, "right_load_ratio": None, "heel_ball_ratio_right": None, "left_right_asymmetry_index": None, "heel_to_ball_transition_ms_right": None, "reasons": ["pressure_saturation", "left_foot_missing"]},
        "gait_temporal": {"available_for_clinical_use": False, "step_interval_mean_ms": None, "step_interval_cv": None, "cadence_steps_per_min": None, "regularity": None, "reasons": ["no_bilateral_events", "pressure_saturation"]},
        "rotation": {"available_for_exploratory_use": True, "right_gyro_magnitude_mean_rad_s": rotation["raw_gyro_magnitude_rad_s"]["mean"], "right_gyro_magnitude_p95_rad_s": rotation["raw_gyro_magnitude_rad_s"]["p95"], "yaw_or_turning_available": False, "reason": "axis_unverified_single_foot"},
        "instability": {"validated_flag": None, "reason": "no_clinically_validated_labels_or_thresholds"},
        "rag_use_rules": ["null 필드를 문장으로 채우지 않는다", "양발·비포화·독립 정답이 확인된 지표만 위기/복지 추천의 근거로 인용한다", "현재 파일에서는 pressure/gait/bilateral 항목을 RAG 근거로 사용하지 않는다", "오른발 회전 활동량은 탐색적 설명에만 사용하고 위험 점수나 진단으로 표현하지 않는다"],
    }
    summary = {
        "schema_version": "balance_stability_feasibility_v1",
        "generated_from": str(SRC.relative_to(ROOT)),
        "scope": "right_foot_actual_single_session_feasibility_review",
        "n_samples": n_samples,
        "n_windows": n_windows,
        "duration_sec": float((t_ms[-1] - t_ms[0]) / 1000.0),
        "data_limitations": ["single_person_single_session", "right_foot_only_no_left", "no_gps", "no_independent_contact_or_gait_labels", "sensor_mount_axis_and_firmware_settings_unverified"],
        "pressure_quality": pressure_quality,
        "rotation_exploratory": rotation,
        "not_available": not_available,
        "rag_evidence_contract": rag,
        "conclusion": "검증 가능한 것은 데이터 품질(포화)과 오른발 자이로 활동량의 탐색적 기술통계뿐이다. 좌우 압력 분포, 접지 시간 차이, 보행 간격·규칙성, 균형 불안정 징후는 양발 데이터·비포화 압력·독립 정답이 없어 산출하지 않는다.",
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out": str(OUT_JSON), "pressure_saturation": {"heel": pressure_quality["sensors"]["right_heel"]["saturation_4095_ratio"], "ball": pressure_quality["sensors"]["right_ball"]["saturation_4095_ratio"]}, "windows_both_lt_0.1": pressure_quality["window_saturation"]["windows_with_both_saturation_below_0_10"], "windows_both_lt_0.5": pressure_quality["window_saturation"]["windows_with_both_saturation_below_0_50"], "gyro_mean": rotation["raw_gyro_magnitude_rad_s"]["mean"], "not_available": list(not_available)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

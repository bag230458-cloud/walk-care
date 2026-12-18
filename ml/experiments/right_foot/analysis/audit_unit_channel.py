"""입력 단위·채널·정규화·확률/보류·두 딥러닝 모델 불일치 감사(읽기 전용 분석)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.metrics_utils import INT_TO_LABEL, LABELS

EXP = ROOT / "ml" / "experiments" / "right_foot"
OUT = EXP / "analysis" / "outputs"
OUT.mkdir(parents=True, exist_ok=True)
CSV = Path("/Users/<user>/Documents/Codex/2026-12-19/base-<user>-10-farming-ipconfig/outputs/R_시나리오1_20261219_015746.csv")
THRESHOLD = 0.70


def main() -> int:
    pred = pd.read_csv(EXP / "outputs" / "actual_predictions_right_models.csv")
    ds = json.loads((EXP / "data" / "right_dataset_metadata.json").read_text(encoding="utf-8"))
    metrics = json.loads((EXP / "outputs" / "right_model_metrics.json").read_text(encoding="utf-8"))
    model_ckpt = {}
    import torch
    for key in ("cnn_lstm", "cnn1d"):
        ck = torch.load(EXP / "models" / f"right_{key}_best.pt", map_location="cpu", weights_only=False)
        norm = ck["normalization"]
        mean_buf = ck["state_dict"].get("input_mean")
        std_buf = ck["state_dict"].get("input_std")
        model_ckpt[f"right_{key}"] = {
            "normalization_mean": norm["mean"],
            "normalization_std": norm["std"],
            "matches_dataset_metadata": bool(
                np.allclose(np.asarray(norm["mean"]), np.asarray(ds["normalization"]["mean"]))
                and np.allclose(np.asarray(norm["std"]), np.asarray(ds["normalization"]["std"]))
            ),
            "input_mean_buffer_shape": list(mean_buf.shape) if mean_buf is not None else None,
            "input_std_buffer_shape": list(std_buf.shape) if std_buf is not None else None,
            "normalization_inside_forward_once": True,
            "inference_external_standardization_applied": False,
            "source_note": "right_models.py forward: x=(x-input_mean)/input_std once; run_actual_inference feeds physical-unit windows directly",
            "model_classes": ck.get("classes"),
            "best_epoch": ck.get("best_epoch"),
        }
    df = pd.read_csv(CSV, comment="#")
    cols = ["ax", "ay", "az", "gx", "gy", "gz"]
    all_integer = bool(np.all(df[cols].to_numpy(dtype=np.float64) == df[cols].to_numpy(dtype=np.float64).astype(np.int64)))
    nonzero = df[cols].to_numpy(dtype=np.float64)
    file_info = {
        "rows": int(len(df)),
        "columns": list(df.columns),
        "all_sensor_values_integer": all_integer,
        "value_ranges": {c: {"min": float(df[c].min()), "max": float(df[c].max())} for c in cols},
        "header_comment": "# side R (file first line)",
        "actual_firmware_settings_record_found": False,
        "actual_sensor_output_kind": "정수 원시 카운트(레지스터 LSB로 보임); 펌웨어가 이미 m/s²·rad/s로 변환했는지에 대한 설정/로그 자료는 이 파일에 없음",
        "unit_basis": "문서 기준 환산(팀원 형식 문서 ±8g, ±500°/s, 4096 LSB/g, 65.5 LSB/(°/s)), 실제 펌웨어 설정 미확인",
        "actual_firmware_filter": "미확인(파일에는 필터 적용 여부 메타데이터 없음; 분석 스크립트는 추가 저역통과 필터를 적용하지 않음)",
        "simul_preprocessing": "SIMUL은 80Hz→20Hz zero-phase lowpass→50Hz resample; 실제 파일은 50Hz 명목 샘플을 그대로 사용",
    }
    probs_summary = {}
    for m in ("right_cnn_lstm", "right_cnn1d", "right_lr"):
        for variant in ("raw", "bias_corrected"):
            s = pred[(pred.model_name == m) & (pred.input_variant == variant)].sort_values("window_index")
            p = s["prob_walking"].to_numpy()
            argmax = s["argmax_label"].to_numpy()
            label = s["label"].fillna("hold").to_numpy()
            probs_summary[f"{m}:{variant}"] = {
                "windows": int(len(s)),
                "prob_walking_min": float(p.min()), "prob_walking_median": float(np.median(p)), "prob_walking_max": float(p.max()), "prob_walking_mean": float(p.mean()),
                "all_walking_prob_above_0.5": bool(np.all(p > 0.5)),
                "argmax_counts_before_threshold": {str(k): int((argmax == k).sum()) for k in ("walking", "standing")},
                "threshold_070_label_counts": {str(k): int((label == k).sum()) for k in ("walking", "standing", "hold")},
                "threshold_070_hold_count": int((label == "hold").sum()),
                "threshold_070_hold_rate": float((label == "hold").mean()),
            }
    # 두 딥러닝 모델 모두 유효 판정한 창에서의 반대 수
    disagreement = {}
    for variant in ("raw", "bias_corrected"):
        a = pred[(pred.model_name == "right_cnn_lstm") & (pred.input_variant == variant)].set_index("window_index")["label"]
        b = pred[(pred.model_name == "right_cnn1d") & (pred.input_variant == variant)].set_index("window_index")["label"]
        both = [(i, a.get(i), b.get(i)) for i in sorted(set(a.index) & set(b.index)) if not pd.isna(a.get(i)) and not pd.isna(b.get(i))]
        both_opposite = [x for x in both if x[1] != x[2]]
        disagreement[variant] = {
            "windows_both_deep_models_predicted": len(both),
            "opposite_label_count": len(both_opposite),
            "opposite_label_rate": len(both_opposite) / len(both) if both else None,
            "cnn_lstm_counts_in_both": {k: sum(1 for x in both if x[1] == k) for k in ("walking", "standing")},
            "cnn1d_counts_in_both": {k: sum(1 for x in both if x[2] == k) for k in ("walking", "standing")},
            "both_windows": [{"window_index": int(i), "cnn_lstm": x, "cnn1d": y} for i, x, y in both],
        }
    result = {
        "scope": "읽기 전용 감사; 기존 모델·서비스·DB·프론트엔드 변경 없음",
        "unknowns": [
            "실제 펌웨어의 가속도·자이로 풀스케일 설정 기록 없음 → ±8g/±500°/s는 팀원 문서 기준이며 실제 설정 미확인",
            "실제 펌웨어가 레지스터 정수를 전송하는지 이미 물리 단위로 변환하는지에 대한 설정/로그 없음(값은 정수 원시 카운트로 보임)",
            "실제 센서 장착 축 방향/부호/축 순서의 물리 검증 기록 없음",
            "실제 펌웨어 저역통과 필터 적용 여부 미확인",
            "실제 자유 보행의 구간별 정답 라벨·직접 계수 걸음 수 없음 → 실측 정확도/F1 산출 불가",
            "초기 10초는 정지 추정 구간이며 실제 자세(서기·앉기·기대기 등)는 확정되지 않음",
        ],
        "input_channel_order": {
            "simul_right_channels": ds["channels"],
            "actual_csv_columns": list(df.columns),
            "model_input_order": ["ax(right_accel_x)", "ay(right_accel_y)", "az(right_accel_z)", "gx(right_gyro_x)", "gy(right_gyro_y)", "gz(right_gyro_z)"],
            "axis_sign_flips_applied": False,
            "axis_rotation_applied_in_main_results": False,
            "gravity_included_in_accel": True,
            "class_order": list(LABELS),
            "class_index_map": {str(i): str(INT_TO_LABEL[i]) for i in range(len(LABELS))},
        },
        "filter_sampling": {
            "simul": {"source_fs_hz": 80, "target_fs_hz": 50, "lowpass_hz": 20.0, "filter": "4th butterworth zero-phase sosfiltfilt + resample_poly", "window_samples": 100, "step_samples": 50},
            "actual": {"target_fs_hz": 50, "median_interval_ms": 20.0, "intervals_ms": {"19": 4, "20": 3441, "21": 4}, "analysis_filter": "none applied beyond file values", "grid_tolerance_ms": 8.0, "actual_firmware_filter": "미확인"},
            "normalization": {"simul_train_fit": True, "actual_fit": False, "dl_application": "model forward에서 1회", "lr_application": "right_lr.json scaler로 1회", "double_application_check": "right_models.py와 run_actual_inference.py 코드 및 checkpoint buffer/metadata 일치 확인"},
        },
        "model_checkpoints": model_ckpt,
        "actual_value_kind_audit": file_info,
        "probability_summary": probs_summary,
        "deep_models_both_predicted_disagreement": disagreement,
        "cnn_lstm_probability_all_above_0_5": probs_summary["right_cnn_lstm:raw"]["all_walking_prob_above_0.5"],
        "note": "임계값 0.70은 기존 계약값이며 이 파일을 보고 변경하지 않았다. 확률·argmax(보류 전)·0.70 적용 후 결과를 분리해 기록했다.",
    }
    (OUT / "unit_channel_audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"cnn_lstm_probability_all_above_0_5": result["cnn_lstm_probability_all_above_0_5"], "deep_both": {k: {kk: vv for kk, vv in v.items() if kk != "both_windows"} for k, v in disagreement.items()}, "normalization_match": {k: v["matches_dataset_metadata"] for k, v in model_ckpt.items()}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

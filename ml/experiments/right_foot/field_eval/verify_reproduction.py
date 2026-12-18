#!/usr/bin/env python3
"""기존 오른발 예측을 같은 입력에서 모델 재실행으로 재현하는지 확인한다.

- 기존 예측 CSV만 다시 집계하는 public_validation 정정표와 달리, 이 스크립트는 모델을 실제 CPU로 실행한다.
- 새 실측 현장 설정을 확정하지 않는다. 기존 처리 입력(actual_processed.npz)과 기존 원시 CSV의 문서 기준 변환 회귀만 확인한다.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

FIELD_EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = FIELD_EVAL_DIR.parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ml.experiments.right_foot.field_eval.config import (  # noqa: E402
    FROZEN_CONFIG_PATH, RIGHT_FOOT_DIR, THRESHOLD, sha256_file, verify_frozen_artifacts,
)
from ml.experiments.right_foot.field_eval.models import (  # noqa: E402
    decision_records, load_frozen_models, probabilities_for_all_models,
)
from ml.experiments.right_foot.field_eval.signal_qc import build_field_windows, load_sensor_csv  # noqa: E402

KST = timezone(timedelta(hours=9))
RESULTS_DIR = FIELD_EVAL_DIR / "results"
OUT_PATH = RESULTS_DIR / "reproduction_check.json"
ACTUAL_NPZ = RIGHT_FOOT_DIR / "outputs" / "actual_processed.npz"
ACTUAL_PRED = RIGHT_FOOT_DIR / "outputs" / "actual_predictions_right_models.csv"
MAG_PRED = RIGHT_FOOT_DIR / "analysis" / "outputs" / "actual_magnitude_model_predictions.csv"

MODEL_TO_EXISTING = {"right_6ch_cnn_lstm": "right_cnn_lstm", "right_1d_cnn": "right_cnn1d"}
MAG_VARIANT = {"raw": "mag_raw", "bias_corrected": "mag_gyro_bias_corrected"}


def _existing_reference(model_key: str, variant: str) -> pd.DataFrame:
    if model_key == "right_2ch_mag_cnn_lstm":
        df = pd.read_csv(MAG_PRED)
        return df[df["input_variant"] == MAG_VARIANT[variant]].sort_values("window_index").reset_index(drop=True)
    df = pd.read_csv(ACTUAL_PRED)
    return df[(df["model_name"] == MODEL_TO_EXISTING[model_key]) & (df["input_variant"] == variant)].sort_values("window_index").reset_index(drop=True)


def compare_against_existing(models: dict, windows6: dict[str, np.ndarray]) -> dict:
    """windows6: variant -> (68,6,100) windows. 반환: 모델별/변형별 재현 비교."""
    out: dict = {}
    for variant, w6 in windows6.items():
        probs = probabilities_for_all_models(models, w6)
        out[variant] = {}
        for key in models:
            p = probs[key]
            recs = decision_records(p, THRESHOLD)
            old = _existing_reference(key, variant)
            if len(old) != len(recs):
                raise RuntimeError(f"기존 예측 행 수({len(old)})와 재실행 창 수({len(recs)})가 다릅니다: {key}/{variant}")
            old_pw = old["prob_walking"].to_numpy(dtype=float)
            old_ps = old["prob_standing"].to_numpy(dtype=float)
            new_labels = np.asarray([r["label"] or "" for r in recs], dtype=object)
            old_labels = old["label"].fillna("").to_numpy(dtype=object)
            new_status = np.asarray([r["prediction_status"] for r in recs], dtype=object)
            old_status = old["prediction_status"].to_numpy(dtype=object)
            max_pw = float(np.max(np.abs(old_pw - p[:, 1])))
            max_ps = float(np.max(np.abs(old_ps - p[:, 0])))
            label_diff = int(np.sum(old_labels != new_labels))
            status_diff = int(np.sum(old_status != new_status))
            out[variant][key] = {
                "windows": int(len(recs)),
                "max_abs_prob_walking_diff": max_pw,
                "max_abs_prob_standing_diff": max_ps,
                "label_mismatch_count": label_diff,
                "prediction_status_mismatch_count": status_diff,
                "prob_tolerance": 1e-6,
                "labels_and_status_exact_match": bool(label_diff == 0 and status_diff == 0),
                "reproduced": bool(max_pw <= 1e-6 and max_ps <= 1e-6 and label_diff == 0 and status_diff == 0),
                "recomputed_counts": {
                    "walking": int(sum(1 for r in recs if r["label"] == "walking")),
                    "standing": int(sum(1 for r in recs if r["label"] == "standing")),
                    "hold": int(sum(1 for r in recs if r["prediction_status"] == "hold")),
                },
                "existing_counts": {
                    "walking": int((old["label"] == "walking").sum()),
                    "standing": int((old["label"] == "standing").sum()),
                    "hold": int((old["prediction_status"] == "hold").sum()),
                },
            }
    return out


def main() -> int:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()
    hash_check = verify_frozen_artifacts()
    cfg = json.loads(FROZEN_CONFIG_PATH.read_text(encoding="utf-8"))
    if not hash_check["all_match"]:
        print("ERROR: frozen config artifact hash mismatch", file=sys.stderr)
        return 2
    models = load_frozen_models()["models"]
    npz = np.load(ACTUAL_NPZ)
    windows6 = {"raw": npz["windows_raw"], "bias_corrected": npz["windows_bias_corrected"]}
    processed_cmp = compare_against_existing(models, windows6)

    # 기존 원시 CSV가 있으면 문서 기준 변환(±8g/±500°/s register LSB)을 회귀 재현용으로만 적용해 본다.
    raw_info: dict = {"available": False}
    try:
        from ml.experiments.right_foot.run_actual_inference import ACTUAL_DEFAULT  # 기존 스크립트의 기본 경로(읽기 전용)
        raw_path = Path(ACTUAL_DEFAULT)
        if raw_path.exists():
            parsed = load_sensor_csv(raw_path)
            plan = {"conversion": "register_lsb_8g_500dps_to_si_once", "accel_range_g": 8.0, "gyro_range_dps": 500.0}
            built = build_field_windows(parsed, plan)
            raw_windows = [w for w in built["windows"] if w["input_status"] == "valid"]
            w6r = np.stack([w["window6"] for w in raw_windows], axis=0) if raw_windows else np.zeros((0, 6, 100), dtype=np.float32)
            npz_raw = npz["windows_raw"]
            same_shape = tuple(w6r.shape) == tuple(npz_raw.shape)
            max_input_diff = float(np.max(np.abs(w6r - npz_raw))) if same_shape and w6r.size else None
            raw_cmp = compare_against_existing(models, {"raw": w6r})["raw"]
            raw_info = {
                "available": True,
                "execution_kind": "legacy_offline_regression_only_not_field_setting_confirmation",
                "legacy_conversion_assumption": "register LSB with documented ±8g/±500°/s was assumed ONLY to replay the existing raw CSV; this does NOT confirm the board's firmware settings for field use.",
                "source_file_name": raw_path.name,
                "source_sha256": parsed["sha256"],
                "note_source": "the existing raw CSV path outside the repository was read read-only; no raw data copied into field_eval",
                "candidate_windows": built["qc"]["window_counts"]["candidate_windows"],
                "input_valid_windows": built["qc"]["window_counts"]["input_valid_windows"],
                "input_invalid_windows": built["qc"]["window_counts"]["input_invalid_windows"],
                "windows_shape_matches_actual_processed_npz": bool(same_shape),
                "max_abs_window_value_diff_vs_npz_windows_raw": max_input_diff,
                "window_exact_reproduction": bool(same_shape and max_input_diff is not None and max_input_diff <= 1e-6),
                "model_rerun_comparison": raw_cmp,
            }
        else:
            raw_info = {"available": False, "reason": "existing raw CSV not found at the legacy default path"}
    except Exception as exc:  # 원시 CSV 재현은 부가 검증이므로 실패 사유를 남기고 계속
        raw_info = {"available": False, "reason": f"legacy raw replay error: {exc}"}

    processed_ok = all(v["reproduced"] for var in processed_cmp.values() for v in var.values())
    raw_ok = (not raw_info.get("available")) or all(v["reproduced"] for v in raw_info.get("model_rerun_comparison", {}).values())
    result = {
        "schema_version": "field_eval_reproduction_v1",
        "generated_at_kst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "execution_kind": "model_execution_rerun_on_existing_windows",
        "distinct_from": "public_validation_correction.json = reaggregation_of_existing_prediction_csv_only (no model execution)",
        "frozen_config": {"path": "ml/experiments/right_foot/field_eval/frozen_eval_config.json", "sha256": sha256_file(FROZEN_CONFIG_PATH), "threshold": cfg["threshold"]},
        "artifact_hash_verification": hash_check,
        "model_rerun_on_existing_processed_windows": {
            "source_npz": "ml/experiments/right_foot/outputs/actual_processed.npz",
            "source_npz_sha256": sha256_file(ACTUAL_NPZ),
            "comparison_targets": ["ml/experiments/right_foot/outputs/actual_predictions_right_models.csv", "ml/experiments/right_foot/analysis/outputs/actual_magnitude_model_predictions.csv"],
            "note": "기존 processed windows_raw / windows_bias_corrected를 그대로 입력해 세 모델을 CPU 재실행하고 기존 예측 CSV와 비교했다. 모델·임계값·정규화는 변경하지 않았다.",
            "comparison": processed_cmp,
            "all_reproduced": processed_ok,
        },
        "legacy_raw_csv_regression": raw_info,
        "summary": {
            "all_reproduced": bool(processed_ok and raw_ok),
            "processed_windows_reproduced": processed_ok,
            "legacy_raw_regression_available": bool(raw_info.get("available")),
            "legacy_raw_regression_reproduced": raw_ok if raw_info.get("available") else None,
            "elapsed_seconds": round(time.time() - started, 3),
            "model_facing_scope": "existing actual processed windows and legacy raw regression only; no independent field ground truth and no accuracy/F1 claim",
        },
    }
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False))
    return 0 if result["summary"]["all_reproduced"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

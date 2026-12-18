from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from app.ml_model import ModelRunner

EVAL_DIR = ROOT / "ml" / "evaluation"
DL_EVAL_DIR = EVAL_DIR / "dl"
PROCESSED_DIR = ROOT / "ml" / "data" / "processed"
MODEL_PATH = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"


def ml_runtime_latency() -> dict:
    final_metrics = json.loads((EVAL_DIR / "final_metrics.json").read_text(encoding="utf-8"))
    features = final_metrics["selected_features"]
    frame = pd.read_csv(PROCESSED_DIR / "test_features.csv")
    windows = np.load(PROCESSED_DIR / "dl" / "test_windows.npy")
    runner = ModelRunner(str(MODEL_PATH))
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    payloads = []
    for _, row in frame.iterrows():
        payloads.append(
            {
                "contract_version": IMU_CONTRACT_VERSION,
                "valid": True,
                "values": {name: float(row[name]) for name in features},
                "sample_rate_hz": IMU_TARGET_FS_HZ,
                "window_samples": IMU_WINDOW_SAMPLES,
                "window_seconds": IMU_WINDOW_SECONDS,
                "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
            }
        )
    for payload in payloads[:10]:
        runner.predict_imu(payload, context=context)
    started = time.perf_counter()
    for payload in payloads:
        runner.predict_imu(payload, context=context)
    loader_ms = (time.perf_counter() - started) / len(payloads) * 1000.0
    sample_count = min(200, len(windows))
    started = time.perf_counter()
    for idx in range(sample_count):
        window = windows[idx]
        extract_imu_features(window[0:3].T, window[3:6].T, window[6:9].T, window[9:12].T)
    feature_ms = (time.perf_counter() - started) / sample_count * 1000.0
    started = time.perf_counter()
    for idx in range(sample_count):
        window = windows[idx]
        extracted = extract_imu_features(window[0:3].T, window[3:6].T, window[6:9].T, window[9:12].T)
        payload = {
            "contract_version": IMU_CONTRACT_VERSION,
            "valid": True,
            "values": {name: float(extracted["values"][name]) for name in features},
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "window_seconds": IMU_WINDOW_SECONDS,
            "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
        }
        runner.predict_imu(payload, context=context)
    e2e_ms = (time.perf_counter() - started) / sample_count * 1000.0
    return {
        "loader_only_ms_per_window": loader_ms,
        "feature_extraction_ms_per_window": feature_ms,
        "end_to_end_feature_plus_loader_ms_per_window": e2e_ms,
        "model_json_size_bytes": MODEL_PATH.stat().st_size,
        "joblib_size_bytes": (ROOT / "ml" / "models" / "imu_walking_standing_v1.joblib").stat().st_size,
        "test_windows": len(payloads),
        "feature_samples_timed": sample_count,
    }


def main() -> None:
    ml_metrics = json.loads((EVAL_DIR / "final_metrics.json").read_text(encoding="utf-8"))
    ml_comparison = json.loads((EVAL_DIR / "model_comparison.json").read_text(encoding="utf-8"))
    dl_comparison = json.loads((DL_EVAL_DIR / "dl_model_comparison.json").read_text(encoding="utf-8"))
    dl_onnx = json.loads((DL_EVAL_DIR / "dl_onnx_verification.json").read_text(encoding="utf-8"))
    latency = ml_runtime_latency()
    rows = []
    for entry in ml_comparison:
        name = entry["name"]
        val = entry["validation"]
        test = entry["test"]
        cm = test["confusion_matrix"]
        is_final_ml = name == ml_metrics["selected_model"]
        if name == "majority_baseline":
            input_type = "baseline"
            deployment_size = 0
            single_ms = None
            batch_ms = entry["mean_inference_ms_per_window"]
        else:
            input_type = "handcrafted_features"
            deployment_size = entry["serialized_size_bytes"]
            single_ms = latency["loader_only_ms_per_window"] if is_final_ml else None
            batch_ms = entry["mean_inference_ms_per_window"]
        rows.append(
            {
                "model": name,
                "family": entry["family"],
                "input_type": input_type,
                "feature_or_parameter_count": entry["feature_count"],
                "val_accuracy": val["accuracy"],
                "val_balanced_accuracy": val["balanced_accuracy"],
                "val_macro_f1": val["macro_f1"],
                "test_accuracy": test["accuracy"],
                "test_balanced_accuracy": test["balanced_accuracy"],
                "test_macro_f1": test["macro_f1"],
                "test_walking_precision": test["walking_precision"],
                "test_walking_recall": test["walking_recall"],
                "test_walking_f1": test["walking_f1"],
                "test_standing_precision": test["standing_precision"],
                "test_standing_recall": test["standing_recall"],
                "test_standing_f1": test["standing_f1"],
                "test_cm_tn": cm["tn"],
                "test_cm_fp": cm["fp"],
                "test_cm_fn": cm["fn"],
                "test_cm_tp": cm["tp"],
                "cpu_single_window_ms": single_ms,
                "cpu_batch_ms_per_window": batch_ms,
                "deployment_model_size_bytes": deployment_size,
                "onnx_size_bytes": None,
                "onnx_label_match_all": None,
                "onnx_max_abs_logit_diff": None,
                "feature_extraction_ms_per_window": latency["feature_extraction_ms_per_window"] if is_final_ml else None,
                "end_to_end_ms_per_window": latency["end_to_end_feature_plus_loader_ms_per_window"] if is_final_ml else None,
                "selected_final_overall": False,
            }
        )
    for entry in dl_comparison:
        name = entry["model"]
        onnx_info = dl_onnx.get(name, {})
        rows.append(
            {
                "model": name,
                "family": "deep_learning",
                "input_type": "raw_12ch_100steps",
                "feature_or_parameter_count": entry["parameters"],
                "val_accuracy": entry["val_accuracy"],
                "val_balanced_accuracy": entry["val_balanced_accuracy"],
                "val_macro_f1": entry["val_macro_f1"],
                "test_accuracy": entry["test_accuracy"],
                "test_balanced_accuracy": entry["test_balanced_accuracy"],
                "test_macro_f1": entry["test_macro_f1"],
                "test_walking_precision": entry["test_walking_precision"],
                "test_walking_recall": entry["test_walking_recall"],
                "test_walking_f1": entry["test_walking_f1"],
                "test_standing_precision": entry["test_standing_precision"],
                "test_standing_recall": entry["test_standing_recall"],
                "test_standing_f1": entry["test_standing_f1"],
                "test_cm_tn": entry["test_cm_tn"],
                "test_cm_fp": entry["test_cm_fp"],
                "test_cm_fn": entry["test_cm_fn"],
                "test_cm_tp": entry["test_cm_tp"],
                "cpu_single_window_ms": entry["cpu_single_window_ms_mean"],
                "cpu_batch_ms_per_window": entry["cpu_batch_ms_per_window"],
                "deployment_model_size_bytes": entry["onnx_size_bytes"] if entry.get("onnx_size_bytes") else entry["state_dict_size_bytes"],
                "onnx_size_bytes": entry.get("onnx_size_bytes"),
                "onnx_label_match_all": onnx_info.get("label_match_all"),
                "onnx_max_abs_logit_diff": onnx_info.get("max_abs_logit_diff"),
                "feature_extraction_ms_per_window": None,
                "end_to_end_ms_per_window": onnx_info.get("onnx_cpu_single_window_ms_mean") if onnx_info.get("status") == "verified" else None,
                "selected_final_overall": False,
            }
        )
    df = pd.DataFrame(rows)
    model_candidates = df[df["model"] != "majority_baseline"].copy()
    model_candidates["_size"] = model_candidates["deployment_model_size_bytes"].fillna(10**12)
    model_candidates["_latency"] = model_candidates["cpu_single_window_ms"].fillna(model_candidates["cpu_batch_ms_per_window"]).fillna(10**9)
    best = model_candidates.sort_values(
        ["val_macro_f1", "val_balanced_accuracy", "val_accuracy", "_size", "_latency"],
        ascending=[False, False, False, True, True],
    ).iloc[0]
    selected_name = str(best["model"])
    df.loc[df["model"] == selected_name, "selected_final_overall"] = True
    df.drop(columns=["_size", "_latency"], errors="ignore").to_csv(EVAL_DIR / "all_models_comparison.csv", index=False)
    comparison_payload = {"rows": df.to_dict(orient="records"), "ml_runtime_latency": latency, "selection_rule": "validation macro F1, then validation balanced accuracy, validation accuracy; tie-break smaller deployment model size then faster CPU latency. Test metrics reported only after selection."}
    (EVAL_DIR / "all_models_comparison.json").write_text(json.dumps(comparison_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    selection = {
        "selected_model": selected_name,
        "rule": comparison_payload["selection_rule"],
        "validation_tie_note": "logistic_regression_selected and cnn_lstm have identical validation macro F1/balanced accuracy/accuracy in this run; smaller deployment model size selects logistic_regression_selected.",
        "selected_row": df[df["model"] == selected_name].iloc[0].to_dict(),
        "ml_selected_model": ml_metrics["selected_model"],
        "dl_best_by_validation": max(dl_comparison, key=lambda x: (x["val_macro_f1"], x["val_balanced_accuracy"], x["val_accuracy"]))["model"],
        "ml_runtime_latency": latency,
        "test_metrics_note": "Test metrics are not used to choose the final model; they are reported for all candidates after validation-based selection.",
    }
    (EVAL_DIR / "final_selection.json").write_text(json.dumps(selection, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"selected_model": selected_name, "ml_latency": latency, "top_rows": df.sort_values(["val_macro_f1", "val_balanced_accuracy"], ascending=False)[["model", "val_macro_f1", "test_macro_f1", "test_cm_fp", "test_cm_fn", "deployment_model_size_bytes"]].to_dict(orient="records")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

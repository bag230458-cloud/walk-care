from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from app.ml_model import ModelRunner
from ml.training.dl_models import build_model

PROCESSED_DL = ROOT / "ml" / "data" / "processed" / "dl"
EVAL_DIR = ROOT / "ml" / "evaluation"
MODEL_JSON = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"


def make_payload(window: np.ndarray, model: ModelRunner) -> dict:
    features = extract_imu_features(window[0:3].T, window[3:6].T, window[6:9].T, window[9:12].T)
    return {
        "contract_version": IMU_CONTRACT_VERSION,
        "valid": features["valid"],
        "values": None if features["values"] is None else {name: float(features["values"][name]) for name in model.imu_feature_names},
        "sample_rate_hz": features["sample_rate_hz"],
        "window_samples": features["window_samples"],
        "window_seconds": features["window_seconds"],
        "units": features["units"],
    }


def run_ml_local() -> dict:
    runner = ModelRunner(str(MODEL_JSON))
    windows = np.load(PROCESSED_DL / "test_windows.npy")
    labels = np.load(PROCESSED_DL / "test_labels.npy")
    saved = pd.read_csv(EVAL_DIR / "test_predictions.csv")
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    payloads = [make_payload(windows[i], runner) for i in range(len(windows))]
    raw_matches = 0
    default_heavy_hold = 0
    started = time.perf_counter()
    for payload, expected in zip(payloads, saved["pred_label_name"].tolist()):
        result = runner.predict_imu(payload, context=context, confidence_threshold=0.0)
        if result["used"] and result["label"] == expected:
            raw_matches += 1
        default_result = runner.predict_imu(payload, context=context)
        if not default_result["used"]:
            default_heavy_hold += 1
    elapsed = time.perf_counter() - started
    gating_checks = []
    sample_payload = dict(payloads[0])
    variants = [
        ("wear_not_worn", {**context, "wear_state": "not_worn"}, sample_payload, None),
        ("wear_unconfirmed", {**context, "wear_state": "unconfirmed"}, sample_payload, None),
        ("measurement_stopped", {**context, "measurement_active": False}, sample_payload, None),
        ("connection_offline", {**context, "connection_status": "offline"}, sample_payload, None),
        ("both_feet_missing", {**context, "both_feet_valid": False}, sample_payload, None),
        ("model_version_mismatch", {**context, "model_version": "other-version"}, sample_payload, None),
        ("unit_mismatch", {**context, "sensor_units": {"accel": "g", "gyro": "deg/s"}}, sample_payload, None),
        ("invalid_feature_window", context, {**sample_payload, "valid": False, "values": None}, None),
    ]
    for name, ctx, payload, threshold in variants:
        result = runner.predict_imu(payload, context=ctx, confidence_threshold=threshold)
        gating_checks.append({"case": name, "used": result["used"], "label": result["label"], "prediction_status": result["prediction_status"], "hold_reason": result["hold_reason"]})
    low_conf_idx = None
    for idx, payload in enumerate(payloads):
        if payload["values"] is None:
            continue
        result = runner.predict_imu(payload, context=context)
        if result["prediction_status"] == "hold" and result["hold_reason"] == "low_confidence":
            low_conf_idx = idx
            break
    if low_conf_idx is not None:
        result = runner.predict_imu(payloads[low_conf_idx], context=context)
        gating_checks.append({"case": "low_confidence_default_threshold", "used": result["used"], "label": result["label"], "prediction_status": result["prediction_status"], "hold_reason": result["hold_reason"], "probabilities": result["probabilities"]})
    return {
        "model_path": str(MODEL_JSON.relative_to(ROOT)),
        "loader_status": runner.status,
        "contract_version": runner.contract_version,
        "tested_windows": len(payloads),
        "raw_label_match_count": raw_matches,
        "raw_label_match_all": raw_matches == len(payloads),
        "default_threshold_hold_count": default_heavy_hold,
        "default_threshold_hold_rate": default_heavy_hold / max(1, len(payloads)),
        "two_predictions_ms_per_window_total": elapsed / max(1, len(payloads)) * 1000.0,
        "gating_checks": gating_checks,
    }


def run_dl_local() -> dict:
    windows = np.load(PROCESSED_DL / "test_windows.npy")[:100]
    labels = np.load(PROCESSED_DL / "test_labels.npy")[:100]
    metadata = json.loads((PROCESSED_DL / "dl_dataset_metadata.json").read_text(encoding="utf-8"))
    import onnxruntime as ort

    results = {}
    for name in ("cnn1d", "cnn_lstm"):
        state_dict_path = ROOT / "ml" / "models" / "dl" / f"{name}_state_dict.pt"
        onnx_path = ROOT / "ml" / "models" / "dl" / f"{name}.onnx"
        model = build_model(name, metadata["normalization"])
        model.load_state_dict(torch.load(state_dict_path, map_location="cpu", weights_only=True))
        model.eval()
        input_tensor = torch.from_numpy(windows.astype(np.float32))
        timings = []
        outputs = []
        with torch.no_grad():
            for i in range(len(windows)):
                started = time.perf_counter()
                logits = model(input_tensor[i : i + 1])
                timings.append((time.perf_counter() - started) * 1000.0)
                outputs.append(logits.numpy())
        torch_logits = np.concatenate(outputs, axis=0)
        session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        onnx_outputs = []
        onnx_timings = []
        for i in range(len(windows)):
            started = time.perf_counter()
            output = session.run(None, {"input": windows[i : i + 1].astype(np.float32)})[0]
            onnx_timings.append((time.perf_counter() - started) * 1000.0)
            onnx_outputs.append(output)
        onnx_logits = np.concatenate(onnx_outputs, axis=0)
        torch_labels = torch_logits.argmax(axis=1)
        onnx_labels = onnx_logits.argmax(axis=1)
        diff = np.abs(torch_logits - onnx_logits)
        results[name] = {
            "state_dict_path": str(state_dict_path.relative_to(ROOT)),
            "onnx_path": str(onnx_path.relative_to(ROOT)),
            "tested_windows": int(len(windows)),
            "label_match_all": bool(np.array_equal(torch_labels, onnx_labels)),
            "max_abs_logit_diff": float(diff.max()),
            "torch_cpu_single_window_ms_mean": float(np.mean(timings)),
            "onnx_cpu_single_window_ms_mean": float(np.mean(onnx_timings)),
            "accuracy_vs_labels": float(np.mean(onnx_labels == labels)),
        }
    return results


def main() -> None:
    payload = {
        "ml_imu_v1": run_ml_local(),
        "dl_models": run_dl_local(),
    }
    (EVAL_DIR / "local_inference_test.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

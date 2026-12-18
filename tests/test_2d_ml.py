from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import torch

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from app.imu_preprocess import mpu6050_to_common, preprocess_imu_stream
from app.ml_model import ModelRunner
from ml.training.dl_models import build_model

ROOT = Path(__file__).resolve().parents[1]
MODEL_JSON = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"


def synthetic_window() -> tuple[np.ndarray, np.ndarray]:
    fs = IMU_TARGET_FS_HZ
    t = np.arange(IMU_WINDOW_SAMPLES) / fs
    accel = np.column_stack([np.sin(2 * np.pi * 1.0 * t) * 2.0, np.cos(2 * np.pi * 1.0 * t), 9.8 + np.sin(2 * np.pi * 1.0 * t)])
    gyro = np.column_stack([np.sin(2 * np.pi * 1.0 * t) * 2.0, np.cos(2 * np.pi * 1.0 * t) * 1.5, np.sin(2 * np.pi * 2.0 * t) * 0.5])
    return accel, gyro


def feature_payload(model: ModelRunner) -> dict:
    accel, gyro = synthetic_window()
    features = extract_imu_features(accel, gyro, accel, gyro)
    return {
        "contract_version": IMU_CONTRACT_VERSION,
        "valid": features["valid"],
        "values": None if features["values"] is None else {name: float(features["values"][name]) for name in model.imu_feature_names},
        "sample_rate_hz": features["sample_rate_hz"],
        "window_samples": features["window_samples"],
        "window_seconds": features["window_seconds"],
        "units": features["units"],
    }


def test_imu_feature_extraction_valid_and_no_zero_fill_for_missing():
    accel, gyro = synthetic_window()
    result = extract_imu_features(accel, gyro, accel, gyro)
    assert result["valid"] is True
    assert result["contract_version"] == IMU_CONTRACT_VERSION
    assert result["window_samples"] == 100
    assert result["window_seconds"] == pytest.approx(2.0)
    assert result["sample_rate_hz"] == 50
    assert result["values"] is not None and len(result["values"]) == 49
    assert all(np.isfinite(list(result["values"].values())))

    missing = extract_imu_features(accel[:90], gyro, accel, gyro)
    assert missing["valid"] is False and missing["values"] is None
    assert any("샘플 수 불일치" in r for r in missing["reasons"])

    zeros = np.zeros((100, 3))
    undefined = extract_imu_features(zeros, zeros, zeros, zeros)
    assert undefined["valid"] is False and undefined["values"] is None
    assert any("0으로 채우지 않음" in r for r in undefined["reasons"])


def test_preprocessing_resample_and_unit_conversion():
    fs = 80
    t = np.arange(160) / fs
    accel = np.column_stack([np.sin(2 * np.pi * 1.0 * t), np.zeros(160), 9.8 + np.sin(2 * np.pi * 1.0 * t)])
    gyro = np.column_stack([np.zeros(160), np.sin(2 * np.pi * 1.0 * t), np.zeros(160)])
    accel_50, gyro_50 = preprocess_imu_stream(accel, gyro, source_fs=80, target_fs=50)
    assert accel_50.shape == (100, 3)
    assert gyro_50.shape == (100, 3)
    assert np.isfinite(accel_50).all() and np.isfinite(gyro_50).all()
    accel_common, gyro_common = mpu6050_to_common(np.array([[1.0, 0.0, 0.0]]), np.array([[180.0, 0.0, 0.0]]))
    assert accel_common[0, 0] == pytest.approx(9.80665)
    assert gyro_common[0, 0] == pytest.approx(np.pi)


def test_imu_model_loader_contract_gating_and_reload():
    assert MODEL_JSON.is_file()
    model = ModelRunner(str(MODEL_JSON))
    assert model.status == "connected"
    assert model.contract_version == IMU_CONTRACT_VERSION
    assert model.model_version == "simul-imu-lr-v1.0.0"
    assert len(model.imu_feature_names) == 36
    payload = feature_payload(model)
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    prediction = model.predict_imu(payload, context=context)
    assert prediction["used"] is True
    assert prediction["prediction_status"] == "predicted"
    assert prediction["label"] in ("standing", "walking")
    assert set(prediction["probabilities"]) == {"standing", "walking"}
    assert sum(prediction["probabilities"].values()) == pytest.approx(1.0, abs=1e-3)

    reloaded = ModelRunner(str(MODEL_JSON))
    assert reloaded.predict_imu(payload, context=context)["label"] == prediction["label"]

    checks = [
        ("wear_not_confirmed", {**context, "wear_state": "not_worn"}, payload, None),
        ("measurement_stopped", {**context, "measurement_active": False}, payload, None),
        ("connection_not_connected", {**context, "connection_status": "offline"}, payload, None),
        ("sensor_missing", {**context, "both_feet_valid": False}, payload, None),
        ("model_version_mismatch", {**context, "model_version": "other"}, payload, None),
        ("unit_mismatch", {**context, "sensor_units": {"accel": "g", "gyro": "deg/s"}}, payload, None),
    ]
    for reason, ctx, pld, threshold in checks:
        result = model.predict_imu(pld, context=ctx, confidence_threshold=threshold)
        assert result["used"] is False
        assert result["label"] is None
        assert result["hold_reason"] == reason
    low = model.predict_imu(payload, context=context, confidence_threshold=1.01)
    assert low["used"] is False and low["hold_reason"] == "low_confidence"


def test_ml_loader_prediction_matches_saved_verification():
    verification = json.loads((ROOT / "ml" / "evaluation" / "loader_verification.json").read_text(encoding="utf-8"))
    assert verification["loader_status"] == "connected"
    assert verification["label_match_all"] is True
    assert verification["test_windows"] == 4725
    assert verification["default_threshold_hold_count"] == 6
    assert verification["max_abs_probability_diff"] < 1e-4
    metadata = json.loads((ROOT / "ml" / "models" / "model_metadata.json").read_text(encoding="utf-8"))
    assert metadata["feature_count"] == 36
    assert metadata["training_data"]["license"] == "CC-BY-SA-4.0"
    assert metadata["training_data"]["split"]["seed"] == 42


def test_dl_artifacts_onnx_and_local_inference():
    dl_meta = json.loads((ROOT / "ml" / "data" / "processed" / "dl" / "dl_dataset_metadata.json").read_text(encoding="utf-8"))
    windows = np.load(ROOT / "ml" / "data" / "processed" / "dl" / "test_windows.npy")[:2]
    import onnxruntime as ort

    for name in ("cnn1d", "cnn_lstm"):
        state_path = ROOT / "ml" / "models" / "dl" / f"{name}_state_dict.pt"
        onnx_path = ROOT / "ml" / "models" / "dl" / f"{name}.onnx"
        assert state_path.is_file() and onnx_path.is_file()
        model = build_model(name, dl_meta["normalization"])
        model.load_state_dict(torch.load(state_path, map_location="cpu", weights_only=True))
        model.eval()
        with torch.no_grad():
            torch_logits = model(torch.from_numpy(windows.astype(np.float32))).numpy()
        session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        onnx_logits = session.run(None, {"input": windows.astype(np.float32)})[0]
        assert np.array_equal(torch_logits.argmax(axis=1), onnx_logits.argmax(axis=1))
        assert np.max(np.abs(torch_logits - onnx_logits)) < 1e-4
    verification = json.loads((ROOT / "ml" / "evaluation" / "dl" / "dl_onnx_verification.json").read_text(encoding="utf-8"))
    assert all(verification[name]["status"] == "verified" and verification[name]["label_match_all"] for name in ("cnn1d", "cnn_lstm"))
    local = json.loads((ROOT / "ml" / "evaluation" / "local_inference_test.json").read_text(encoding="utf-8"))
    assert local["ml_imu_v1"]["raw_label_match_all"] is True
    assert all(not check["used"] for check in local["ml_imu_v1"]["gating_checks"])
    assert local["dl_models"]["cnn1d"]["label_match_all"] and local["dl_models"]["cnn_lstm"]["label_match_all"]

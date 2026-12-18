from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.ndimage import map_coordinates

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from app.ml_model import ModelRunner
from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
DL_DATA = PROCESSED / "dl"
MODEL_JSON = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"
DL_ONNX = ROOT / "ml" / "models" / "dl" / "cnn_lstm.onnx"
OUT = ROOT / "ml" / "experiments" / "robustness"
BASE_SEED = 20261218


def rotation_matrix(angle_deg: float):
    a = np.deg2rad(angle_deg)
    rx = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    ry = np.array([[np.cos(0.5 * a), 0, np.sin(0.5 * a)], [0, 1, 0], [-np.sin(0.5 * a), 0, np.cos(0.5 * a)]])
    rz = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    return rz @ ry @ rx


def apply_rotation(X: np.ndarray, angle_deg: float) -> np.ndarray:
    out = X.copy()
    R_left = rotation_matrix(angle_deg)
    R_right = rotation_matrix(-angle_deg)
    for side, sl, R in (("left", slice(0, 6), R_left), ("right", slice(6, 12), R_right)):
        acc = out[:, sl.start : sl.start + 3, :]
        gyr = out[:, sl.start + 3 : sl.start + 6, :]
        out[:, sl.start : sl.start + 3, :] = np.einsum("ij,njt->nit", R, acc).astype(np.float32)
        out[:, sl.start + 3 : sl.start + 6, :] = np.einsum("ij,njt->nit", R, gyr).astype(np.float32)
    return out


def time_scale(X: np.ndarray, factor: float) -> np.ndarray:
    length = X.shape[2]
    t = np.arange(length, dtype=float)
    src = np.clip(t * factor, 0, length - 1)
    idx0 = np.floor(src).astype(int)
    idx1 = np.minimum(idx0 + 1, length - 1)
    w = (src - idx0)[None, None, :]
    return (X[:, :, idx0] * (1.0 - w) + X[:, :, idx1] * w).astype(np.float32)


def add_timestamp_jitter(X: np.ndarray, jitter_ms: float, rng: np.random.Generator) -> np.ndarray:
    sigma_samples = (jitter_ms / 1000.0) * IMU_TARGET_FS_HZ
    t = np.arange(X.shape[2], dtype=float)
    out = np.empty_like(X)
    for i in range(X.shape[0]):
        tj = t + rng.normal(0, sigma_samples, size=len(t))
        order = np.argsort(tj)
        tj_sorted = tj[order]
        values = X[i][:, order]
        for ch in range(X.shape[1]):
            out[i, ch] = np.interp(t, tj_sorted, values[ch])
    return out


def random_missing_interpolate(X: np.ndarray, fraction: float, rng: np.random.Generator) -> np.ndarray:
    out = X.copy()
    n, c, length = X.shape
    for i in range(n):
        mask = rng.random(length) < fraction
        if not mask.any() or mask.all():
            continue
        idx = np.arange(length)
        good = ~mask
        for ch in range(c):
            out[i, ch, mask] = np.interp(idx[mask], idx[good], X[i, ch, good])
    return out


def sync_shift(X: np.ndarray, shift_samples: int) -> np.ndarray:
    out = X.copy()
    right = X[:, 6:12, :].copy()
    if shift_samples > 0:
        shifted = np.empty_like(right)
        shifted[:, :, shift_samples:] = right[:, :, :-shift_samples]
        shifted[:, :, :shift_samples] = right[:, :, :1]
        out[:, 6:12, :] = shifted
    return out


def make_conditions(X_clean: np.ndarray, channel_std: np.ndarray):
    conditions = []
    for level in (0.01, 0.03, 0.05, 0.10):
        rng = np.random.default_rng(BASE_SEED + 1)
        X = X_clean + (rng.normal(0, 1, size=X_clean.shape) * (level * channel_std)[None, :, None]).astype(np.float32)
        conditions.append({"condition": "gaussian_noise", "level": f"{int(level * 100)}pct_channel_std", "param": {"noise_std_fraction_of_train_channel_std": level, "noise_std_per_channel": (level * channel_std).tolist(), "unit": "m/s^2 for accel, rad/s for gyro"}, "X": X})
    for level in (0.05, 0.10, 0.20):
        rng = np.random.default_rng(BASE_SEED + 2)
        bias = rng.normal(0, 1, size=12) * level * channel_std
        X = X_clean + bias[None, :, None].astype(np.float32)
        conditions.append({"condition": "bias", "level": f"{int(level * 100)}pct_channel_std", "param": {"bias_fraction_of_train_channel_std": level, "bias_per_channel": bias.tolist(), "unit": "m/s^2 for accel, rad/s for gyro"}, "X": X})
    for factor in (0.90, 0.95, 1.05, 1.10):
        X = (X_clean * factor).astype(np.float32)
        conditions.append({"condition": "scale", "level": f"x{factor:.2f}", "param": {"scale_factor": factor}, "X": X})
    for angle in (10.0, 20.0, 30.0, 45.0):
        X = apply_rotation(X_clean, angle)
        conditions.append({"condition": "orientation_rotation", "level": f"{int(angle)}deg", "param": {"angle_deg_each_axis": angle, "left_rotation_deg": angle, "right_rotation_deg": -angle, "axes": "z, y(0.5x), x(0.5x)"}, "X": X})
    for factor in (0.90, 0.95, 1.05, 1.10):
        X = time_scale(X_clean, factor)
        conditions.append({"condition": "sampling_frequency_change", "level": f"time_scale_{factor:.2f}", "param": {"time_scale_factor": factor, "simulated_actual_fs_hz": 50.0 * factor}, "X": X})
    for jitter in (2.0, 5.0, 10.0):
        rng = np.random.default_rng(BASE_SEED + 6)
        X = add_timestamp_jitter(X_clean, jitter, rng)
        conditions.append({"condition": "timestamp_jitter", "level": f"sigma_{int(jitter)}ms", "param": {"jitter_sigma_ms": jitter, "method": "perturb sample times, linear interpolate back to nominal 50Hz grid"}, "X": X})
    for frac in (0.02, 0.05, 0.10):
        rng = np.random.default_rng(BASE_SEED + 7)
        X = random_missing_interpolate(X_clean, frac, rng)
        conditions.append({"condition": "missing_values_interpolated", "level": f"{int(frac * 100)}pct", "param": {"missing_fraction_per_window": frac, "method": "random per-sample missing, linear interpolation per channel"}, "X": X})
    for shift in (20, 60, 100):
        samples = int(round(shift / 1000.0 * IMU_TARGET_FS_HZ))
        X = sync_shift(X_clean, samples)
        conditions.append({"condition": "left_right_sync_error", "level": f"{shift}ms", "param": {"right_delay_ms": shift, "right_delay_samples": samples}, "X": X})
    X_missing = X_clean.copy()
    X_missing[:, 6:12, :] = np.nan
    conditions.append({"condition": "one_side_missing", "level": "right_absent", "param": {"missing_side": "right", "method": "right-foot all channels NaN -> should hold"}, "X": X_missing})
    for acc_g, gyro_dps in ((2.0, 250.0), (4.0, 500.0), (8.0, 1000.0)):
        X = X_clean.copy()
        acc_limit = acc_g * 9.80665
        gyro_limit = gyro_dps * np.pi / 180.0
        for sl in (slice(0, 3), slice(6, 9)):
            X[:, sl, :] = np.clip(X[:, sl, :], -acc_limit, acc_limit)
        for sl in (slice(3, 6), slice(9, 12)):
            X[:, sl, :] = np.clip(X[:, sl, :], -gyro_limit, gyro_limit)
        conditions.append({"condition": "temporary_saturation", "level": f"accel_pm{acc_g:g}g_gyro_pm{gyro_dps:g}dps", "param": {"accel_clip_m_s2": acc_limit, "gyro_clip_rad_s": gyro_limit}, "X": X})
    return conditions


def evaluate_lr(runner, X, y, features):
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    preds = []
    holds = 0
    for i in range(len(X)):
        window = X[i]
        if not np.isfinite(window).all():
            preds.append(None)
            holds += 1
            continue
        extracted = extract_imu_features(window[0:3].T, window[3:6].T, window[6:9].T, window[9:12].T)
        if not extracted["valid"]:
            preds.append(None)
            holds += 1
            continue
        payload = {
            "contract_version": IMU_CONTRACT_VERSION,
            "valid": True,
            "values": {name: float(extracted["values"][name]) for name in features},
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "window_seconds": IMU_WINDOW_SECONDS,
            "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
        }
        result = runner.predict_imu(payload, context=context)
        if not result["used"]:
            preds.append(None)
            holds += 1
        else:
            preds.append(1 if result["label"] == "walking" else 0)
    return preds, holds


def evaluate_dl(onnx_path: Path, X, y, threshold=0.70):
    import onnxruntime as ort
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    preds = [None] * len(X)
    valid_idx = np.where(np.isfinite(X).reshape(len(X), -1).all(axis=1))[0]
    holds = len(X) - len(valid_idx)
    if len(valid_idx):
        logits = []
        for start in range(0, len(valid_idx), 256):
            idx = valid_idx[start : start + 256]
            logits.append(session.run(None, {"input": X[idx].astype(np.float32)})[0])
        logits = np.concatenate(logits, axis=0)
        shifted = logits - logits.max(axis=1, keepdims=True)
        probs = np.exp(shifted) / np.exp(shifted).sum(axis=1, keepdims=True)
        conf = probs.max(axis=1)
        labels = probs.argmax(axis=1)
        for idx, label, confidence in zip(valid_idx, labels, conf):
            if confidence < threshold:
                preds[int(idx)] = None
                holds += 1
            else:
                preds[int(idx)] = int(label)
    return preds, holds


def summarize(preds, holds, y, clean_macro):
    mask = np.array([p is not None for p in preds])
    if mask.sum() == 0:
        return {"classified": 0, "hold_count": int(holds), "hold_rate": float(holds / len(y)), "accuracy_covered": None, "balanced_accuracy_covered": None, "macro_f1_covered": None, "error_rate_covered": None, "error_rate_all_hold_as_wrong": 1.0, "degradation_pct_macro_f1": None}
    y_true = y[mask]
    y_pred = np.array([preds[i] for i in range(len(preds)) if mask[i]], dtype=int)
    m = metrics_from_predictions(y_true, y_pred) if len(np.unique(y_true)) == 2 else None
    err_all = int(np.sum((y_pred != y_true)) + holds)
    macro = m["macro_f1"] if m else None
    return {
        "classified": int(mask.sum()),
        "hold_count": int(holds),
        "hold_rate": float(holds / len(y)),
        "accuracy_covered": float(m["accuracy"]) if m else float(np.mean(y_true == y_pred)),
        "balanced_accuracy_covered": float(m["balanced_accuracy"]) if m else None,
        "macro_f1_covered": float(macro) if macro is not None else None,
        "error_rate_covered": float(1.0 - np.mean(y_true == y_pred)),
        "error_rate_all_hold_as_wrong": float(err_all / len(y)),
        "degradation_pct_macro_f1": float((clean_macro - macro) / clean_macro * 100.0) if (clean_macro and macro is not None) else None,
        "false_positives": int(m["confusion_matrix"]["fp"]) if m else None,
        "false_negatives": int(m["confusion_matrix"]["fn"]) if m else None,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    X_clean = np.load(DL_DATA / "test_windows.npy")
    y = np.load(DL_DATA / "test_labels.npy")
    dl_meta = json.loads((DL_DATA / "dl_dataset_metadata.json").read_text(encoding="utf-8"))
    channel_std = np.array(dl_meta["normalization"]["std"], dtype=np.float64)
    runner = ModelRunner(str(MODEL_JSON))
    features = runner.imu_feature_names
    clean_lr_preds, clean_lr_holds = evaluate_lr(runner, X_clean, y, features)
    clean_lr_summary = summarize(clean_lr_preds, clean_lr_holds, y, None)
    clean_lr_macro = clean_lr_summary["macro_f1_covered"]
    clean_dl_preds, clean_dl_holds = evaluate_dl(DL_ONNX, X_clean, y)
    clean_dl_summary = summarize(clean_dl_preds, clean_dl_holds, y, None)
    clean_dl_macro = clean_dl_summary["macro_f1_covered"]
    rows = []
    for idx, cond in enumerate(make_conditions(X_clean, channel_std)):
        Xc = cond["X"]
        lr_preds, lr_holds = evaluate_lr(runner, Xc, y, features)
        lr_sum = summarize(lr_preds, lr_holds, y, clean_lr_macro)
        dl_preds, dl_holds = evaluate_dl(DL_ONNX, Xc, y)
        dl_sum = summarize(dl_preds, dl_holds, y, clean_dl_macro)
        for model_name, summary in (("logistic_regression", lr_sum), ("cnn_lstm_onnx", dl_sum)):
            rows.append({"model": model_name, "condition": cond["condition"], "level": cond["level"], "parameter": json.dumps(cond["param"], ensure_ascii=False), "n_windows": int(len(y)), **summary})
        print("done", idx + 1, cond["condition"], cond["level"], "lr_macro", lr_sum["macro_f1_covered"], "lr_hold", round(lr_sum["hold_rate"], 4), flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "robustness_results.csv", index=False)
    payload = {
        "method": "원본 2D test 50Hz 12채널 시계열(test_windows.npy, 4,725윈도우)을 보존하고 조건별 별도 복사본에 원시 시계열 변형을 적용한 뒤 동일 특징 추출/모델에 입력. 특징 추출 이후 변형 없음.",
        "stress_test_note": "모든 노이즈/편향/스케일/방향/주파수/지터/누락/포화 조건은 실물 MPU-6050 측정이 아닌 가상 스트레스 테스트 조건이며 실제 센서 성능으로 간주하지 않음.",
        "clean_baseline": {"logistic_regression": clean_lr_summary, "cnn_lstm_onnx": clean_dl_summary},
        "n_test_windows": int(len(y)),
        "elapsed_seconds": round(time.time() - started, 2),
        "seed": BASE_SEED,
        "results": rows,
    }
    (OUT / "robustness_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"clean_lr": clean_lr_summary, "clean_dl": clean_dl_summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

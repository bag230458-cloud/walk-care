from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.ml_model import ModelRunner
from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
OUT = ROOT / "ml" / "experiments" / "generalization"
MODEL = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"


def load_probs(runner, split):
    frame = pd.read_csv(PROCESSED / f"{split}_features.csv")
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    y = frame["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
    probs = []
    for _, row in frame.iterrows():
        payload = {
            "contract_version": IMU_CONTRACT_VERSION,
            "valid": True,
            "values": {name: float(row[name]) for name in runner.imu_feature_names},
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "window_seconds": IMU_WINDOW_SECONDS,
            "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
        }
        res = runner.predict_imu(payload, context=context)
        probs.append(res["probabilities"]["walking"] if res["probabilities"] else 0.5)
    return y, np.asarray(probs, dtype=float)


def calibration_stats(y, p, n_bins=10):
    pred = (p >= 0.5).astype(int)
    confidence = np.maximum(p, 1.0 - p)
    correct = (pred == y).astype(float)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    rows = []
    ece = 0.0
    mce = 0.0
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (p >= lo) & (p < hi if i < n_bins - 1 else p <= hi)
        if mask.sum() == 0:
            rows.append({"bin_low": float(lo), "bin_high": float(hi), "count": 0, "mean_pred_prob": None, "fraction_positive": None, "gap": None, "mean_confidence": None, "empirical_accuracy": None, "confidence_gap": None})
            continue
        count = int(mask.sum())
        mean_p = float(p[mask].mean())
        frac_pos = float(y[mask].mean())
        mean_conf = float(confidence[mask].mean())
        emp_acc = float(correct[mask].mean())
        gap = abs(mean_p - frac_pos)
        conf_gap = abs(mean_conf - emp_acc)
        ece += count / len(y) * gap
        mce = max(mce, gap)
        rows.append({"bin_low": float(lo), "bin_high": float(hi), "count": count, "mean_pred_prob": mean_p, "fraction_positive": frac_pos, "gap": gap, "mean_confidence": mean_conf, "empirical_accuracy": emp_acc, "confidence_gap": conf_gap})
    conf_bins = []
    ece_conf = 0.0
    for i in range(n_bins):
        lo, hi = 0.5 + 0.05 * i, 0.5 + 0.05 * (i + 1)
        mask = (confidence >= lo) & (confidence < hi if i < n_bins - 1 else confidence <= hi)
        if mask.sum() == 0:
            conf_bins.append({"conf_low": lo, "conf_high": hi, "count": 0, "mean_confidence": None, "empirical_accuracy": None, "gap": None})
            continue
        count = int(mask.sum())
        mc = float(confidence[mask].mean())
        ea = float(correct[mask].mean())
        gap = abs(mc - ea)
        ece_conf += count / len(y) * gap
        conf_bins.append({"conf_low": lo, "conf_high": hi, "count": count, "mean_confidence": mc, "empirical_accuracy": ea, "gap": gap})
    brier = float(np.mean((p - y) ** 2))
    eps = 1e-15
    logloss = float(-np.mean(y * np.log(np.clip(p, eps, 1 - eps)) + (1 - y) * np.log(np.clip(1 - p, eps, 1 - eps))))
    return {
        "n": int(len(y)),
        "brier_score": brier,
        "log_loss": logloss,
        "ece_positive_prob_10bin": float(ece),
        "mce_positive_prob_10bin": float(mce),
        "ece_confidence_10bin": float(ece_conf),
        "reliability_positive_bins": rows,
        "confidence_bins": conf_bins,
    }


def threshold_sweep(y, p, thresholds):
    rows = []
    for thr in thresholds:
        confidence = np.maximum(p, 1.0 - p)
        covered = confidence >= thr
        pred = (p >= 0.5).astype(int)
        n_cov = int(covered.sum())
        if n_cov == 0:
            rows.append({"threshold": thr, "coverage": 0.0, "classified": 0, "hold_rate": 1.0, "accuracy_covered": None, "macro_f1_covered": None, "error_rate_covered": None})
            continue
        m = metrics_from_predictions(y[covered], pred[covered]) if len(np.unique(y[covered])) == 2 else None
        rows.append({
            "threshold": thr,
            "coverage": n_cov / len(y),
            "classified": n_cov,
            "hold_rate": 1.0 - n_cov / len(y),
            "accuracy_covered": float(np.mean(y[covered] == pred[covered])),
            "macro_f1_covered": m["macro_f1"] if m else None,
            "balanced_accuracy_covered": m["balanced_accuracy"] if m else None,
            "error_rate_covered": float(1.0 - np.mean(y[covered] == pred[covered])),
        })
    return rows


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    runner = ModelRunner(str(MODEL))
    y_val, p_val = load_probs(runner, "validation")
    y_test, p_test = load_probs(runner, "test")
    val_stats = calibration_stats(y_val, p_val)
    test_stats = calibration_stats(y_test, p_test)
    thresholds = [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95]
    val_sweep = threshold_sweep(y_val, p_val, thresholds)
    test_sweep = threshold_sweep(y_test, p_test, thresholds)
    best_val = max(val_sweep, key=lambda r: ((r["macro_f1_covered"] if r["macro_f1_covered"] is not None else -1), r["coverage"]))
    current_val = next(r for r in val_sweep if abs(r["threshold"] - 0.70) < 1e-9)
    current_test = next(r for r in test_sweep if abs(r["threshold"] - 0.70) < 1e-9)
    payload = {
        "model": str(MODEL.relative_to(ROOT)),
        "note": "확률은 JSON 로더의 4자리 반올림 확률 기준. 임계값 비교는 검증 데이터에서만 수행하고 테스트는 보고용. 기존 2D 모델/임계값은 수정하지 않음.",
        "validation_calibration": val_stats,
        "test_calibration": test_stats,
        "validation_threshold_sweep": val_sweep,
        "test_threshold_sweep": test_sweep,
        "current_threshold_0_70": {"validation": current_val, "test": current_test},
        "best_validation_threshold": best_val,
        "recommendation": "현재 0.70은 검증/테스트 모두 보류율이 낮고 정확도가 유지되는지 확인 후 유지 또는 조정 권고",
    }
    (OUT / "calibration_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(val_stats["reliability_positive_bins"]).to_csv(OUT / "calibration_reliability_validation.csv", index=False)
    pd.DataFrame(test_stats["reliability_positive_bins"]).to_csv(OUT / "calibration_reliability_test.csv", index=False)
    pd.DataFrame(val_sweep).to_csv(OUT / "calibration_threshold_validation.csv", index=False)
    pd.DataFrame(test_sweep).to_csv(OUT / "calibration_threshold_test.csv", index=False)
    print(json.dumps({"val": {k: val_stats[k] for k in ("brier_score", "log_loss", "ece_positive_prob_10bin", "ece_confidence_10bin", "mce_positive_prob_10bin")}, "test": {k: test_stats[k] for k in ("brier_score", "log_loss", "ece_positive_prob_10bin", "ece_confidence_10bin", "mce_positive_prob_10bin")}, "current_0_70": payload["current_threshold_0_70"], "best_val": best_val}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

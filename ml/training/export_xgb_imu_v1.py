from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from xgboost import XGBClassifier

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROCESSED = ROOT / "ml" / "data" / "processed"
EVAL = ROOT / "ml" / "evaluation"
MODEL_DIR = ROOT / "ml" / "models"
SEED = 42


def main() -> None:
    meta = json.loads((PROCESSED / "dataset_metadata.json").read_text(encoding="utf-8"))
    features = meta["feature_names"]
    frame = pd.read_csv(PROCESSED / "train_features.csv")
    X = frame[features].to_numpy(dtype=np.float64)
    y = frame["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
    entries = json.loads((EVAL / "model_comparison.json").read_text(encoding="utf-8"))
    entry = next(e for e in entries if e["name"] == "xgboost")
    p = entry["params"]
    model = XGBClassifier(
        n_estimators=p["n_estimators"],
        max_depth=p["max_depth"],
        learning_rate=p["learning_rate"],
        subsample=0.8,
        colsample_bytree=0.8,
        scale_pos_weight=p["scale_pos_weight"],
        eval_metric="logloss",
        tree_method="hist",
        n_jobs=4,
        random_state=SEED,
    )
    model.fit(X, y)
    model_path = MODEL_DIR / "xgb_imu_v1.json"
    model.save_model(str(model_path))
    reloaded = XGBClassifier()
    reloaded.load_model(str(model_path))
    val = pd.read_csv(PROCESSED / "validation_features.csv")
    pred_a = model.predict_proba(val[features].to_numpy(dtype=np.float64))[:, 1]
    pred_b = reloaded.predict_proba(val[features].to_numpy(dtype=np.float64))[:, 1]
    max_diff = float(np.max(np.abs(pred_a - pred_b)))
    metadata = {
        "model_file": str(model_path.relative_to(ROOT)),
        "model_version": "simul-imu-xgb-v1.0.0",
        "model_type": "xgboost",
        "contract_version": "imu-features-v1",
        "feature_names": features,
        "feature_count": len(features),
        "classes": ["standing", "walking"],
        "classes_ko": {"standing": "서 있기", "walking": "걷기"},
        "input": {
            "sample_rate_hz": 50,
            "window_samples": 100,
            "window_seconds": 2.0,
            "accel_unit": "m/s^2",
            "gyro_unit": "rad/s",
            "accel_includes_gravity": True,
        },
        "confidence_threshold": 0.70,
        "hyperparameters": p,
        "training": {
            "split": "2D train participants only (22명, seed 42)",
            "source": "SIMUL CC-BY-SA-4.0 commit ee7eb4e89bf33a17cafb4268207b802773427493",
            "reproduction": ".venv/bin/python ml/training/export_xgb_imu_v1.py",
        },
        "validation_reference": {"macro_f1": entry["validation"]["macro_f1"], "accuracy": entry["validation"]["accuracy"], "balanced_accuracy": entry["validation"]["balanced_accuracy"]},
        "test_reference_2d": {"macro_f1": entry["test"]["macro_f1"], "accuracy": entry["test"]["accuracy"], "balanced_accuracy": entry["test"]["balanced_accuracy"]},
        "reload_verification": {"max_abs_probability_diff": max_diff, "label_match_all": bool(np.array_equal((pred_a >= 0.5).astype(int), (pred_b >= 0.5).astype(int)))},
    }
    (MODEL_DIR / "xgb_imu_v1_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"model_file": metadata["model_file"], "size_bytes": model_path.stat().st_size, "reload_verification": metadata["reload_verification"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

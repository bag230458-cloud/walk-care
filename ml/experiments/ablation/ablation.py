from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
EVAL = ROOT / "ml" / "evaluation"
OUT = ROOT / "ml" / "experiments" / "ablation"
SEED = 42


def make_lr():
    return Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=1.0, max_iter=3000, solver="lbfgs", random_state=SEED))])


def evaluate_lr(name: str, features: list[str], frames: dict) -> dict:
    Xtr = frames["train"][features].to_numpy(dtype=np.float64)
    ytr = frames["train"]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
    Xva = frames["validation"][features].to_numpy(dtype=np.float64)
    yva = frames["validation"]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
    Xte = frames["test"][features].to_numpy(dtype=np.float64)
    yte = frames["test"]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
    model = make_lr()
    model.fit(Xtr, ytr)
    pred_va = model.predict(Xva)
    pred_te = model.predict(Xte)
    m_va = metrics_from_predictions(yva, pred_va)
    m_te = metrics_from_predictions(yte, pred_te)
    model.predict(Xte[:50])
    started = time.perf_counter()
    repeats = 3
    for _ in range(repeats):
        model.predict(Xte)
    latency = (time.perf_counter() - started) / (len(Xte) * repeats) * 1000.0
    tmp = OUT / "_tmp_size.joblib"
    joblib.dump(model, tmp, compress=0)
    size = tmp.stat().st_size
    tmp.unlink(missing_ok=True)
    return {
        "condition": name,
        "feature_count": len(features),
        "feature_names": features,
        "val_accuracy": m_va["accuracy"],
        "val_balanced_accuracy": m_va["balanced_accuracy"],
        "val_macro_f1": m_va["macro_f1"],
        "test_accuracy": m_te["accuracy"],
        "test_balanced_accuracy": m_te["balanced_accuracy"],
        "test_macro_f1": m_te["macro_f1"],
        "test_walking_precision": m_te["walking_precision"],
        "test_walking_recall": m_te["walking_recall"],
        "test_walking_f1": m_te["walking_f1"],
        "test_standing_f1": m_te["standing_f1"],
        "test_false_positives": m_te["confusion_matrix"]["fp"],
        "test_false_negatives": m_te["confusion_matrix"]["fn"],
        "inference_ms_per_window": latency,
        "serialized_size_bytes": int(size),
    }


def threshold_baseline(frames: dict, feature: str) -> dict:
    Xtr = frames["train"][feature].to_numpy(dtype=np.float64)
    ytr = frames["train"]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
    candidates = np.unique(np.quantile(Xtr, np.linspace(0, 1, 401)))
    best = None
    for threshold in candidates:
        pred = (Xtr >= threshold).astype(int)
        m = metrics_from_predictions(ytr, pred)
        key = (m["balanced_accuracy"], m["macro_f1"], m["accuracy"])
        if best is None or key > best["key"]:
            best = {"key": key, "threshold": float(threshold)}
    threshold = best["threshold"]
    result = {"condition": "single_feature_gyro_mag_mean_left_threshold", "feature_count": 1, "feature_names": [feature], "threshold": threshold, "threshold_selection": "train only, maximize balanced accuracy over 401 quantiles"}
    for split_name in ("validation", "test"):
        X = frames[split_name][feature].to_numpy(dtype=np.float64)
        y = frames[split_name]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
        pred = (X >= threshold).astype(int)
        m = metrics_from_predictions(y, pred)
        result[f"{split_name}_accuracy"] = m["accuracy"]
        result[f"{split_name}_balanced_accuracy"] = m["balanced_accuracy"]
        result[f"{split_name}_macro_f1"] = m["macro_f1"]
        result[f"{split_name}_walking_precision"] = m["walking_precision"]
        result[f"{split_name}_walking_recall"] = m["walking_recall"]
        result[f"{split_name}_walking_f1"] = m["walking_f1"]
        result[f"{split_name}_standing_f1"] = m["standing_f1"]
        result[f"{split_name}_false_positives"] = m["confusion_matrix"]["fp"]
        result[f"{split_name}_false_negatives"] = m["confusion_matrix"]["fn"]
    result["test_false_positives"] = result["test_false_positives"]
    result["test_false_negatives"] = result["test_false_negatives"]
    result["inference_ms_per_window"] = 0.0
    result["serialized_size_bytes"] = 0
    return result


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    meta = json.loads((PROCESSED / "dataset_metadata.json").read_text(encoding="utf-8"))
    all_features = meta["feature_names"]
    frames = {s: pd.read_csv(PROCESSED / f"{s}_features.csv") for s in ("train", "validation", "test")}
    selected = json.loads((ROOT / "ml" / "models" / "preprocessor.json").read_text(encoding="utf-8"))["feature_names"]
    importance = pd.read_csv(EVAL / "feature_importance.csv").sort_values("permutation_importance_mean", ascending=False)
    ranking = importance["feature"].tolist()
    accel_features = [f for f in all_features if ("acc_mag" in f or "jerk_mag" in f or f in ("lr_accel_mean_abs_diff", "lr_accel_corr"))]
    gyro_features = [f for f in all_features if ("gyro_mag" in f or "rotation_change" in f or "autocorr" in f or "dominant_freq" in f or f in ("peak_count_left", "peak_count_right", "peak_rate_total_hz", "lr_gyro_mean_abs_diff", "lr_gyro_corr"))]
    left_features = [f for f in all_features if "_left" in f]
    right_features = [f for f in all_features if "_right" in f]
    basic_tokens = ("_mean", "_std", "_min", "_max", "_rms", "_variance", "_energy")
    basic_features = [f for f in all_features if any(tok in f for tok in basic_tokens) and "rotation_change" not in f and "jerk" not in f]
    no_freq_autocorr = [f for f in all_features if "dominant_freq" not in f and "autocorr" not in f]
    conditions = {
        "accel_only": accel_features,
        "gyro_only": gyro_features,
        "left_only": left_features,
        "right_only": right_features,
        "accel_gyro_all": all_features,
        "basic_stats_only": basic_features,
        "without_freq_autocorr": no_freq_autocorr,
        "all_49": all_features,
        "selected_36": selected,
        "top_5_importance": ranking[:5],
        "top_10_importance": ranking[:10],
        "top_20_importance": ranking[:20],
    }
    rows = []
    for name, feats in conditions.items():
        if not feats:
            continue
        rows.append(evaluate_lr(name, feats, frames))
        print("done", name, len(feats), flush=True)
    rows.append(threshold_baseline(frames, "gyro_mag_mean_left"))
    df = pd.DataFrame(rows)
    df.drop(columns=["feature_names"]).to_csv(OUT / "ablation_results.csv", index=False)
    payload = {
        "method": "동일 train/validation/test 참여자 분할, 동일 StandardScaler+LogisticRegression(alpha=1.0)로 특징 부분집합별 재학습. 테스트는 모델 선택에 미사용.",
        "feature_set_definitions": {k: v for k, v in conditions.items()},
        "importance_ranking_source": "ml/evaluation/feature_importance.csv permutation importance (2D validation)",
        "results": rows,
        "seed": SEED,
    }
    (OUT / "ablation_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(df[["condition", "feature_count", "val_macro_f1", "test_accuracy", "test_balanced_accuracy", "test_macro_f1", "inference_ms_per_window", "serialized_size_bytes"]].to_string(index=False))


if __name__ == "__main__":
    main()

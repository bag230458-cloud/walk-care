from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier
from lightgbm import LGBMClassifier

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
EVAL = ROOT / "ml" / "evaluation"
OUT = ROOT / "ml" / "experiments" / "generalization"
SEED = 42


def load_data():
    meta = json.loads((PROCESSED / "dataset_metadata.json").read_text(encoding="utf-8"))
    features = meta["feature_names"]
    out = {}
    for name in ("train", "validation", "test"):
        frame = pd.read_csv(PROCESSED / f"{name}_features.csv")
        out[name] = {
            "frame": frame,
            "X": frame[features].to_numpy(dtype=np.float64),
            "y": frame["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64),
            "features": features,
        }
    return out


def build_ml_model(entry: dict):
    params = entry["params"]
    if entry["name"] == "logistic_regression_selected":
        return Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=params["alpha"], class_weight=params["class_weight"], max_iter=3000, solver="lbfgs", random_state=SEED))])
    if entry["name"] == "random_forest":
        return RandomForestClassifier(n_estimators=params["n_estimators"], max_depth=params["max_depth"], min_samples_leaf=params["min_samples_leaf"], class_weight=params["class_weight"], random_state=SEED, n_jobs=-1)
    if entry["name"] == "gradient_boosting":
        return HistGradientBoostingClassifier(learning_rate=params["learning_rate"], max_iter=params["max_iter"], max_leaf_nodes=params["max_leaf_nodes"], l2_regularization=1.0, class_weight=params["class_weight"], random_state=SEED)
    if entry["name"] == "xgboost":
        return XGBClassifier(n_estimators=params["n_estimators"], max_depth=params["max_depth"], learning_rate=params["learning_rate"], subsample=0.8, colsample_bytree=0.8, scale_pos_weight=params["scale_pos_weight"], eval_metric="logloss", tree_method="hist", n_jobs=4, random_state=SEED)
    if entry["name"] == "lightgbm":
        return LGBMClassifier(n_estimators=params["n_estimators"], num_leaves=params["num_leaves"], learning_rate=params["learning_rate"], class_weight=params["class_weight"], subsample=0.8, subsample_freq=1, colsample_bytree=0.8, random_state=SEED, n_jobs=-1, verbose=-1)
    raise ValueError(entry["name"])


def ml_metrics_row(name: str, model, data: dict, feature_indices: list[int] | None) -> dict:
    row = {"model": name}
    for split_name in ("train", "validation", "test"):
        X = data[split_name]["X"]
        if feature_indices is not None:
            X = X[:, feature_indices]
        y = data[split_name]["y"]
        pred = model.predict(X)
        m = metrics_from_predictions(y, pred)
        for key in ("accuracy", "balanced_accuracy", "macro_f1", "walking_precision", "walking_recall", "walking_f1", "standing_precision", "standing_recall", "standing_f1"):
            row[f"{split_name}_{key}"] = m[key]
        row[f"{split_name}_errors"] = int(np.sum(pred != y))
        row[f"{split_name}_n"] = int(len(y))
    row["val_minus_train_macro_f1"] = row["validation_macro_f1"] - row["train_macro_f1"]
    row["test_minus_train_macro_f1"] = row["test_macro_f1"] - row["train_macro_f1"]
    row["val_minus_train_accuracy"] = row["validation_accuracy"] - row["train_accuracy"]
    row["test_minus_train_accuracy"] = row["test_accuracy"] - row["train_accuracy"]
    row["val_minus_train_balanced_accuracy"] = row["validation_balanced_accuracy"] - row["train_balanced_accuracy"]
    row["test_minus_train_balanced_accuracy"] = row["test_balanced_accuracy"] - row["train_balanced_accuracy"]
    return row


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = load_data()
    feature_names = data["train"]["features"]
    ml_entries = json.loads((EVAL / "model_comparison.json").read_text(encoding="utf-8"))
    selected_features = json.loads((ROOT / "ml" / "models" / "preprocessor.json").read_text(encoding="utf-8"))["feature_names"]
    by_name = {e["name"]: e for e in ml_entries}
    rows = []
    for name in ("logistic_regression_selected", "random_forest", "gradient_boosting", "xgboost", "lightgbm"):
        entry = by_name[name]
        model = build_ml_model(entry)
        if name == "logistic_regression_selected":
            indices = [feature_names.index(f) for f in selected_features]
        else:
            indices = None
        X_train = data["train"]["X"] if indices is None else data["train"]["X"][:, indices]
        model.fit(X_train, data["train"]["y"])
        row = ml_metrics_row(name, model, data, indices)
        row["family"] = entry["family"]
        row["feature_count"] = len(selected_features) if indices is not None else len(feature_names)
        row["serialized_size_bytes"] = entry["serialized_size_bytes"]
        row["mean_inference_ms_per_window"] = entry["mean_inference_ms_per_window"]
        rows.append(row)
        print("done", name, flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "overfitting_metrics_ml.csv", index=False)
    payload = {
        "evaluation": "동일 참여자 분할·동일 2초/1초 윈도우에서 train/validation/test를 다시 계산. 2D 최적 하이퍼파라미터로 train만 재학습.",
        "metrics": rows,
        "ml_complexity": {
            "note": "LR(36특징 선형)과 RF/GB/XGB/LGBM 복잡한 모델의 train/val/test Macro F1 및 크기 비교",
            "size_range_bytes": [int(df["serialized_size_bytes"].min()), int(df["serialized_size_bytes"].max())],
            "val_macro_f1_range": [float(df["validation_macro_f1"].min()), float(df["validation_macro_f1"].max())],
            "test_macro_f1_range": [float(df["test_macro_f1"].min()), float(df["test_macro_f1"].max())],
        },
    }
    (OUT / "overfitting_analysis_ml.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(df[["model", "train_accuracy", "validation_accuracy", "test_accuracy", "train_macro_f1", "validation_macro_f1", "test_macro_f1", "test_minus_train_macro_f1"]].to_string(index=False))


if __name__ == "__main__":
    main()

from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier
from lightgbm import LGBMClassifier

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import (
    IMU_ACCEL_INCLUDES_GRAVITY,
    IMU_ACCEL_UNIT,
    IMU_CLASS_KO,
    IMU_CLASSES,
    IMU_CONTRACT_VERSION,
    IMU_GYRO_UNIT,
    IMU_MIN_CONFIDENCE,
    IMU_SOURCE_FS_HZ,
    IMU_STEP_SAMPLES,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_WINDOW_SECONDS,
    IMU_CANDIDATE_FEATURES,
)
from app.ml_model import ModelRunner

PROCESSED_DIR = ROOT / "ml" / "data" / "processed"
MODEL_DIR = ROOT / "ml" / "models"
EVAL_DIR = ROOT / "ml" / "evaluation"
REPORT_DIR = ROOT / "ml" / "reports"
SEED = 42
LABELS = ["standing", "walking"]
LABEL_TO_INT = {"standing": 0, "walking": 1}
INT_TO_LABEL = {0: "standing", 1: "walking"}
MODEL_VERSION = "simul-imu-lr-v1.0.0"


def load_split(name: str) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    path = PROCESSED_DIR / f"{name}_features.csv"
    frame = pd.read_csv(path)
    features = [c for c in IMU_CANDIDATE_FEATURES if c in frame.columns]
    missing = [c for c in feature_names_global if c not in frame.columns]
    if missing:
        raise ValueError(f"{name} 특징 누락: {missing}")
    y = frame["label"].map(LABEL_TO_INT).to_numpy(dtype=int)
    X = frame[feature_names_global].to_numpy(dtype=np.float64)
    return frame, X, y


def metrics_from_predictions(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    report = classification_report(
        y_true,
        y_pred,
        labels=[0, 1],
        target_names=LABELS,
        output_dict=True,
        zero_division=0,
    )
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "macro_f1": float(f1_score(y_true, y_pred, average="macro", zero_division=0)),
        "walking_precision": float(precision_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "walking_recall": float(recall_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "walking_f1": float(f1_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "standing_precision": float(report["standing"]["precision"]),
        "standing_recall": float(report["standing"]["recall"]),
        "standing_f1": float(report["standing"]["f1-score"]),
        "confusion_matrix": {
            "labels": LABELS,
            "matrix": cm.tolist(),
            "tn": int(cm[0, 0]),
            "fp": int(cm[0, 1]),
            "fn": int(cm[1, 0]),
            "tp": int(cm[1, 1]),
        },
        "per_class": {
            "standing": {
                "precision": float(report["standing"]["precision"]),
                "recall": float(report["standing"]["recall"]),
                "f1": float(report["standing"]["f1-score"]),
                "support": int(report["standing"]["support"]),
            },
            "walking": {
                "precision": float(report["walking"]["precision"]),
                "recall": float(report["walking"]["recall"]),
                "f1": float(report["walking"]["f1-score"]),
                "support": int(report["walking"]["support"]),
            },
        },
    }


def predict_positive_proba(model, X: np.ndarray) -> np.ndarray | None:
    if not hasattr(model, "predict_proba"):
        return None
    proba = model.predict_proba(X)
    if proba.ndim == 2 and proba.shape[1] >= 2:
        return proba[:, 1]
    return None


def measure_latency_ms(model, X: np.ndarray, repeats: int = 3) -> float:
    if model is None:
        return 0.0
    model.predict(X)
    started = time.perf_counter()
    for _ in range(repeats):
        model.predict(X)
    elapsed = time.perf_counter() - started
    return float(elapsed / (len(X) * repeats) * 1000.0)


def serialized_size_bytes(model) -> int:
    if model is None or model.__class__.__name__ == "Baseline":
        return 0
    tmp = MODEL_DIR / "_tmp_size.joblib"
    joblib.dump(model, tmp, compress=0)
    size = tmp.stat().st_size
    tmp.unlink(missing_ok=True)
    return int(size)


def evaluate_candidate(name: str, family: str, model, params: dict, fit_time: float, feature_names: list[str], frame_val, frame_test, X_val, y_val, X_test, y_test) -> dict:
    val_pred = model.predict(X_val)
    test_pred = model.predict(X_test)
    test_proba = predict_positive_proba(model, X_test)
    val_proba = predict_positive_proba(model, X_val)
    val_metrics = metrics_from_predictions(y_val, val_pred)
    test_metrics = metrics_from_predictions(y_test, test_pred)
    participant_metrics = {}
    for pid, group in frame_test.groupby("participant_id"):
        indices = group.index.to_numpy()
        sub_y = y_test[indices]
        sub_pred = test_pred[indices]
        participant_metrics[str(int(pid))] = metrics_from_predictions(sub_y, sub_pred)
    return {
        "name": name,
        "family": family,
        "params": params,
        "feature_count": len(feature_names),
        "feature_names": list(feature_names),
        "fit_time_sec": round(float(fit_time), 4),
        "mean_inference_ms_per_window": round(measure_latency_ms(model, X_test), 6),
        "serialized_size_bytes": serialized_size_bytes(model),
        "validation": val_metrics,
        "test": test_metrics,
        "per_participant_test": participant_metrics,
        "_val_pred": val_pred,
        "_test_pred": test_pred,
        "_val_proba": val_proba,
        "_test_proba": test_proba,
    }


def flatten_row(entry: dict) -> dict:
    val = entry["validation"]
    test = entry["test"]
    cm = test["confusion_matrix"]
    return {
        "model": entry["name"],
        "family": entry["family"],
        "params_json": json.dumps(entry["params"], ensure_ascii=False, sort_keys=True),
        "feature_count": entry["feature_count"],
        "val_accuracy": val["accuracy"],
        "val_balanced_accuracy": val["balanced_accuracy"],
        "val_macro_f1": val["macro_f1"],
        "val_walking_f1": val["walking_f1"],
        "val_standing_f1": val["standing_f1"],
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
        "mean_inference_ms_per_window": entry["mean_inference_ms_per_window"],
        "serialized_size_bytes": entry["serialized_size_bytes"],
        "fit_time_sec": entry["fit_time_sec"],
    }


def make_lr_pipeline(feature_indices: list[int] | None, alpha: float, class_weight) -> Pipeline:
    return Pipeline(
        [
            ("scaler", StandardScaler()),
            ("lr", LogisticRegression(alpha=alpha, class_weight=class_weight, max_iter=3000, solver="lbfgs", random_state=SEED)),
        ]
    )


def main() -> None:
    global feature_names_global
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    metadata = json.loads((PROCESSED_DIR / "dataset_metadata.json").read_text(encoding="utf-8"))
    split = json.loads((PROCESSED_DIR / "split.json").read_text(encoding="utf-8"))
    feature_names_global = list(metadata["feature_names"])
    frame_train, X_train, y_train = load_split("train")
    frame_val, X_val, y_val = load_split("validation")
    frame_test, X_test, y_test = load_split("test")

    tuning_log = []
    candidates: dict[str, dict] = {}

    baseline_majority = int(pd.Series(y_train).mode().iloc[0])
    class Baseline:
        def __init__(self, label: int):
            self.label = label

        def predict(self, X):
            return np.full(len(X), self.label, dtype=int)

    baseline_model = Baseline(baseline_majority)
    baseline_entry = evaluate_candidate(
        "majority_baseline", "baseline", baseline_model, {"majority_class": INT_TO_LABEL[baseline_majority]}, 0.0,
        feature_names_global, frame_val, frame_test, X_val, y_val, X_test, y_test,
    )
    candidates["majority_baseline"] = baseline_entry

    def tune_and_store(name: str, family: str, configs: list[tuple[dict, callable]]):
        best = None
        for params, builder in configs:
            started = time.perf_counter()
            model = builder()
            model.fit(X_train, y_train)
            fit_time = time.perf_counter() - started
            val_pred = model.predict(X_val)
            val_metrics = metrics_from_predictions(y_val, val_pred)
            log_entry = {
                "model": name,
                "family": family,
                "params": params,
                "fit_time_sec": round(fit_time, 4),
                "validation": val_metrics,
            }
            tuning_log.append(log_entry)
            key = (val_metrics["macro_f1"], val_metrics["balanced_accuracy"], val_metrics["accuracy"])
            if best is None or key > best["key"]:
                best = {"key": key, "params": params, "model": model, "fit_time": fit_time}
        entry = evaluate_candidate(
            name, family, best["model"], best["params"], best["fit_time"], feature_names_global,
            frame_val, frame_test, X_val, y_val, X_test, y_test,
        )
        candidates[name] = entry
        print(name, "val", {k: round(best["key"][i], 5) for i, k in enumerate(["macro_f1", "balanced_accuracy", "accuracy"])}, "params", best["params"])
        return best

    lr_configs = []
    for alpha in (100.0, 10.0, 1.0, 0.1):
        for class_weight in (None, "balanced"):
            lr_configs.append(({"alpha": alpha, "class_weight": class_weight}, lambda a=alpha, cw=class_weight: make_lr_pipeline(None, a, cw)))
    lr_best = tune_and_store("logistic_regression", "linear", lr_configs)

    rf_configs = []
    for n_estimators in (100, 200):
        for max_depth in (None, 16):
            for min_samples_leaf in (1, 2):
                rf_configs.append(
                    (
                        {"n_estimators": n_estimators, "max_depth": max_depth, "min_samples_leaf": min_samples_leaf, "class_weight": "balanced_subsample"},
                        lambda n=n_estimators, d=max_depth, m=min_samples_leaf: RandomForestClassifier(
                            n_estimators=n, max_depth=d, min_samples_leaf=m, class_weight="balanced_subsample", random_state=SEED, n_jobs=-1
                        ),
                    )
                )
    tune_and_store("random_forest", "tree", rf_configs)

    hgb_configs = []
    for learning_rate in (0.05, 0.1):
        for max_iter in (150, 300):
            for max_leaf_nodes in (31, 63):
                hgb_configs.append(
                    (
                        {"learning_rate": learning_rate, "max_iter": max_iter, "max_leaf_nodes": max_leaf_nodes, "class_weight": "balanced"},
                        lambda lr=learning_rate, mi=max_iter, ml=max_leaf_nodes: HistGradientBoostingClassifier(
                            learning_rate=lr, max_iter=mi, max_leaf_nodes=ml, l2_regularization=1.0, class_weight="balanced", random_state=SEED
                        ),
                    )
                )
    tune_and_store("gradient_boosting", "boosting", hgb_configs)

    pos_weight = float((y_train == 0).sum()) / max(1, int((y_train == 1).sum()))
    xgb_configs = []
    for n_estimators in (200, 350):
        for max_depth in (4, 6):
            xgb_configs.append(
                (
                    {"n_estimators": n_estimators, "max_depth": max_depth, "learning_rate": 0.05, "scale_pos_weight": pos_weight},
                    lambda n=n_estimators, d=max_depth: XGBClassifier(
                        n_estimators=n, max_depth=d, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8,
                        scale_pos_weight=pos_weight, eval_metric="logloss", tree_method="hist", n_jobs=-1, random_state=SEED,
                    ),
                )
            )
    tune_and_store("xgboost", "boosting", xgb_configs)

    lgbm_configs = []
    for n_estimators in (200, 350):
        for num_leaves in (31, 63):
            lgbm_configs.append(
                (
                    {"n_estimators": n_estimators, "num_leaves": num_leaves, "learning_rate": 0.05, "class_weight": "balanced"},
                    lambda n=n_estimators, nl=num_leaves: LGBMClassifier(
                        n_estimators=n, num_leaves=nl, learning_rate=0.05, class_weight="balanced", subsample=0.8,
                        subsample_freq=1, colsample_bytree=0.8, random_state=SEED, n_jobs=-1, verbose=-1,
                    ),
                )
            )
    tune_and_store("lightgbm", "boosting", lgbm_configs)

    lr_model = lr_best["model"]
    scaler = lr_model.named_steps["scaler"]
    lr = lr_model.named_steps["lr"]
    coef = lr.coef_[0]
    ranking = sorted(
        [{"feature": name, "abs_standardized_coef": float(abs(coef[i])), "standardized_coef": float(coef[i])} for i, name in enumerate(feature_names_global)],
        key=lambda row: row["abs_standardized_coef"],
        reverse=True,
    )
    selected_order = [row["feature"] for row in ranking]
    k_candidates = sorted(set(k for k in (8, 12, 16, 20, 24, 30, 36, 42, len(feature_names_global)) if k <= len(feature_names_global)))
    selection_scores = []
    best_selection = None
    for k in k_candidates:
        subset = selected_order[:k]
        indices = [feature_names_global.index(name) for name in subset]
        model = make_lr_pipeline(indices, lr_best["params"]["alpha"], lr_best["params"]["class_weight"])
        started = time.perf_counter()
        model.fit(X_train[:, indices], y_train)
        fit_time = time.perf_counter() - started
        val_pred = model.predict(X_val[:, indices])
        val_metrics = metrics_from_predictions(y_val, val_pred)
        score = {
            "k": k,
            "features": subset,
            "validation_macro_f1": val_metrics["macro_f1"],
            "validation_balanced_accuracy": val_metrics["balanced_accuracy"],
            "validation_accuracy": val_metrics["accuracy"],
            "fit_time_sec": round(fit_time, 4),
        }
        selection_scores.append(score)
        key = (val_metrics["macro_f1"], val_metrics["balanced_accuracy"], val_metrics["accuracy"], -k)
        if best_selection is None or key > best_selection["key"]:
            best_selection = {"key": key, "k": k, "features": subset, "indices": indices}

    selected_indices = best_selection["indices"]
    selected_features = best_selection["features"]
    selected_model = make_lr_pipeline(selected_indices, lr_best["params"]["alpha"], lr_best["params"]["class_weight"])
    started = time.perf_counter()
    selected_model.fit(X_train[:, selected_indices], y_train)
    selected_fit_time = time.perf_counter() - started
    selected_entry = evaluate_candidate(
        "logistic_regression_selected", "linear", selected_model, lr_best["params"], selected_fit_time, selected_features,
        frame_val, frame_test, X_val[:, selected_indices], y_val, X_test[:, selected_indices], y_test,
    )
    candidates["logistic_regression_selected"] = selected_entry

    selection_report = {
        "method": "rank features by absolute standardized coefficient of train-fit logistic regression; evaluate top-k on validation only; choose highest validation macro F1 then balanced accuracy then smaller k",
        "ranking": ranking,
        "k_scores": selection_scores,
        "selected_k": best_selection["k"],
        "selected_features": selected_features,
        "selected_feature_count": len(selected_features),
    }
    (EVAL_DIR / "feature_selection.json").write_text(json.dumps(selection_report, ensure_ascii=False, indent=2), encoding="utf-8")

    model_entries = [entry for name, entry in candidates.items() if name != "majority_baseline"]
    selected_name = max(
        model_entries,
        key=lambda e: (
            e["validation"]["macro_f1"],
            e["validation"]["balanced_accuracy"],
            e["validation"]["accuracy"],
            -e["serialized_size_bytes"],
            -e["mean_inference_ms_per_window"],
        ),
    )["name"]
    final_entry = candidates[selected_name]
    final_model = None
    final_features = final_entry["feature_names"]
    final_indices = [feature_names_global.index(name) for name in final_features]
    if final_entry["family"] == "linear":
        if selected_name == "logistic_regression_selected":
            final_model = selected_model
        else:
            final_model = lr_model
    else:
        raise RuntimeError("현재 내보내기 로더는 선형 모델을 기준으로 구현되어 있습니다. 선택 모델: " + selected_name)

    final_scaler = final_model.named_steps["scaler"]
    final_lr = final_model.named_steps["lr"]
    model_json = {
        "contract_version": IMU_CONTRACT_VERSION,
        "model_version": MODEL_VERSION,
        "model_type": "logistic_regression",
        "classes": list(IMU_CLASSES),
        "feature_names": list(final_features),
        "scaler": {
            "type": "standard_scaler",
            "mean": [float(v) for v in final_scaler.mean_],
            "scale": [float(v) for v in final_scaler.scale_],
        },
        "coefficients": [[float(v) for v in final_lr.coef_[0]]],
        "intercepts": [float(v) for v in final_lr.intercept_],
        "confidence_threshold": IMU_MIN_CONFIDENCE,
        "input": {
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "window_seconds": IMU_WINDOW_SECONDS,
            "accel_unit": IMU_ACCEL_UNIT,
            "gyro_unit": IMU_GYRO_UNIT,
            "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY,
            "source_fs_hz": IMU_SOURCE_FS_HZ,
            "window_step_samples": IMU_STEP_SAMPLES,
        },
        "metadata": {
            "selected_model": selected_name,
            "trained_on": "SIMUL-dataset train participants only",
            "train_participants": split["train_participants"],
            "validation_participants": split["validation_participants"],
            "test_participants": split["test_participants"],
            "split_seed": split["seed"],
            "dataset_license": "CC-BY-SA-4.0",
            "dataset_commit": "ee7eb4e89bf33a17cafb4268207b802773427493",
            "classes_ko": IMU_CLASS_KO,
        },
    }
    model_path = MODEL_DIR / "imu_walking_standing_v1.json"
    model_path.write_text(json.dumps(model_json, ensure_ascii=False, indent=2), encoding="utf-8")

    preprocessor_json = {
        "contract_version": IMU_CONTRACT_VERSION,
        "model_version": MODEL_VERSION,
        "feature_names": list(final_features),
        "scaler": {
            "type": "standard_scaler",
            "mean": [float(v) for v in final_scaler.mean_],
            "scale": [float(v) for v in final_scaler.scale_],
        },
    }
    (MODEL_DIR / "preprocessor.json").write_text(json.dumps(preprocessor_json, ensure_ascii=False, indent=2), encoding="utf-8")
    (MODEL_DIR / "feature_names.json").write_text(
        json.dumps({"contract_version": IMU_CONTRACT_VERSION, "feature_count": len(final_features), "feature_names": final_features}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    joblib.dump(final_model, MODEL_DIR / "imu_walking_standing_v1.joblib", compress=0)

    loader = ModelRunner(str(model_path))
    label_matches = 0
    prob_diffs = []
    loader_examples = []
    held_examples = []
    covered_preds = []
    covered_true = []
    for idx in range(len(X_test)):
        row = frame_test.iloc[idx]
        values = {name: float(row[name]) for name in final_features}
        feature_payload = {
            "contract_version": IMU_CONTRACT_VERSION,
            "valid": True,
            "values": values,
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "window_seconds": IMU_WINDOW_SECONDS,
            "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
        }
        context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
        result = loader.predict_imu(feature_payload, context=context, confidence_threshold=0.0)
        sklearn_pred = INT_TO_LABEL[int(final_entry["_test_pred"][idx])]
        sklearn_prob = final_entry["_test_proba"][idx]
        if result["used"] and result["label"] == sklearn_pred:
            label_matches += 1
        if result["probabilities"]:
            prob_diffs.append(abs(result["probabilities"]["walking"] - float(sklearn_prob)))
        if len(loader_examples) < 3:
            loader_examples.append({"true": row["label"], "sklearn": sklearn_pred, "loader": result["label"], "probabilities": result["probabilities"], "used": result["used"]})
        default_result = loader.predict_imu(feature_payload, context=context)
        if not default_result["used"]:
            held_examples.append({"true": row["label"], "sklearn": sklearn_pred, "probabilities": result["probabilities"], "hold_reason": default_result["hold_reason"]})
        else:
            covered_preds.append(default_result["label"])
            covered_true.append(row["label"])
    covered_metrics = metrics_from_predictions(np.array([LABEL_TO_INT[x] for x in covered_true], dtype=int), np.array([LABEL_TO_INT[x] for x in covered_preds], dtype=int)) if covered_preds else None
    loader_verification = {
        "model_path": str(model_path.relative_to(ROOT)),
        "loader_status": loader.status,
        "loader_contract_version": loader.contract_version,
        "test_windows": int(len(X_test)),
        "label_match_count": label_matches,
        "label_match_all": label_matches == len(X_test),
        "max_abs_probability_diff": max(prob_diffs) if prob_diffs else None,
        "mean_abs_probability_diff": float(np.mean(prob_diffs)) if prob_diffs else None,
        "default_threshold_hold_count": len(held_examples),
        "default_threshold_hold_rate": len(held_examples) / max(1, len(X_test)),
        "default_threshold_covered_metrics": covered_metrics,
        "held_examples": held_examples,
        "examples": loader_examples,
    }
    (EVAL_DIR / "loader_verification.json").write_text(json.dumps(loader_verification, ensure_ascii=False, indent=2), encoding="utf-8")

    for name, entry in candidates.items():
        val_proba = entry.get("_val_proba")
        test_proba = entry.get("_test_proba")
        if entry["name"] == "majority_baseline":
            entry["_test_proba"] = np.full(len(X_test), float(baseline_majority))
            entry["_val_proba"] = np.full(len(X_val), float(baseline_majority))
    final_val_proba = final_entry["_val_proba"]
    final_test_proba = final_entry["_test_proba"]
    test_predictions = frame_test[["participant_id", "file", "segment_index", "window_index", "label", "start_time_sec", "end_time_sec"]].copy()
    test_predictions["true_label"] = test_predictions["label"].map(LABEL_TO_INT)
    test_predictions["pred_label_code"] = [int(v) for v in final_entry["_test_pred"]]
    test_predictions["true_label_name"] = test_predictions["true_label"].map(INT_TO_LABEL)
    test_predictions["pred_label_name"] = test_predictions["pred_label_code"].map(INT_TO_LABEL)
    test_predictions["prob_standing"] = [1.0 - float(v) for v in final_test_proba]
    test_predictions["prob_walking"] = [float(v) for v in final_test_proba]
    test_predictions["correct"] = test_predictions["true_label_name"] == test_predictions["pred_label_name"]
    test_predictions.to_csv(EVAL_DIR / "test_predictions.csv", index=False)

    val_predictions = frame_val[["participant_id", "file", "segment_index", "window_index", "label", "start_time_sec", "end_time_sec"]].copy()
    val_predictions["true_label"] = val_predictions["label"].map(LABEL_TO_INT)
    val_predictions["pred_label_name"] = [INT_TO_LABEL[int(v)] for v in final_entry["_val_pred"]]
    val_predictions["prob_walking"] = [float(v) for v in final_val_proba]
    val_predictions.to_csv(EVAL_DIR / "validation_predictions_final.csv", index=False)

    permutation_rows = []
    importances = permutation_importance(
        final_model, X_val[:, final_indices], y_val, scoring="balanced_accuracy", n_repeats=10, random_state=SEED, n_jobs=-1
    )
    coef_map = {name: float(final_lr.coef_[0][i]) for i, name in enumerate(final_features)}
    for i, name in enumerate(final_features):
        permutation_rows.append(
            {
                "feature": name,
                "abs_standardized_coef": abs(coef_map[name]),
                "standardized_coef": coef_map[name],
                "permutation_importance_mean": float(importances.importances_mean[i]),
                "permutation_importance_std": float(importances.importances_std[i]),
            }
        )
    permutation_rows.sort(key=lambda r: r["permutation_importance_mean"], reverse=True)
    with (EVAL_DIR / "feature_importance.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(permutation_rows[0].keys()))
        writer.writeheader()
        writer.writerows(permutation_rows)

    per_participant_rows = []
    for pid, part_metrics in final_entry["per_participant_test"].items():
        cm = part_metrics["confusion_matrix"]
        per_participant_rows.append(
            {
                "participant_id": int(pid),
                "n_windows": sum(part_metrics["per_class"][c]["support"] for c in LABELS),
                "n_standing": part_metrics["per_class"]["standing"]["support"],
                "n_walking": part_metrics["per_class"]["walking"]["support"],
                "accuracy": part_metrics["accuracy"],
                "balanced_accuracy": part_metrics["balanced_accuracy"],
                "macro_f1": part_metrics["macro_f1"],
                "walking_precision": part_metrics["walking_precision"],
                "walking_recall": part_metrics["walking_recall"],
                "walking_f1": part_metrics["walking_f1"],
                "standing_f1": part_metrics["standing_f1"],
                "cm_tn": cm["tn"],
                "cm_fp": cm["fp"],
                "cm_fn": cm["fn"],
                "cm_tp": cm["tp"],
            }
        )
    pd.DataFrame(per_participant_rows).to_csv(EVAL_DIR / "per_participant_test_metrics.csv", index=False)

    comparison_rows = [flatten_row(entry) for entry in candidates.values()]
    comparison_rows.sort(key=lambda r: (r["val_macro_f1"], r["val_balanced_accuracy"]), reverse=True)
    pd.DataFrame(comparison_rows).to_csv(EVAL_DIR / "model_comparison.csv", index=False)
    comparison_full = []
    for entry in candidates.values():
        clean = {k: v for k, v in entry.items() if not k.startswith("_")}
        clean["selected_final"] = entry["name"] == selected_name
        comparison_full.append(clean)
    (EVAL_DIR / "model_comparison.json").write_text(json.dumps(comparison_full, ensure_ascii=False, indent=2), encoding="utf-8")
    (EVAL_DIR / "validation_tuning.json").write_text(json.dumps(tuning_log, ensure_ascii=False, indent=2), encoding="utf-8")

    final_metrics = {
        "selected_model": selected_name,
        "model_version": MODEL_VERSION,
        "model_file": str(model_path.relative_to(ROOT)),
        "model_json_size_bytes": model_path.stat().st_size,
        "selected_params": final_entry["params"],
        "selected_features": final_features,
        "selected_feature_count": len(final_features),
        "validation": final_entry["validation"],
        "test": final_entry["test"],
        "per_participant_test": final_entry["per_participant_test"],
        "mean_inference_ms_per_window": final_entry["mean_inference_ms_per_window"],
        "serialized_size_bytes_joblib": final_entry["serialized_size_bytes"],
        "fit_time_sec": final_entry["fit_time_sec"],
        "loader_verification": loader_verification,
        "selection_rule": "validation macro F1, then balanced accuracy, accuracy; tie-break smaller serialized size and faster inference. Test data used only after selection for final reporting.",
        "baseline_test": candidates["majority_baseline"]["test"],
    }
    (EVAL_DIR / "final_metrics.json").write_text(json.dumps(final_metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    model_metadata = {
        "model_file": str(model_path.relative_to(ROOT)),
        "preprocessor_file": "ml/models/preprocessor.json",
        "feature_names_file": "ml/models/feature_names.json",
        "contract_version": IMU_CONTRACT_VERSION,
        "model_version": MODEL_VERSION,
        "model_type": "logistic_regression",
        "classes": list(IMU_CLASSES),
        "classes_ko": IMU_CLASS_KO,
        "feature_names": final_features,
        "feature_count": len(final_features),
        "sensor_units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
        "sampling": {"source_hz": IMU_SOURCE_FS_HZ, "model_hz": IMU_TARGET_FS_HZ, "window_samples": IMU_WINDOW_SAMPLES, "window_seconds": IMU_WINDOW_SECONDS, "step_samples": IMU_STEP_SAMPLES, "step_seconds": 1.0},
        "training_data": {
            "source": "SIMUL: Synchronized IMU Dataset of Walking People at Six Body Locations",
            "repository": "https://github.com/simpleLoc/SIMUL-dataset",
            "commit": "ee7eb4e89bf33a17cafb4268207b802773427493",
            "license": "CC-BY-SA-4.0",
            "paper_doi": "10.1109/IPIN57070.2023.10332491",
            "classes_used": LABELS,
            "excluded_activities": ["stairs_up", "stairs_down", "elevator_up", "elevator_down"],
            "preprocessing": metadata["preprocessing"],
            "split": split,
            "window_counts": {
                "train": {"total": int(len(frame_train)), "standing": int((y_train == 0).sum()), "walking": int((y_train == 1).sum())},
                "validation": {"total": int(len(frame_val)), "standing": int((y_val == 0).sum()), "walking": int((y_val == 1).sum())},
                "test": {"total": int(len(frame_test)), "standing": int((y_test == 0).sum()), "walking": int((y_test == 1).sum())},
            },
        },
        "final_evaluation": {"validation": final_entry["validation"], "test": final_entry["test"]},
        "confidence_threshold": IMU_MIN_CONFIDENCE,
        "reproduction_commands": [
            ".venv/bin/python ml/training/eda_simul.py",
            ".venv/bin/python ml/preprocessing/prepare_dataset.py",
            ".venv/bin/python ml/training/train_models.py",
            ".venv/bin/python ml/training/make_figures.py",
        ],
        "limitations": [
            "SIMUL 공개 데이터 성능이며 실제 스마트 슬리퍼·어르신 현장 성능이 아님",
            "걷기와 서 있기만 학습했으며 계단·엘리베이터·기타 행동은 미학습",
            "SIMUL은 압력센서가 없어 IMU 특징만 사용하며 FSR 압력은 규칙 기반 걸음 검출·향후 안정성 분석에서 별도 사용",
            "MPU-6050 축 방향·영점·측정 범위 보정과 실제 50Hz 샘플링 검증이 추가로 필요",
        ],
    }
    (MODEL_DIR / "model_metadata.json").write_text(json.dumps(model_metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"selected_model": selected_name, "feature_count": len(final_features), "validation": {"macro_f1": final_entry["validation"]["macro_f1"], "balanced_accuracy": final_entry["validation"]["balanced_accuracy"], "accuracy": final_entry["validation"]["accuracy"]}, "test": {"macro_f1": final_entry["test"]["macro_f1"], "balanced_accuracy": final_entry["test"]["balanced_accuracy"], "accuracy": final_entry["test"]["accuracy"], "cm": final_entry["test"]["confusion_matrix"]}, "loader_verification": loader_verification}, ensure_ascii=False, indent=2))


feature_names_global: list[str] = []

if __name__ == "__main__":
    main()

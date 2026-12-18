from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.metrics_utils import INT_TO_LABEL, LABELS, metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
OUT = ROOT / "ml" / "experiments" / "generalization"
SEED = 42
ALPHAS = (0.1, 1.0, 10.0)
FIXED_ALPHAS = (0.1, 1.0, 10.0, 100.0)
K_VALUES = (8, 16, 24, 36, 49)


def make_lr(alpha: float, indices: list[int] | None = None):
    return Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=alpha, max_iter=3000, solver="lbfgs", random_state=SEED))])


def select_alpha_inner(X, y, groups, alphas, seed):
    inner = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=seed)
    scores = []
    for alpha in alphas:
        fold_scores = []
        for tr, va in inner.split(X, y, groups):
            model = make_lr(alpha)
            model.fit(X[tr], y[tr])
            pred = model.predict(X[va])
            m = metrics_from_predictions(y[va], pred)
            fold_scores.append((m["macro_f1"], m["balanced_accuracy"], m["accuracy"]))
        arr = np.array(fold_scores)
        scores.append({"alpha": alpha, "mean_macro_f1": float(arr[:, 0].mean()), "mean_balanced_accuracy": float(arr[:, 1].mean()), "mean_accuracy": float(arr[:, 2].mean())})
    best = max(scores, key=lambda s: (s["mean_macro_f1"], s["mean_balanced_accuracy"], s["mean_accuracy"], -abs(np.log10(s["alpha"]))))
    return best, scores


def select_feature_subset_inner(X, y, groups, feature_names, seed):
    inner = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=seed)
    splits = list(inner.split(X, y, groups))
    scores = []
    for alpha in ALPHAS:
        per_fold = {k: {"macro": [], "bal": [], "acc": []} for k in K_VALUES}
        rankings = []
        for tr, va in splits:
            full = make_lr(alpha)
            full.fit(X[tr], y[tr])
            coef = np.abs(full.named_steps["lr"].coef_[0])
            order = [feature_names[i] for i in np.argsort(-coef)]
            rankings.append(order)
            for k in K_VALUES:
                chosen = order[:k]
                idx = [feature_names.index(name) for name in chosen]
                model = make_lr(alpha)
                model.fit(X[tr][:, idx], y[tr])
                pred = model.predict(X[va][:, idx])
                m = metrics_from_predictions(y[va], pred)
                per_fold[k]["macro"].append(m["macro_f1"])
                per_fold[k]["bal"].append(m["balanced_accuracy"])
                per_fold[k]["acc"].append(m["accuracy"])
        for k in K_VALUES:
            scores.append(
                {
                    "alpha": alpha,
                    "k": k,
                    "mean_macro_f1": float(np.mean(per_fold[k]["macro"])),
                    "mean_balanced_accuracy": float(np.mean(per_fold[k]["bal"])),
                    "mean_accuracy": float(np.mean(per_fold[k]["acc"])),
                }
            )
    best = max(scores, key=lambda s: (s["mean_macro_f1"], s["mean_balanced_accuracy"], s["mean_accuracy"], -s["k"], -abs(np.log10(s["alpha"]))))
    return best, scores


def nested_rf(X, y, groups, seed):
    inner = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=seed)
    configs = [
        {"n_estimators": 100, "max_depth": None, "min_samples_leaf": 1},
        {"n_estimators": 200, "max_depth": None, "min_samples_leaf": 1},
        {"n_estimators": 200, "max_depth": 16, "min_samples_leaf": 2},
    ]
    results = []
    for cfg in configs:
        fold_scores = []
        for tr, va in inner.split(X, y, groups):
            model = RandomForestClassifier(n_estimators=cfg["n_estimators"], max_depth=cfg["max_depth"], min_samples_leaf=cfg["min_samples_leaf"], class_weight="balanced_subsample", random_state=SEED, n_jobs=-1)
            model.fit(X[tr], y[tr])
            m = metrics_from_predictions(y[va], model.predict(X[va]))
            fold_scores.append((m["macro_f1"], m["balanced_accuracy"], m["accuracy"]))
        arr = np.array(fold_scores)
        results.append({"params": cfg, "mean_macro_f1": float(arr[:, 0].mean()), "mean_balanced_accuracy": float(arr[:, 1].mean()), "mean_accuracy": float(arr[:, 2].mean())})
    best = max(results, key=lambda s: (s["mean_macro_f1"], s["mean_balanced_accuracy"], s["mean_accuracy"]))
    return best, results


def nested_xgb(X, y, groups, seed):
    inner = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=seed)
    configs = [
        {"n_estimators": 200, "max_depth": 4},
        {"n_estimators": 200, "max_depth": 6},
        {"n_estimators": 350, "max_depth": 4},
    ]
    results = []
    for cfg in configs:
        fold_scores = []
        for tr, va in inner.split(X, y, groups):
            pos_weight = float((y[tr] == 0).sum()) / max(1, int((y[tr] == 1).sum()))
            model = XGBClassifier(n_estimators=cfg["n_estimators"], max_depth=cfg["max_depth"], learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, scale_pos_weight=pos_weight, eval_metric="logloss", tree_method="hist", n_jobs=4, random_state=SEED)
            model.fit(X[tr], y[tr])
            m = metrics_from_predictions(y[va], model.predict(X[va]))
            fold_scores.append((m["macro_f1"], m["balanced_accuracy"], m["accuracy"]))
        arr = np.array(fold_scores)
        results.append({"params": cfg, "mean_macro_f1": float(arr[:, 0].mean()), "mean_balanced_accuracy": float(arr[:, 1].mean()), "mean_accuracy": float(arr[:, 2].mean())})
    best = max(results, key=lambda s: (s["mean_macro_f1"], s["mean_balanced_accuracy"], s["mean_accuracy"]))
    return best, results


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    meta = json.loads((PROCESSED / "dataset_metadata.json").read_text(encoding="utf-8"))
    feature_names = meta["feature_names"]
    frames = []
    for name in ("train", "validation", "test"):
        f = pd.read_csv(PROCESSED / f"{name}_features.csv")
        f["original_split"] = name
        frames.append(f)
    all_df = pd.concat(frames, ignore_index=True)
    X_all = all_df[feature_names].to_numpy(dtype=np.float64)
    y_all = all_df["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
    groups_all = all_df["participant_id"].to_numpy(dtype=int)
    fixed_features = json.loads((ROOT / "ml" / "models" / "preprocessor.json").read_text(encoding="utf-8"))["feature_names"]
    fixed_indices = [feature_names.index(f) for f in fixed_features]
    X_fixed = X_all[:, fixed_indices]

    outer = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEED)
    fold_results = []
    oof_preds = {name: np.full(len(all_df), -1, dtype=int) for name in ("lr_fixed36", "lr_fold_feature_selection", "random_forest", "xgboost")}
    feature_stability = []
    nested_log = []
    outer_splits = list(outer.split(X_all, y_all, groups_all))
    for fold_idx, (tr_idx, te_idx) in enumerate(outer_splits, start=1):
        tr_groups = sorted(set(groups_all[tr_idx].tolist()))
        te_groups = sorted(set(groups_all[te_idx].tolist()))
        overlap = set(tr_groups) & set(te_groups)
        if overlap:
            raise RuntimeError(f"fold {fold_idx} participant overlap: {overlap}")
        X_tr, y_tr, g_tr = X_all[tr_idx], y_all[tr_idx], groups_all[tr_idx]
        X_te, y_te, g_te = X_all[te_idx], y_all[te_idx], groups_all[te_idx]
        fold_info = {
            "fold": fold_idx,
            "train_participants": tr_groups,
            "test_participants": te_groups,
            "n_train_windows": int(len(tr_idx)),
            "n_test_windows": int(len(te_idx)),
            "test_standing": int((y_te == 0).sum()),
            "test_walking": int((y_te == 1).sum()),
        }
        rng_seed = SEED + fold_idx

        best_alpha_fixed, alpha_scores = select_alpha_inner(X_tr[:, fixed_indices], y_tr, g_tr, FIXED_ALPHAS, rng_seed)
        model_fixed = make_lr(best_alpha_fixed["alpha"])
        model_fixed.fit(X_tr[:, fixed_indices], y_tr)
        pred_fixed = model_fixed.predict(X_te[:, fixed_indices])
        oof_preds["lr_fixed36"][te_idx] = pred_fixed
        m_fixed = metrics_from_predictions(y_te, pred_fixed)
        fold_results.append({
            "model_variant": "logistic_regression_fixed36",
            **fold_info,
            "selected_alpha": best_alpha_fixed["alpha"],
            "selected_k": 36,
            "feature_selection": "fixed original 36 features (not independent fold feature selection)",
            **{f"test_{k}": v for k, v in m_fixed.items() if isinstance(v, (int, float))},
            "test_confusion_matrix": m_fixed["confusion_matrix"]["matrix"],
        })

        best_subset, subset_scores = select_feature_subset_inner(X_tr, y_tr, g_tr, feature_names, rng_seed)
        full_for_rank = make_lr(best_subset["alpha"])
        full_for_rank.fit(X_tr, y_tr)
        coef = np.abs(full_for_rank.named_steps["lr"].coef_[0])
        full_order = [feature_names[i] for i in np.argsort(-coef)]
        chosen_features = full_order[:best_subset["k"]]
        chosen_idx = [feature_names.index(name) for name in chosen_features]
        model_selected = make_lr(best_subset["alpha"])
        model_selected.fit(X_tr[:, chosen_idx], y_tr)
        pred_selected = model_selected.predict(X_te[:, chosen_idx])
        oof_preds["lr_fold_feature_selection"][te_idx] = pred_selected
        m_selected = metrics_from_predictions(y_te, pred_selected)
        feature_stability.append({"fold": fold_idx, "selected_k": best_subset["k"], "selected_alpha": best_subset["alpha"], "features": chosen_features})
        fold_results.append({
            "model_variant": "logistic_regression_fold_feature_selection",
            **fold_info,
            "selected_alpha": best_subset["alpha"],
            "selected_k": best_subset["k"],
            "feature_selection": "nested inner StratifiedGroupKFold feature ranking and k/alpha selection inside outer train only",
            **{f"test_{k}": v for k, v in m_selected.items() if isinstance(v, (int, float))},
            "test_confusion_matrix": m_selected["confusion_matrix"]["matrix"],
        })
        nested_log.append({"fold": fold_idx, "fixed_alpha_scores": alpha_scores, "fixed_alpha_selected": best_alpha_fixed, "subset_scores": subset_scores, "subset_selected": best_subset})
        print(f"fold {fold_idx} LR done", flush=True)

        best_rf, rf_scores = nested_rf(X_tr, y_tr, g_tr, rng_seed)
        model_rf = RandomForestClassifier(n_estimators=best_rf["params"]["n_estimators"], max_depth=best_rf["params"]["max_depth"], min_samples_leaf=best_rf["params"]["min_samples_leaf"], class_weight="balanced_subsample", random_state=SEED, n_jobs=-1)
        model_rf.fit(X_tr, y_tr)
        pred_rf = model_rf.predict(X_te)
        oof_preds["random_forest"][te_idx] = pred_rf
        m_rf = metrics_from_predictions(y_te, pred_rf)
        fold_results.append({
            "model_variant": "random_forest",
            **fold_info,
            "selected_alpha": None,
            "selected_k": 49,
            "feature_selection": "fixed 49 features; nested inner hyperparameter selection",
            **{f"test_{k}": v for k, v in m_rf.items() if isinstance(v, (int, float))},
            "test_confusion_matrix": m_rf["confusion_matrix"]["matrix"],
        })
        nested_log[-1]["rf_scores"] = rf_scores
        nested_log[-1]["rf_selected"] = best_rf
        print(f"fold {fold_idx} RF done", flush=True)

        best_xgb, xgb_scores = nested_xgb(X_tr, y_tr, g_tr, rng_seed)
        pos_weight = float((y_tr == 0).sum()) / max(1, int((y_tr == 1).sum()))
        model_xgb = XGBClassifier(n_estimators=best_xgb["params"]["n_estimators"], max_depth=best_xgb["params"]["max_depth"], learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, scale_pos_weight=pos_weight, eval_metric="logloss", tree_method="hist", n_jobs=4, random_state=SEED)
        model_xgb.fit(X_tr, y_tr)
        pred_xgb = model_xgb.predict(X_te)
        oof_preds["xgboost"][te_idx] = pred_xgb
        m_xgb = metrics_from_predictions(y_te, pred_xgb)
        fold_results.append({
            "model_variant": "xgboost",
            **fold_info,
            "selected_alpha": None,
            "selected_k": 49,
            "feature_selection": "fixed 49 features; nested inner hyperparameter selection",
            **{f"test_{k}": v for k, v in m_xgb.items() if isinstance(v, (int, float))},
            "test_confusion_matrix": m_xgb["confusion_matrix"]["matrix"],
        })
        nested_log[-1]["xgb_scores"] = xgb_scores
        nested_log[-1]["xgb_selected"] = best_xgb
        print(f"fold {fold_idx} XGB done", flush=True)

    results_df = pd.DataFrame(fold_results)
    results_df.to_csv(OUT / "group5cv_fold_results.csv", index=False)
    summary_rows = []
    for variant, g in results_df.groupby("model_variant"):
        row = {"model_variant": variant, "n_folds": int(g["fold"].nunique())}
        for metric in ("test_accuracy", "test_balanced_accuracy", "test_macro_f1", "test_walking_precision", "test_walking_recall", "test_walking_f1", "test_standing_f1"):
            values = g[metric].astype(float)
            row[f"{metric}_mean"] = float(values.mean())
            row[f"{metric}_std"] = float(values.std(ddof=1))
            row[f"{metric}_min"] = float(values.min())
            row[f"{metric}_max"] = float(values.max())
        summary_rows.append(row)
    summary_df = pd.DataFrame(summary_rows)
    summary_df.to_csv(OUT / "group5cv_summary.csv", index=False)

    oof_payload = {}
    for name, pred in oof_preds.items():
        if np.any(pred < 0):
            raise RuntimeError(f"{name} OOF 예측 누락")
        m = metrics_from_predictions(y_all, pred)
        oof_payload[name] = m
        oof = all_df[["participant_id", "file", "segment_index", "window_index", "label", "start_time_sec", "end_time_sec", "original_split"]].copy()
        oof["pred_label"] = [INT_TO_LABEL[int(v)] for v in pred]
        oof.to_csv(OUT / f"group5cv_oof_{name}.csv", index=False)
    payload = {
        "method": "StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42), groups=participant_id across all 32 participants. All windows from one participant in exactly one fold.",
        "note": "All-32 participant cross-validation is additional analysis; it includes original test participants and must not be confused with the original independent test result.",
        "folds": results_df.to_dict(orient="records"),
        "summary": summary_rows,
        "oof_metrics": oof_payload,
        "nested_selection_log": nested_log,
        "feature_selection_stability": feature_stability,
        "elapsed_seconds": round(time.time() - started, 2),
        "seed": SEED,
    }
    (OUT / "group5cv_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(summary_df[["model_variant", "test_accuracy_mean", "test_accuracy_std", "test_macro_f1_mean", "test_macro_f1_std", "test_balanced_accuracy_mean"]].to_string(index=False))
    print(json.dumps({"oof": {k: {"accuracy": round(v["accuracy"], 6), "macro_f1": round(v["macro_f1"], 6), "balanced_accuracy": round(v["balanced_accuracy"], 6)} for k, v in oof_payload.items()}, "fold_test_participants": {r["fold"]: r["test_participants"] for r in results_df.drop_duplicates("fold")[["fold", "test_participants"]].to_dict(orient="records")}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

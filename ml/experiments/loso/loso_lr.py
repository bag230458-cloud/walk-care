from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.metrics_utils import LABELS, metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
OUT = ROOT / "ml" / "experiments" / "loso"
SEED = 42
ALPHAS = (0.1, 1.0, 10.0)
K_VALUES = (8, 16, 24, 36, 49)


def make_lr(alpha: float):
    return Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=alpha, max_iter=3000, solver="lbfgs", random_state=SEED))])


def metrics_or_none(y_true, y_pred):
    if len(np.unique(y_true)) < 2:
        return {
            "accuracy": float(np.mean(y_true == y_pred)) if len(y_true) else None,
            "balanced_accuracy": None,
            "macro_f1": None,
            "walking_precision": None,
            "walking_recall": None,
            "walking_f1": None,
            "standing_precision": None,
            "standing_recall": None,
            "standing_f1": None,
            "confusion_matrix": None,
            "note": "평가 참여자에게 두 클래스 중 하나가 없어 일부 지표 미확인",
        }
    return metrics_from_predictions(y_true, y_pred)


def select_lr_inner(X, y, groups, feature_names, seed):
    inner = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=seed)
    tr, va = next(iter(inner.split(X, y, groups)))
    scores = []
    for alpha in ALPHAS:
        full = make_lr(alpha)
        full.fit(X[tr], y[tr])
        coef = np.abs(full.named_steps["lr"].coef_[0])
        order = [feature_names[i] for i in np.argsort(-coef)]
        for k in K_VALUES:
            chosen = order[:k]
            idx = [feature_names.index(name) for name in chosen]
            model = make_lr(alpha)
            model.fit(X[tr][:, idx], y[tr])
            m = metrics_from_predictions(y[va], model.predict(X[va][:, idx]))
            scores.append({"alpha": alpha, "k": k, "mean_macro_f1": m["macro_f1"], "mean_balanced_accuracy": m["balanced_accuracy"], "mean_accuracy": m["accuracy"]})
    best = max(scores, key=lambda s: (s["mean_macro_f1"], s["mean_balanced_accuracy"], s["mean_accuracy"], -s["k"], -abs(np.log10(s["alpha"]))))
    return best, scores, {"inner_train_participants": sorted(set(groups[tr].tolist())), "inner_val_participants": sorted(set(groups[va].tolist())), "n_inner_train": int(len(tr)), "n_inner_val": int(len(va))}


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
    participants = sorted(set(groups_all.tolist()))

    lr_rows = []
    lr_oof = np.full(len(all_df), -1, dtype=int)
    lr_proba = np.full(len(all_df), np.nan, dtype=float)
    lr_selection = []
    xgb_rows = []
    xgb_oof = np.full(len(all_df), -1, dtype=int)
    xgb_proba = np.full(len(all_df), np.nan, dtype=float)
    XGB_CONFIGS = [
        {"n_estimators": 200, "max_depth": 4},
        {"n_estimators": 200, "max_depth": 6},
    ]
    for idx, held in enumerate(participants, start=1):
        te_idx = np.where(groups_all == held)[0]
        tr_idx = np.where(groups_all != held)[0]
        if set(groups_all[tr_idx].tolist()) & {held}:
            raise RuntimeError("LOSO participant overlap")
        X_tr, y_tr, g_tr = X_all[tr_idx], y_all[tr_idx], groups_all[tr_idx]
        X_te, y_te = X_all[te_idx], y_all[te_idx]
        seed = SEED + held
        best, scores, inner_info = select_lr_inner(X_tr, y_tr, g_tr, feature_names, seed)
        full_rank = make_lr(best["alpha"])
        full_rank.fit(X_tr, y_tr)
        coef = np.abs(full_rank.named_steps["lr"].coef_[0])
        order = [feature_names[i] for i in np.argsort(-coef)]
        chosen_features = order[: best["k"]]
        chosen_idx = [feature_names.index(name) for name in chosen_features]
        model = make_lr(best["alpha"])
        model.fit(X_tr[:, chosen_idx], y_tr)
        pred = model.predict(X_te[:, chosen_idx])
        proba = model.predict_proba(X_te[:, chosen_idx])[:, 1]
        lr_oof[te_idx] = pred
        lr_proba[te_idx] = proba
        m = metrics_or_none(y_te, pred)
        cm = m.get("confusion_matrix")
        lr_rows.append({
            "participant_id": held,
            "n_windows": int(len(te_idx)),
            "n_standing": int((y_te == 0).sum()),
            "n_walking": int((y_te == 1).sum()),
            "selected_alpha": best["alpha"],
            "selected_k": best["k"],
            "selected_features": chosen_features,
            "accuracy": m["accuracy"],
            "balanced_accuracy": m["balanced_accuracy"],
            "macro_f1": m["macro_f1"],
            "walking_precision": m["walking_precision"],
            "walking_recall": m["walking_recall"],
            "walking_f1": m["walking_f1"],
            "standing_precision": m["standing_precision"],
            "standing_recall": m["standing_recall"],
            "standing_f1": m["standing_f1"],
            "errors": int(np.sum(pred != y_te)),
            "false_positives": int(np.sum((y_te == 0) & (pred == 1))),
            "false_negatives": int(np.sum((y_te == 1) & (pred == 0))),
            "confusion_matrix": cm["matrix"] if cm else None,
        })
        lr_selection.append({"held_out": held, "inner": inner_info, "selected": best})

        inner = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=seed)
        tr_i, va_i = next(iter(inner.split(X_tr, y_tr, g_tr)))
        cfg_scores = []
        for cfg in XGB_CONFIGS:
            pos_weight = float((y_tr[tr_i] == 0).sum()) / max(1, int((y_tr[tr_i] == 1).sum()))
            xm = XGBClassifier(n_estimators=cfg["n_estimators"], max_depth=cfg["max_depth"], learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, scale_pos_weight=pos_weight, eval_metric="logloss", tree_method="hist", n_jobs=4, random_state=SEED)
            xm.fit(X_tr[tr_i], y_tr[tr_i])
            mm = metrics_from_predictions(y_tr[va_i], xm.predict(X_tr[va_i]))
            cfg_scores.append({"params": cfg, "inner_macro_f1": mm["macro_f1"], "inner_balanced_accuracy": mm["balanced_accuracy"], "inner_accuracy": mm["accuracy"]})
        best_x = max(cfg_scores, key=lambda s: (s["inner_macro_f1"], s["inner_balanced_accuracy"], s["inner_accuracy"]))
        pos_weight_all = float((y_tr == 0).sum()) / max(1, int((y_tr == 1).sum()))
        xmodel = XGBClassifier(n_estimators=best_x["params"]["n_estimators"], max_depth=best_x["params"]["max_depth"], learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, scale_pos_weight=pos_weight_all, eval_metric="logloss", tree_method="hist", n_jobs=4, random_state=SEED)
        xmodel.fit(X_tr, y_tr)
        xpred = xmodel.predict(X_te)
        xproba = xmodel.predict_proba(X_te)[:, 1]
        xgb_oof[te_idx] = xpred
        xgb_proba[te_idx] = xproba
        xm = metrics_or_none(y_te, xpred)
        xcm = xm.get("confusion_matrix")
        xgb_rows.append({
            "participant_id": held,
            "n_windows": int(len(te_idx)),
            "n_standing": int((y_te == 0).sum()),
            "n_walking": int((y_te == 1).sum()),
            "selected_params": best_x["params"],
            "accuracy": xm["accuracy"],
            "balanced_accuracy": xm["balanced_accuracy"],
            "macro_f1": xm["macro_f1"],
            "walking_precision": xm["walking_precision"],
            "walking_recall": xm["walking_recall"],
            "walking_f1": xm["walking_f1"],
            "standing_precision": xm["standing_precision"],
            "standing_recall": xm["standing_recall"],
            "standing_f1": xm["standing_f1"],
            "errors": int(np.sum(xpred != y_te)),
            "false_positives": int(np.sum((y_te == 0) & (xpred == 1))),
            "false_negatives": int(np.sum((y_te == 1) & (xpred == 0))),
            "confusion_matrix": xcm["matrix"] if xcm else None,
        })
        print(f"LOSO {idx}/32 held={held} lr_macro={m['macro_f1']} xgb_macro={xm['macro_f1']}", flush=True)

    lr_df = pd.DataFrame(lr_rows)
    xgb_df = pd.DataFrame(xgb_rows)
    lr_df.drop(columns=["selected_features"]).to_csv(OUT / "loso_lr_participants.csv", index=False)
    xgb_df.to_csv(OUT / "loso_xgb_participants.csv", index=False)
    (OUT / "loso_lr_feature_selection.json").write_text(json.dumps(lr_selection, ensure_ascii=False, indent=2), encoding="utf-8")
    oof_df = all_df[["participant_id", "file", "segment_index", "window_index", "label", "start_time_sec", "end_time_sec", "original_split"]].copy()
    oof_df["lr_pred_label"] = [({0: "standing", 1: "walking"}[int(v)] if v >= 0 else None) for v in lr_oof]
    oof_df["lr_prob_walking"] = lr_proba
    oof_df["xgb_pred_label"] = [({0: "standing", 1: "walking"}[int(v)] if v >= 0 else None) for v in xgb_oof]
    oof_df["xgb_prob_walking"] = xgb_proba
    oof_df.to_csv(OUT / "loso_oof_predictions.csv", index=False)

    def summarize(df: pd.DataFrame, name: str):
        metrics = ["accuracy", "balanced_accuracy", "macro_f1", "walking_precision", "walking_recall", "walking_f1", "standing_f1", "errors"]
        out = {}
        for metric in metrics:
            vals = df[metric].dropna().astype(float)
            out[metric] = {"mean_equal_weight": float(vals.mean()), "std_equal_weight": float(vals.std(ddof=1)), "min": float(vals.min()), "max": float(vals.max()), "n_valid": int(len(vals)), "n_missing": int(df[metric].isna().sum())}
        return out

    lr_summary = summarize(lr_df, "logistic_regression")
    xgb_summary = summarize(xgb_df, "xgboost")
    lr_oof_pred = lr_oof[y_all >= 0]
    lr_overall = metrics_from_predictions(y_all, lr_oof) if not np.any(lr_oof < 0) else None
    xgb_overall = metrics_from_predictions(y_all, xgb_oof) if not np.any(xgb_oof < 0) else None
    lowest = lr_df.sort_values(["macro_f1", "accuracy", "participant_id"], na_position="last").iloc[0]
    lowest_pid = int(lowest["participant_id"])
    lowest_mask = groups_all == lowest_pid
    lowest_analysis = {
        "participant_id": lowest_pid,
        "metrics": {k: (float(lowest[k]) if pd.notna(lowest[k]) else None) for k in ("accuracy", "balanced_accuracy", "macro_f1", "walking_precision", "walking_recall", "standing_recall", "errors", "false_positives", "false_negatives")},
        "n_windows": int(lowest["n_windows"]),
        "n_standing": int(lowest["n_standing"]),
        "n_walking": int(lowest["n_walking"]),
        "selected_alpha": float(lowest["selected_alpha"]),
        "selected_k": int(lowest["selected_k"]),
    }
    # feature deviation of lowest participant
    other_mask = ~lowest_mask
    deviations = []
    for name in feature_names:
        x = all_df.loc[lowest_mask, name].to_numpy(dtype=float)
        ref = all_df.loc[other_mask, name].to_numpy(dtype=float)
        ref_mean, ref_std = float(np.mean(ref)), float(np.std(ref))
        if ref_std > 1e-12:
            deviations.append({"feature": name, "lowest_mean": float(np.mean(x)), "other_mean": ref_mean, "other_std": ref_std, "z_difference": float((np.mean(x) - ref_mean) / ref_std)})
    deviations.sort(key=lambda r: abs(r["z_difference"]), reverse=True)
    lowest_analysis["largest_feature_deviations"] = deviations[:10]
    error_windows = oof_df[(oof_df["participant_id"] == lowest_pid) & (oof_df["lr_pred_label"] != oof_df["label"])]
    lowest_analysis["error_windows_sample"] = error_windows[["file", "segment_index", "window_index", "label", "lr_pred_label", "lr_prob_walking", "start_time_sec", "end_time_sec"]].head(20).to_dict(orient="records")
    weight_check = {
        "equal_weight_macro_f1_mean": lr_summary["macro_f1"]["mean_equal_weight"],
        "window_weighted_oof_macro_f1": lr_overall["macro_f1"] if lr_overall else None,
        "equal_weight_accuracy_mean": lr_summary["accuracy"]["mean_equal_weight"],
        "window_weighted_oof_accuracy": lr_overall["accuracy"] if lr_overall else None,
        "largest_participant_windows": int(lr_df.sort_values("n_windows", ascending=False).iloc[0]["n_windows"]),
        "smallest_participant_windows": int(lr_df.sort_values("n_windows", ascending=True).iloc[0]["n_windows"]),
        "participant_window_counts": lr_df.set_index("participant_id")["n_windows"].to_dict(),
        "note": "균등 가중 평균은 참여자 1명당 동일 가중, 전체 윈도우 기준 OOF 성능은 데이터가 많은 참여자의 영향이 큼",
    }
    payload = {
        "method": "Leave-One-Subject-Out (32 folds), 평가 참여자 1명 전체를 제외하고 나머지 31명만으로 내부 StratifiedGroupKFold(5)에서 alpha·특징 수(k)를 선택한 뒤 outer train 31명 전체로 재학습. 스케일링·특징 순위·하이퍼파라미터에 평가 참여자 미사용.",
        "seed": SEED,
        "elapsed_seconds": round(time.time() - started, 2),
        "logistic_regression_summary": lr_summary,
        "logistic_regression_oof": lr_overall,
        "xgboost_summary": xgb_summary,
        "xgboost_oof": xgb_overall,
        "xgboost_method_note": "XGBoost는 고정 49특징, 내부 validation으로 n_estimators/max_depth만 선택(평가 참여자 미사용).",
        "weight_check": weight_check,
        "lowest_participant": lowest_analysis,
    }
    (OUT / "loso_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"lr_summary": {k: lr_summary[k] for k in ("accuracy", "balanced_accuracy", "macro_f1", "errors")}, "lr_oof": {k: lr_overall[k] for k in ("accuracy", "balanced_accuracy", "macro_f1")} if lr_overall else None, "xgb_summary": {k: xgb_summary[k] for k in ("accuracy", "balanced_accuracy", "macro_f1")}, "weight_check": weight_check, "lowest": lowest_analysis}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

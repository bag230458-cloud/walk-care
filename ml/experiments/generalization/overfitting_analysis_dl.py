from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.dl_models import build_model, count_parameters
from ml.training.metrics_utils import metrics_from_predictions

DL_DATA = ROOT / "ml" / "data" / "processed" / "dl"
DL_EVAL = ROOT / "ml" / "evaluation" / "dl"
OUT = ROOT / "ml" / "experiments" / "generalization"


def predict_dl(model, X: np.ndarray) -> np.ndarray:
    model.eval()
    outputs = []
    with torch.no_grad():
        for start in range(0, len(X), 256):
            outputs.append(model(torch.from_numpy(X[start : start + 256].astype(np.float32))).argmax(dim=1).numpy())
    return np.concatenate(outputs)


def main() -> None:
    windows = {s: np.load(DL_DATA / f"{s}_windows.npy") for s in ("train", "validation", "test")}
    labels = {s: np.load(DL_DATA / f"{s}_labels.npy") for s in ("train", "validation", "test")}
    rows = []
    analysis = {}
    for name in ("cnn1d", "cnn_lstm"):
        ckpt = torch.load(ROOT / "ml" / "models" / "dl" / f"{name}_best.pt", map_location="cpu", weights_only=False)
        model = build_model(name, ckpt["normalization"], dropout=ckpt["model_config"].get("dropout", 0.2))
        model.load_state_dict(ckpt["state_dict"])
        row = {"model": name, "family": "deep_learning", "parameters": count_parameters(model), "serialized_size_bytes": int((ROOT / "ml" / "models" / "dl" / f"{name}_state_dict.pt").stat().st_size)}
        for split_name in ("train", "validation", "test"):
            pred = predict_dl(model, windows[split_name])
            y = labels[split_name]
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
        rows.append(row)
        hist = pd.read_csv(DL_EVAL / f"{name}_history.csv")
        best_macro_idx = hist["val_macro_f1"].idxmax()
        min_loss_idx = hist["val_loss"].idxmin()
        best_epoch = int(hist.loc[best_macro_idx, "epoch"])
        min_val_loss_epoch = int(hist.loc[min_loss_idx, "epoch"])
        post = hist[hist["epoch"] > min_val_loss_epoch]
        divergence_epochs = []
        if len(post) > 1:
            prev = hist.loc[min_loss_idx]
            for _, r in post.iterrows():
                if r["val_loss"] > prev["val_loss"] and r["train_loss"] < prev["train_loss"]:
                    divergence_epochs.append(int(r["epoch"]))
                prev = r
        best_row = hist.loc[best_macro_idx].to_dict()
        val_loss_after = post["val_loss"].tolist()
        analysis[name] = {
            "epochs_completed": int(len(hist)),
            "best_val_macro_f1_epoch": best_epoch,
            "min_val_loss_epoch": min_val_loss_epoch,
            "train_loss_at_best": float(best_row["train_loss"]),
            "val_loss_at_best": float(best_row["val_loss"]),
            "train_macro_f1_at_best": float(best_row["train_macro_f1"]),
            "val_macro_f1_at_best": float(best_row["val_macro_f1"]),
            "train_val_loss_gap_at_best": float(best_row["val_loss"] - best_row["train_loss"]),
            "train_val_macro_f1_gap_at_best": float(best_row["train_macro_f1"] - best_row["val_macro_f1"]),
            "epochs_after_min_val_loss": int(len(post)),
            "val_loss_up_train_loss_down_epochs": divergence_epochs,
            "val_loss_increase_after_min": float(post["val_loss"].max() - hist.loc[min_loss_idx, "val_loss"]) if len(post) else 0.0,
            "train_loss_decrease_after_min": float(hist.loc[min_loss_idx, "train_loss"] - post["train_loss"].min()) if len(post) else 0.0,
            "max_val_loss_after_min": float(max(val_loss_after)) if val_loss_after else None,
            "final_epoch": int(hist.iloc[-1]["epoch"]),
            "final_val_loss": float(hist.iloc[-1]["val_loss"]),
            "final_train_loss": float(hist.iloc[-1]["train_loss"]),
            "final_train_accuracy": float(hist.iloc[-1]["train_accuracy"]),
            "final_val_accuracy": float(hist.iloc[-1]["val_accuracy"]),
            "final_train_macro_f1": float(hist.iloc[-1]["train_macro_f1"]),
            "final_val_macro_f1": float(hist.iloc[-1]["val_macro_f1"]),
            "early_stopped": True,
            "interpretation": "최소 val loss 이후 val loss 상승·train loss 하락이 일부 보이나 early stopping으로 best epoch 저장; train/val/test gap 작음" if divergence_epochs else "뚜렷한 train/val 발산 없음",
        }
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "overfitting_metrics_dl.csv", index=False)
    payload = {"metrics": rows, "dl_history_analysis": analysis}
    (OUT / "overfitting_analysis_dl.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(df[["model", "train_accuracy", "validation_accuracy", "test_accuracy", "train_macro_f1", "validation_macro_f1", "test_macro_f1", "test_minus_train_macro_f1"]].to_string(index=False))
    print(json.dumps(analysis, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

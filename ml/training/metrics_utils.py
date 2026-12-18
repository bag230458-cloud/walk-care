from __future__ import annotations

import numpy as np
from sklearn.metrics import accuracy_score, balanced_accuracy_score, classification_report, confusion_matrix, f1_score, precision_score, recall_score

LABELS = ["standing", "walking"]
LABEL_TO_INT = {"standing": 0, "walking": 1}
INT_TO_LABEL = {0: "standing", 1: "walking"}


def metrics_from_predictions(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    report = classification_report(y_true, y_pred, labels=[0, 1], target_names=LABELS, output_dict=True, zero_division=0)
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

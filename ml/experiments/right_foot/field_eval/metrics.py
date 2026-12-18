"""혼동행렬·분류 지표·이벤트 지표 유틸리티 (field_eval).

지표가 정의되지 않거나 정답이 불충분한 경우 숫자를 0으로 채우지 않고 None과 사유를 남긴다.
"""
from __future__ import annotations

from typing import Any, Iterable

LABELS = ("standing", "walking")


def _safe_div(a: float, b: float) -> float | None:
    return float(a) / float(b) if b else None


def classification_metrics(y_true: Iterable[str], y_pred: Iterable[str], *, require_both_true_classes_for_macro_f1: bool = True) -> dict[str, Any]:
    """분류된(보류 제외) 표본의 혼동행렬과 지표를 계산한다.

    y_true/y_pred는 'standing'/'walking'만 포함해야 한다.
    행=true, 열=pred 순서는 [standing, walking]이다.
    """
    yt = list(y_true)
    yp = list(y_pred)
    n = len(yt)
    if n != len(yp):
        raise ValueError("y_true와 y_pred 길이가 다릅니다.")
    bad = [v for v in yt + yp if v not in LABELS]
    if bad:
        raise ValueError(f"알 수 없는 라벨: {sorted(set(bad))}")
    matrix = [[0, 0], [0, 0]]
    idx = {"standing": 0, "walking": 1}
    for t, p in zip(yt, yp):
        matrix[idx[t]][idx[p]] += 1
    tn, fp = matrix[0][0], matrix[0][1]
    fn, tp = matrix[1][0], matrix[1][1]
    support = {"standing": tn + fp, "walking": fn + tp}
    predicted = {"standing": tn + fn, "walking": fp + tp}
    reasons: dict[str, str] = {}
    if n == 0:
        return {
            "denominator_classified": 0, "accuracy": None, "balanced_accuracy": None, "macro_f1": None,
            "walking_precision": None, "walking_recall": None, "walking_f1": None,
            "standing_precision": None, "standing_recall": None, "standing_f1": None,
            "confusion_matrix": {"labels": list(LABELS), "matrix": matrix, "tn": tn, "fp": fp, "fn": fn, "tp": tp},
            "true_counts": support, "predicted_counts": predicted,
            "null_reasons": {"all": "no_classified_windows"},
        }
    accuracy = float((tn + tp) / n)
    precision = {"standing": _safe_div(tn, tn + fn), "walking": _safe_div(tp, tp + fp)}
    recall = {"standing": _safe_div(tn, tn + fp), "walking": _safe_div(tp, tp + fn)}
    f1: dict[str, float | None] = {}
    for c in LABELS:
        p, r = precision[c], recall[c]
        if support[c] == 0:
            f1[c] = None
            reasons[f"{c}_f1"] = f"no_true_{c}_in_classified_windows"
        elif predicted[c] == 0:
            # 정답 클래스는 있으나 모델이 한 번도 그 클래스로 예측하지 않은 경우: F1 기여는 0 (sklearn zero_division=0과 동일)
            f1[c] = 0.0
            reasons[f"{c}_precision"] = f"no_predicted_{c}_among_classified_windows"
            if p is None:
                pass
        elif p is None or r is None:
            f1[c] = None
        elif p + r == 0:
            f1[c] = 0.0
        else:
            f1[c] = 2 * p * r / (p + r)
        if recall[c] is None:
            reasons[f"{c}_recall"] = f"no_true_{c}_in_classified_windows"
    missing_true = [c for c in LABELS if support[c] == 0]
    if missing_true:
        reasons["macro_f1"] = "missing_true_class_in_classified_windows:" + ",".join(missing_true)
        macro_f1 = None
    elif f1["standing"] is None or f1["walking"] is None:
        reasons["macro_f1"] = "class_f1_undefined"
        macro_f1 = None
    else:
        macro_f1 = float((f1["standing"] + f1["walking"]) / 2)
    if missing_true or recall["standing"] is None or recall["walking"] is None:
        balanced = None
        reasons["balanced_accuracy"] = "missing_true_class_in_classified_windows"
    else:
        balanced = float((recall["standing"] + recall["walking"]) / 2)
    out = {
        "denominator_classified": n,
        "accuracy": accuracy,
        "balanced_accuracy": balanced,
        "macro_f1": macro_f1,
        "walking_precision": precision["walking"], "walking_recall": recall["walking"], "walking_f1": f1["walking"],
        "standing_precision": precision["standing"], "standing_recall": recall["standing"], "standing_f1": f1["standing"],
        "confusion_matrix": {"labels": list(LABELS), "matrix": matrix, "tn": tn, "fp": fp, "fn": fn, "tp": tp},
        "true_counts": support, "predicted_counts": predicted,
        "null_reasons": reasons,
    }
    return out


def finite_or_none(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f

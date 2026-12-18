"""관찰 라벨 매칭, 모델 추론 결과 집계, 독립 정답 기반 지표·전환 이벤트 계산."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np

from .config import ALL_MODELS, COMPARISON_MODEL, LABELS, MODEL_DISPLAY, PRIMARY_MODELS, ROLE_BY_MODEL, THRESHOLD
from .metrics import classification_metrics, finite_or_none
from .models import decision_records, probabilities_for_all_models


def _none_metrics_reason(reason: str) -> dict[str, Any]:
    return {
        "available": False, "reason": reason,
        "stable_labeled_model_valid_windows": None, "classified_windows": None, "hold_windows": None, "hold_rate": None,
        "accuracy": None, "balanced_accuracy": None, "macro_f1": None, "confusion_matrix": None,
        "true_label_counts": None, "predicted_label_counts": None,
        "walking_precision": None, "walking_recall": None, "walking_f1": None,
        "standing_precision": None, "standing_recall": None, "standing_f1": None,
    }


def label_windows(windows: list[dict[str, Any]], confirmed_labels: list[dict[str, Any]]) -> None:
    """[start,end) 관찰 구간과 창 coverage [grid_start, grid_start+2000)의 관계를 분류한다.

    - stable_labeled: 창 전체가 정확히 하나의 확정 관찰 구간 안에 들어옴.
    - transition_boundary: 확정 구간과 겹치지만 경계를 걸치거나 두 구간 이상에 걸침.
    - unlabeled_outside_confirmed_segments: 확정 관찰 구간과 겹치지 않음.
    """
    for w in windows:
        ws, we = float(w["grid_start_ms"]), float(w["window_end_ms"])
        overlaps = [s for s in confirmed_labels if float(s["segment_start_ms"]) < we and float(s["segment_end_ms"]) > ws]
        w["overlapped_segment_ids"] = [s["segment_id"] for s in overlaps]
        w["true_label"] = None
        w["matched_segment_id"] = None
        w["gait_type_observed"] = None
        w["label_reason"] = None
        if not overlaps:
            w["label_status"] = "unlabeled_outside_confirmed_segments"
            continue
        if len(overlaps) == 1:
            s = overlaps[0]
            if ws >= float(s["segment_start_ms"]) - 1e-9 and we <= float(s["segment_end_ms"]) + 1e-9:
                w["label_status"] = "stable_labeled"
                w["true_label"] = s["observed_action"]
                w["matched_segment_id"] = s["segment_id"]
                w["gait_type_observed"] = s["gait_type_observed"]
                continue
        w["label_status"] = "transition_boundary"
        w["label_reason"] = "window_crosses_confirmed_segment_boundary_or_partial_overlap"


def apply_model_predictions(windows: list[dict[str, Any]], models: dict[str, Any]) -> None:
    """입력이 유효한 창에만 세 모델을 실행한다. 입력 불량 창은 model hold와 구분해 not_run으로 남긴다."""
    valid = [w for w in windows if w["input_status"] == "valid"]
    for w in windows:
        w["model_predictions"] = {}
        if w["input_status"] != "valid":
            for key in ALL_MODELS:
                w["model_predictions"][key] = {
                    "prob_standing": None, "prob_walking": None, "argmax_label": None, "confidence": None,
                    "prediction_status": "not_run_input_invalid", "label": None, "hold_reason": None,
                }
    if not valid:
        return
    w6 = np.stack([w["window6"] for w in valid], axis=0).astype(np.float32)
    probs_by_model = probabilities_for_all_models(models["models"], w6)
    for key in ALL_MODELS:
        recs = decision_records(probs_by_model[key], threshold=THRESHOLD)
        if len(recs) != len(valid):
            raise RuntimeError("prediction count mismatch")
        for w, rec in zip(valid, recs):
            w["model_predictions"][key] = rec


def _rate_or_none(num: int, den: int) -> float | None:
    return float(num) / float(den) if den else None


def pairwise_disagreement(windows: list[dict[str, Any]], a: str, b: str) -> dict[str, Any]:
    valid = [w for w in windows if w["input_status"] == "valid"]
    both_classified = 0
    agree = 0
    disagree = 0
    both_hold = 0
    a_hold = b_hold = either_hold = 0
    for w in valid:
        pa, pb = w["model_predictions"][a], w["model_predictions"][b]
        ah, bh = pa["prediction_status"] == "hold", pb["prediction_status"] == "hold"
        a_hold += int(ah); b_hold += int(bh); both_hold += int(ah and bh); either_hold += int(ah or bh)
        if not ah and not bh:
            both_classified += 1
            if pa["label"] == pb["label"]:
                agree += 1
            else:
                disagree += 1
    return {
        "models": [a, b], "input_valid_windows": len(valid),
        "both_classified": both_classified, "agree": agree, "disagree": disagree,
        "disagreement_rate_among_both_classified": _rate_or_none(disagree, both_classified),
        "both_hold": both_hold, "a_hold": a_hold, "b_hold": b_hold, "either_hold": either_hold,
        "hold_rate_a": _rate_or_none(a_hold, len(valid)), "hold_rate_b": _rate_or_none(b_hold, len(valid)),
    }


def disagreement_summary(windows: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [w for w in windows if w["input_status"] == "valid"]
    hold_counts = {k: sum(1 for w in valid if w["model_predictions"][k]["prediction_status"] == "hold") for k in ALL_MODELS}
    input_invalid = sum(1 for w in windows if w["input_status"] != "valid")
    out = {
        "scope": "all_input_valid_windows",
        "input_valid_windows": len(valid),
        "input_invalid_windows": input_invalid,
        "hold_counts_among_input_valid": hold_counts,
        "hold_rates_among_input_valid": {k: _rate_or_none(hold_counts[k], len(valid)) for k in ALL_MODELS},
        "pairs": {
            "primary_6ch_vs_2ch": pairwise_disagreement(windows, "right_6ch_cnn_lstm", "right_2ch_mag_cnn_lstm"),
            "comparison_6ch_vs_1d": pairwise_disagreement(windows, "right_6ch_cnn_lstm", "right_1d_cnn"),
        },
        "note": "입력 불량(input invalid) 창은 모델에 넣지 않아 이 집계의 분모에서 별도이며, model hold(저신뢰도)와 구분한다.",
    }
    stable = [w for w in windows if w.get("label_status") == "stable_labeled"]
    if stable:
        out["stable_labeled_valid_only"] = {
            "input_valid_windows": sum(1 for w in stable if w["input_status"] == "valid"),
            "primary_6ch_vs_2ch": pairwise_disagreement(stable, "right_6ch_cnn_lstm", "right_2ch_mag_cnn_lstm"),
            "comparison_6ch_vs_1d": pairwise_disagreement(stable, "right_6ch_cnn_lstm", "right_1d_cnn"),
        }
    return out


def stable_labeled_counts(windows: list[dict[str, Any]]) -> dict[str, Any]:
    stable = [w for w in windows if w.get("label_status") == "stable_labeled"]
    valid = [w for w in stable if w["input_status"] == "valid"]
    by_true = {c: sum(1 for w in valid if w["true_label"] == c) for c in LABELS}
    return {
        "stable_labeled_candidate_windows": len(stable),
        "stable_labeled_input_valid_windows": len(valid),
        "stable_labeled_input_invalid_windows": len(stable) - len(valid),
        "by_true_label_input_valid": by_true,
        "transition_boundary_windows": sum(1 for w in windows if w.get("label_status") == "transition_boundary"),
        "unlabeled_windows": sum(1 for w in windows if w.get("label_status", "").startswith("unlabeled")),
    }


def stable_classification_metrics(windows: list[dict[str, Any]], model_key: str, confirmed_labels: list[dict[str, Any]]) -> dict[str, Any]:
    if not confirmed_labels:
        return {**_none_metrics_reason("no_confirmed_independent_labels"), "role": ROLE_BY_MODEL[model_key], "hold_rule": "max(prob_standing, prob_walking) < 0.70 -> hold, excluded from confusion/F1"}
    stable_candidates = [w for w in windows if w.get("label_status") == "stable_labeled"]
    stable_valid = [w for w in stable_candidates if w["input_status"] == "valid"]
    if not stable_valid:
        return {
            **_none_metrics_reason("no_stable_labeled_windows_with_valid_model_input"), "role": ROLE_BY_MODEL[model_key],
            "stable_labeled_candidate_windows": len(stable_candidates),
            "stable_labeled_input_invalid_windows": len(stable_candidates),
            "hold_rule": "max(prob_standing, prob_walking) < 0.70 -> hold, excluded from confusion/F1",
        }
    entries = [(w, w["model_predictions"][model_key]) for w in stable_valid]
    held = [(w, p) for w, p in entries if p["prediction_status"] == "hold"]
    classified = [(w, p) for w, p in entries if p["prediction_status"] == "predicted"]
    metrics = classification_metrics([w["true_label"] for w, _ in classified], [p["label"] for _, p in classified])
    out = {
        "available": True,
        "role": ROLE_BY_MODEL[model_key],
        "denominator_definition": "stable_labeled windows with valid model input; confusion/accuracy/macro F1 use classified (non-hold) windows; hold_rate denominator = stable_labeled model-valid windows",
        "hold_rule": "max(prob_standing, prob_walking) < 0.70 -> hold; otherwise argmax (walking if prob_walking >= prob_standing)",
        "stable_labeled_candidate_windows": len(stable_candidates),
        "stable_labeled_input_invalid_windows": len(stable_candidates) - len(stable_valid),
        "stable_labeled_model_valid_windows": len(stable_valid),
        "classified_windows": len(classified),
        "hold_windows": len(held),
        "hold_rate": _rate_or_none(len(held), len(stable_valid)),
        "hold_rate_denominator": len(stable_valid),
        **metrics,
    }
    if len(classified) == 0:
        out["reason"] = "all_stable_labeled_model_valid_windows_held"
    elif metrics.get("macro_f1") is None:
        out["metric_notes"] = metrics.get("null_reasons", {})
    return out


def _walking_gait_detection(windows: list[dict[str, Any]], model_key: str, confirmed_labels: list[dict[str, Any]], gait_type: str) -> dict[str, Any]:
    segs = [s for s in confirmed_labels if s["observed_action"] == "walking" and s["gait_type_observed"] == gait_type]
    if not segs:
        return {"gait_type": gait_type, "confirmed_segments": 0, "assessable_segments": 0, "detected_segments": 0, "missed_segments": 0, "detection_rate": None, "reason": "no_confirmed_segments_for_gait_type"}
    details = []
    detected = 0
    assessable = 0
    for s in segs:
        sid = s["segment_id"]
        cand = [w for w in windows if w["input_status"] == "valid" and w.get("label_status") == "stable_labeled" and w.get("matched_segment_id") == sid]
        if not cand:
            details.append({"segment_id": sid, "assessable": False, "detected": None, "reason": "no_stable_valid_windows_in_segment"})
            continue
        assessable += 1
        hit = any(w["model_predictions"][model_key]["prediction_status"] == "predicted" and w["model_predictions"][model_key]["label"] == "walking" for w in cand)
        detected += int(hit)
        details.append({"segment_id": sid, "assessable": True, "detected": bool(hit), "stable_valid_windows": len(cand)})
    return {
        "gait_type": gait_type, "confirmed_segments": len(segs), "assessable_segments": assessable,
        "detected_segments": detected, "missed_segments": assessable - detected,
        "detection_rate": _rate_or_none(detected, assessable),
        "reason": None if assessable > 0 else "no_assessable_walking_segments_for_gait_type",
        "definition": "confirmed walking segment with gait_type_observed; detected if at least one stable labeled input-valid window inside segment is classified walking (hold does not count). detection_rate denominator = assessable segments with at least one stable valid window.",
        "segments": details,
    }


def walking_gait_detection(windows: list[dict[str, Any]], model_key: str, confirmed_labels: list[dict[str, Any]]) -> dict[str, Any]:
    if not confirmed_labels:
        return {"available": False, "reason": "no_confirmed_independent_labels", "normal_walk": None, "slow_walk": None}
    walking = [s for s in confirmed_labels if s["observed_action"] == "walking"]
    untyped = [s["segment_id"] for s in walking if s["gait_type_observed"] not in ("normal_walk", "slow_walk")]
    return {
        "available": True,
        "normal_walk": _walking_gait_detection(windows, model_key, confirmed_labels, "normal_walk"),
        "slow_walk": _walking_gait_detection(windows, model_key, confirmed_labels, "slow_walk"),
        "walking_segments_without_confirmed_gait_type": untyped,
        "walking_segments_without_confirmed_gait_type_count": len(untyped),
    }


def build_confirmed_transition_events(confirmed_labels: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(confirmed_labels, key=lambda s: s["segment_start_ms"])
    events: list[dict[str, Any]] = []
    unconfirmed_boundaries: list[dict[str, Any]] = []
    for prev, nxt in zip(ordered, ordered[1:]):
        if prev["observed_action"] == nxt["observed_action"]:
            continue
        if abs(float(prev["segment_end_ms"]) - float(nxt["segment_start_ms"])) <= 1e-6:
            events.append({
                "event_id": f"{prev['segment_id']}_to_{nxt['segment_id']}",
                "from_action": prev["observed_action"], "to_action": nxt["observed_action"],
                "transition_type": f"{prev['observed_action']}_to_{nxt['observed_action']}",
                "boundary_ms": float(nxt["segment_start_ms"]),
                "from_segment_id": prev["segment_id"], "to_segment_id": nxt["segment_id"],
                "destination_segment_start_ms": float(nxt["segment_start_ms"]),
                "destination_segment_end_ms": float(nxt["segment_end_ms"]),
            })
        else:
            unconfirmed_boundaries.append({
                "from_segment_id": prev["segment_id"], "to_segment_id": nxt["segment_id"],
                "from_end_ms": prev["segment_end_ms"], "to_start_ms": nxt["segment_start_ms"],
                "reason": "confirmed_segments_not_contiguous_gap_or_unconfirmed_interval",
            })
    return {"events": events, "unconfirmed_boundaries": unconfirmed_boundaries}


def _evaluate_event_group(windows: list[dict[str, Any]], model_key: str, events: list[dict[str, Any]], label: str) -> dict[str, Any]:
    if not events:
        return {"label": label, "confirmed_events": 0, "assessable_events": 0, "detected_events": 0, "missed_events": 0, "not_assessable_events": 0, "detection_rate": None, "mean_delay_sec": None, "median_delay_sec": None, "reason": "no_confirmed_events", "events": []}
    details = []
    detected = missed = assessable = 0
    delays: list[float] = []
    for ev in events:
        b = ev["boundary_ms"]
        dest_end = ev["destination_segment_end_ms"]
        # 창 끝(coverage end exclusive)이 전환 경계 이후이면서 도착 동작 구간 끝 이하인 유효 입력 창만 검색한다.
        cand = [w for w in windows if w["input_status"] == "valid" and b < w["window_end_ms"] <= dest_end + 1e-9]
        cand.sort(key=lambda w: (w["window_end_ms"], w["window_index"]))
        if not cand:
            not_assessable = True
            details.append({"event_id": ev["event_id"], "boundary_ms": b, "to_action": ev["to_action"], "assessable": False, "detected": None, "delay_sec": None, "reason": "no_input_valid_window_ending_in_destination_segment"})
            continue
        assessable += 1
        hit = None
        for w in cand:
            p = w["model_predictions"][model_key]
            if p["prediction_status"] == "predicted" and p["label"] == ev["to_action"]:
                hit = w
                break
        if hit is None:
            missed += 1
            details.append({"event_id": ev["event_id"], "boundary_ms": b, "to_action": ev["to_action"], "assessable": True, "detected": False, "delay_sec": None, "reason": "no_predicted_destination_label_before_destination_segment_end"})
        else:
            detected += 1
            delay = float((hit["window_end_ms"] - b) / 1000.0)
            delays.append(delay)
            details.append({"event_id": ev["event_id"], "boundary_ms": b, "to_action": ev["to_action"], "assessable": True, "detected": True, "delay_sec": delay, "detected_at_window_index": hit["window_index"], "detected_window_end_ms": hit["window_end_ms"], "detected_window_label_status": hit.get("label_status")})
    out = {
        "label": label, "confirmed_events": len(events), "assessable_events": assessable, "detected_events": detected,
        "missed_events": missed, "not_assessable_events": len(events) - assessable,
        "detection_rate": _rate_or_none(detected, assessable),
        "mean_delay_sec": float(np.mean(delays)) if delays else None,
        "median_delay_sec": float(np.median(delays)) if delays else None,
        "definition": "verified transition = adjacent confirmed observation segments with opposite actions and exactly contiguous boundary (prev.end == next.start). Search windows with valid model input whose window coverage end (grid_start+2000ms) is > boundary and <= destination segment end; first window whose classified (non-hold) label equals destination action gives delay=(window_end-boundary)/1000. Held windows do not count as detection. Events with no valid candidate window are not_assessable, not missed.",
        "delay_reference": "window_end_ms = grid_start_ms + 2000ms (exclusive coverage end)",
        "events": details,
    }
    if not delays:
        out["delay_reason"] = "no_detected_events" if assessable > 0 else "no_assessable_events"
    if assessable == 0:
        out["reason"] = "no_assessable_events"
    return out


def transition_evaluation(windows: list[dict[str, Any]], model_key: str, confirmed_labels: list[dict[str, Any]]) -> dict[str, Any]:
    if not confirmed_labels:
        return {"available": False, "reason": "no_confirmed_independent_labels", "start_transitions": None, "stop_transitions": None, "all_transitions": None, "unconfirmed_boundaries": []}
    built = build_confirmed_transition_events(confirmed_labels)
    events = built["events"]
    starts = [e for e in events if e["transition_type"] == "standing_to_walking"]
    stops = [e for e in events if e["transition_type"] == "walking_to_standing"]
    return {
        "available": True,
        "definition_note": "confirmed labels가 인접(경계 동일)하고 관찰 동작이 바뀌는 경우만 전환 이벤트로 인정한다. 간격이 있거나 미확정 구간이 끼면 미확정 경계로만 기록한다.",
        "start_transitions": _evaluate_event_group(windows, model_key, starts, "standing_to_walking (시작)"),
        "stop_transitions": _evaluate_event_group(windows, model_key, stops, "walking_to_standing (정지)"),
        "all_transitions": _evaluate_event_group(windows, model_key, events, "all_confirmed_transitions"),
        "unconfirmed_boundaries": built["unconfirmed_boundaries"],
    }


def per_model_metrics(windows: list[dict[str, Any]], confirmed_labels: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    for key in ALL_MODELS:
        out[key] = {
            "display_name": MODEL_DISPLAY[key], "role": ROLE_BY_MODEL[key],
            "stable_classification": stable_classification_metrics(windows, key, confirmed_labels),
            "walking_gait_detection": walking_gait_detection(windows, key, confirmed_labels),
            "transitions": transition_evaluation(windows, key, confirmed_labels),
        }
    return out


def flatten_window_for_csv(w: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {
        "window_index": w["window_index"], "epoch_index": w["epoch_index"],
        "grid_start_ms": w["grid_start_ms"], "grid_end_sample_ms": w["grid_end_sample_ms"], "window_end_ms": w["window_end_ms"],
        "start_rel_sec": w["start_rel_sec"], "end_rel_sec": w["end_rel_sec"],
        "actual_first_ms": w["actual_first_ms"], "actual_last_ms": w["actual_last_ms"], "max_abs_jitter_ms": w["max_abs_jitter_ms"],
        "input_status": w["input_status"], "input_qc_reasons": "|".join(w.get("input_qc_reasons") or []),
        "label_status": w.get("label_status", "unlabeled_no_confirmed_observations"),
        "true_label": w.get("true_label") if w.get("true_label") is not None else "",
        "matched_segment_id": w.get("matched_segment_id") or "",
        "gait_type_observed": w.get("gait_type_observed") or "",
        "overlapped_segment_ids": "|".join(w.get("overlapped_segment_ids") or []),
    }
    for key in ALL_MODELS:
        p = w["model_predictions"][key]
        row.update({
            f"{key}_prob_standing": "" if p["prob_standing"] is None else p["prob_standing"],
            f"{key}_prob_walking": "" if p["prob_walking"] is None else p["prob_walking"],
            f"{key}_argmax_label": "" if p["argmax_label"] is None else p["argmax_label"],
            f"{key}_confidence": "" if p["confidence"] is None else p["confidence"],
            f"{key}_prediction_status": p["prediction_status"],
            f"{key}_label": "" if p["label"] is None else p["label"],
            f"{key}_hold_reason": "" if p["hold_reason"] is None else p["hold_reason"],
        })
    return row


def write_window_predictions_csv(windows: list[dict[str, Any]], path: Path) -> None:
    if not windows:
        fieldnames = ["window_index", "epoch_index", "grid_start_ms", "grid_end_sample_ms", "window_end_ms", "start_rel_sec", "end_rel_sec", "actual_first_ms", "actual_last_ms", "max_abs_jitter_ms", "input_status", "input_qc_reasons", "label_status", "true_label", "matched_segment_id", "gait_type_observed", "overlapped_segment_ids"]
        for key in ALL_MODELS:
            fieldnames += [f"{key}_{suffix}" for suffix in ("prob_standing", "prob_walking", "argmax_label", "confidence", "prediction_status", "label", "hold_reason")]
    else:
        fieldnames = list(flatten_window_for_csv(windows[0]).keys())
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader()
        for win in windows:
            w.writerow(flatten_window_for_csv(win))

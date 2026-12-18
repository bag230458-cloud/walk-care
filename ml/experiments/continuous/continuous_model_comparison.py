from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from xgboost import XGBClassifier

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from app.ml_model import ModelRunner
from ml.experiments.continuous.continuous_stream import RAW_DATA, USECOLS, prepare_signals, window_array
from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
OUT = ROOT / "ml" / "experiments" / "continuous"
MODEL_JSON = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"
XGB_JSON = ROOT / "ml" / "models" / "xgb_imu_v1.json"
ONNX_1D = ROOT / "ml" / "models" / "dl" / "cnn1d.onnx"
ONNX_LSTM = ROOT / "ml" / "models" / "dl" / "cnn_lstm.onnx"
THRESHOLD = 0.70


def softmax(logits):
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


def contiguous_runs(activity):
    runs = []
    start = 0
    for idx in range(1, len(activity) + 1):
        if idx == len(activity) or activity[idx] != activity[start]:
            runs.append((start, idx, int(activity[start])))
            start = idx
    return runs


def main() -> None:
    split = json.loads((PROCESSED / "split.json").read_text(encoding="utf-8"))
    test_participants = set(split["test_participants"])
    runner = ModelRunner(str(MODEL_JSON))
    lr_features = runner.imu_feature_names
    feature_meta = json.loads((PROCESSED / "dataset_metadata.json").read_text(encoding="utf-8"))
    xgb_features = feature_meta["feature_names"]
    xgb_model = XGBClassifier()
    xgb_model.load_model(str(XGB_JSON))
    import onnxruntime as ort
    sess_1d = ort.InferenceSession(str(ONNX_1D), providers=["CPUExecutionProvider"])
    sess_lstm = ort.InferenceSession(str(ONNX_LSTM), providers=["CPUExecutionProvider"])
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    rows = []
    activity_map = {}
    scenario_ranges = {}
    inference_time = {k: [] for k in ("lr", "xgb", "cnn1d", "cnn_lstm", "feature_extraction")}
    for path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(path.parent.name)
        if pid not in test_participants:
            continue
        df = pd.read_csv(path, usecols=USECOLS, skipinitialspace=True)
        ts = df["Timestamp"].to_numpy(dtype=float)
        act_raw = df["Activity"].to_numpy(dtype=int)
        runs = contiguous_runs(act_raw)
        short_ranges = []
        for i, (s, e, code) in enumerate(runs):
            if code != 1:
                continue
            duration = float(ts[e - 1] - ts[s] + 0.0125)
            prev_code = runs[i - 1][2] if i > 0 else None
            next_code = runs[i + 1][2] if i + 1 < len(runs) else None
            if duration <= 5.0 and (prev_code == 0 or next_code == 0):
                short_ranges.append((float(ts[s]), float(ts[e - 1] + 0.0125), duration))
        scenario_ranges[(pid, path.name)] = short_ranges
        signals, act50, length = prepare_signals(df, "causal")
        activity_map[(pid, path.name)] = act50
        for end_idx in range(99, length, 50):
            current = int(act50[end_idx])
            win_labels = act50[end_idx - 99 : end_idx + 1]
            target_valid = current in (0, 1) and bool(np.all(np.isin(win_labels, [0, 1])))
            if not target_valid:
                continue
            window = window_array(signals, end_idx)
            t0 = time.perf_counter()
            extracted = extract_imu_features(window[0:3].T, window[3:6].T, window[6:9].T, window[9:12].T)
            inference_time["feature_extraction"].append((time.perf_counter() - t0) * 1000.0)
            if not extracted["valid"]:
                continue
            lr_payload = {
                "contract_version": IMU_CONTRACT_VERSION,
                "valid": True,
                "values": {name: float(extracted["values"][name]) for name in lr_features},
                "sample_rate_hz": IMU_TARGET_FS_HZ,
                "window_samples": IMU_WINDOW_SAMPLES,
                "window_seconds": IMU_WINDOW_SECONDS,
                "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
            }
            t0 = time.perf_counter()
            lr_res = runner.predict_imu(lr_payload, context=context)
            inference_time["lr"].append((time.perf_counter() - t0) * 1000.0)
            xvec = np.array([[float(extracted["values"][name]) for name in xgb_features]], dtype=np.float64)
            t0 = time.perf_counter()
            xprob = xgb_model.predict_proba(xvec)[0]
            inference_time["xgb"].append((time.perf_counter() - t0) * 1000.0)
            raw_batch = window[None, :, :].astype(np.float32)
            t0 = time.perf_counter()
            logits_1d = sess_1d.run(None, {"input": raw_batch})[0][0]
            inference_time["cnn1d"].append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            logits_lstm = sess_lstm.run(None, {"input": raw_batch})[0][0]
            inference_time["cnn_lstm"].append((time.perf_counter() - t0) * 1000.0)
            probs_1d = softmax(logits_1d)
            probs_lstm = softmax(logits_lstm)
            def decide(prob_walking, used=True, hold_reason=None):
                if not used:
                    return None, None, True, hold_reason
                p = float(prob_walking)
                conf = max(p, 1.0 - p)
                if conf < THRESHOLD:
                    return None, p, True, "low_confidence"
                return ("walking" if p >= 0.5 else "standing"), p, False, None
            lr_label, lr_prob, lr_hold, lr_reason = decide(lr_res["probabilities"]["walking"], lr_res["used"], lr_res["hold_reason"])
            xgb_label, xgb_prob, xgb_hold, xgb_reason = decide(float(xprob[1]))
            d1_label, d1_prob, d1_hold, d1_reason = decide(float(probs_1d[1]))
            dl_label, dl_prob, dl_hold, dl_reason = decide(float(probs_lstm[1]))
            category = "stable" if bool(np.all(win_labels == current)) else "transition"
            rows.append({
                "participant_id": pid,
                "file": path.name,
                "end_sec": end_idx / 50.0,
                "true_label": {0: "standing", 1: "walking"}[current],
                "category": category,
                "lr_pred": lr_label, "lr_prob_walking": lr_prob, "lr_hold": lr_hold, "lr_hold_reason": lr_reason,
                "xgb_pred": xgb_label, "xgb_prob_walking": xgb_prob, "xgb_hold": xgb_hold, "xgb_hold_reason": xgb_reason,
                "cnn1d_pred": d1_label, "cnn1d_prob_walking": d1_prob, "cnn1d_hold": d1_hold, "cnn1d_hold_reason": d1_reason,
                "cnn_lstm_pred": dl_label, "cnn_lstm_prob_walking": dl_prob, "cnn_lstm_hold": dl_hold, "cnn_lstm_hold_reason": dl_reason,
            })
        print("processed", pid, path.name, flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "continuous_4models_predictions.csv", index=False)

    def model_metrics(sub: pd.DataFrame, pred_col: str, hold_col: str):
        valid = sub[sub[pred_col].notna()]
        total = len(sub)
        hold = total - len(valid)
        if len(valid) == 0:
            return {"windows": total, "classified": 0, "hold_count": hold, "hold_rate": 1.0 if total else None, "accuracy": None, "balanced_accuracy": None, "macro_f1": None, "errors": None, "false_positives": None, "false_negatives": None}
        yt = valid["true_label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
        yp = valid[pred_col].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
        m = metrics_from_predictions(yt, yp) if len(np.unique(yt)) == 2 else None
        return {
            "windows": total,
            "classified": int(len(valid)),
            "hold_count": int(hold),
            "hold_rate": float(hold / total) if total else None,
            "accuracy": m["accuracy"] if m else float(np.mean(yt == yp)),
            "balanced_accuracy": m["balanced_accuracy"] if m else None,
            "macro_f1": m["macro_f1"] if m else None,
            "errors": int(np.sum(yt != yp)),
            "false_positives": m["confusion_matrix"]["fp"] if m else None,
            "false_negatives": m["confusion_matrix"]["fn"] if m else None,
        }

    def transition_delays(model_col: str):
        starts = []
        stops = []
        for (pid, file), group in df.groupby(["participant_id", "file"]):
            group = group.sort_values("end_sec")
            act = activity_map[(pid, file)]
            for i in range(1, len(act)):
                if act[i] != act[i - 1] and {int(act[i - 1]), int(act[i])} == {0, 1}:
                    t_trans = i / 50.0
                    new_label = "walking" if int(act[i]) == 1 else "standing"
                    after = group[(group["end_sec"] >= t_trans) & (group["end_sec"] <= t_trans + 10.0)]
                    detected = after[after[model_col] == new_label]
                    delay = float(detected.iloc[0]["end_sec"] - t_trans) if len(detected) else None
                    rec = {"participant_id": int(pid), "file": file, "time": t_trans, "delay_sec": delay, "detected": delay is not None}
                    if int(act[i - 1]) == 0 and int(act[i]) == 1:
                        starts.append(rec)
                    else:
                        stops.append(rec)
        def sum_delays(items):
            vals = [x["delay_sec"] for x in items if x["delay_sec"] is not None]
            return {"count": len(items), "detected": len(vals), "missed": len(items) - len(vals), "delay_mean_sec": float(np.mean(vals)) if vals else None, "delay_median_sec": float(np.median(vals)) if vals else None, "delay_max_sec": float(max(vals)) if vals else None, "delay_min_sec": float(min(vals)) if vals else None}
        return {"walk_start_transitions": sum_delays(starts), "walk_stop_transitions": sum_delays(stops)}

    def short_walk_metrics(pred_col: str):
        pieces = []
        for (pid, file), ranges in scenario_ranges.items():
            file_pred = df[(df["participant_id"] == pid) & (df["file"] == file)]
            for s, e, duration in ranges:
                sub = file_pred[(file_pred["end_sec"] >= s - 1.0) & (file_pred["end_sec"] <= e + 1.0)]
                if len(sub):
                    pieces.append(sub)
        if not pieces:
            return {"runs": 0, "windows": 0}
        sub = pd.concat(pieces, ignore_index=True).drop_duplicates(["participant_id", "file", "end_sec"])
        return {"runs": int(sum(len(v) for v in scenario_ranges.values())), **model_metrics(sub, pred_col, pred_col.replace("_pred", "_hold"))}

    models = ["lr", "xgb", "cnn1d", "cnn_lstm"]
    summary = {}
    for m in models:
        pred_col = f"{m}_pred"
        hold_col = f"{m}_hold"
        summary[m] = {
            "overall": model_metrics(df, pred_col, hold_col),
            "stable": model_metrics(df[df["category"] == "stable"], pred_col, hold_col),
            "transition": model_metrics(df[df["category"] == "transition"], pred_col, hold_col),
            "short_walk_stop": short_walk_metrics(pred_col),
            "transitions": transition_delays(pred_col),
            "cpu_inference_ms_per_window_mean": float(np.mean(inference_time[m])),
            "cpu_inference_ms_per_window_p95": float(np.quantile(inference_time[m], 0.95)),
        }
    summary["feature_extraction_ms_per_window_mean"] = float(np.mean(inference_time["feature_extraction"]))
    summary["feature_extraction_ms_per_window_p95"] = float(np.quantile(inference_time["feature_extraction"], 0.95))
    summary["method"] = "동일 테스트 참여자 14개 원본 파일을 causal 50Hz 스트림으로 재생하고 같은 2초 윈도우에서 LR·XGBoost·1D-CNN ONNX·CNN-LSTM ONNX를 추론. 임계값 0.70은 검증/계약 기준 고정, 테스트로 튜닝하지 않음."
    summary["threshold"] = THRESHOLD
    summary["windows"] = len(df)
    (OUT / "continuous_4models_comparison.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    table = []
    for m in models:
        s = summary[m]
        table.append({"model": m, "overall_accuracy": s["overall"]["accuracy"], "overall_macro_f1": s["overall"]["macro_f1"], "overall_hold_rate": s["overall"]["hold_rate"], "stable_macro_f1": s["stable"]["macro_f1"], "transition_accuracy": s["transition"]["accuracy"], "transition_macro_f1": s["transition"]["macro_f1"], "transition_hold_rate": s["transition"]["hold_rate"], "short_walk_accuracy": s["short_walk_stop"].get("accuracy"), "short_walk_macro_f1": s["short_walk_stop"].get("macro_f1"), "start_delay_mean": s["transitions"]["walk_start_transitions"]["delay_mean_sec"], "stop_delay_mean": s["transitions"]["walk_stop_transitions"]["delay_mean_sec"], "cpu_ms_mean": s["cpu_inference_ms_per_window_mean"]})
    pd.DataFrame(table).to_csv(OUT / "continuous_4models_comparison.csv", index=False)
    print(pd.DataFrame(table).to_string(index=False))
    print(json.dumps({m: {"overall": summary[m]["overall"], "transition": summary[m]["transition"], "short": summary[m]["short_walk_stop"], "start": summary[m]["transitions"]["walk_start_transitions"], "stop": summary[m]["transitions"]["walk_stop_transitions"]} for m in models}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

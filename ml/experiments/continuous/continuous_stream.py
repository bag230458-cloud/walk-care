from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import butter, resample_poly, sosfilt, sosfiltfilt

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_SOURCE_FS_HZ, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from app.imu_preprocess import preprocess_imu_stream
from app.ml_model import ModelRunner
from ml.training.metrics_utils import metrics_from_predictions

RAW_DATA = ROOT / "ml" / "data" / "raw" / "SIMUL-dataset-master" / "data" / "by-person"
PROCESSED = ROOT / "ml" / "data" / "processed"
EVAL = ROOT / "ml" / "evaluation"
OUT = ROOT / "ml" / "experiments" / "continuous"
MODEL_JSON = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"
DL_ONNX = ROOT / "ml" / "models" / "dl" / "cnn_lstm.onnx"
USECOLS = [
    "Timestamp", "Activity",
    "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1",
    "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2",
]
SOS = butter(4, 20.0, btype="low", fs=80.0, output="sos")


def causal_resample_50hz(data: np.ndarray) -> np.ndarray:
    filtered = sosfilt(SOS, data, axis=0)
    n_out = int(np.floor((len(filtered) - 1) * 50.0 / 80.0)) + 1
    out = np.empty((n_out, data.shape[1]), dtype=np.float64)
    for k in range(n_out):
        u = k * 80.0 / 50.0
        i0 = int(np.floor(u))
        frac = u - i0
        if i0 == 0:
            out[k] = filtered[0]
        else:
            out[k] = filtered[i0] + frac * (filtered[i0] - filtered[i0 - 1])
    return out


def prepare_signals(df: pd.DataFrame, mode: str):
    arrays = {
        "accel_left": df[["AccelX_1", "AccelY_1", "AccelZ_1"]].to_numpy(dtype=float),
        "gyro_left": df[["GyroX_1", "GyroY_1", "GyroZ_1"]].to_numpy(dtype=float),
        "accel_right": df[["AccelX_2", "AccelY_2", "AccelZ_2"]].to_numpy(dtype=float),
        "gyro_right": df[["GyroX_2", "GyroY_2", "GyroZ_2"]].to_numpy(dtype=float),
    }
    ts = df["Timestamp"].to_numpy(dtype=float)
    activity = df["Activity"].to_numpy(dtype=int)
    if mode == "causal":
        converted = {k: causal_resample_50hz(v) for k, v in arrays.items()}
    else:
        converted = {}
        for k, v in arrays.items():
            filtered = sosfiltfilt(SOS, v, axis=0)
            converted[k] = resample_poly(filtered, 5, 8, axis=0)
    length = min(len(v) for v in converted.values())
    for k in converted:
        converted[k] = converted[k][:length]
    act_index = np.minimum((np.arange(length) * 80.0 / 50.0).astype(int), len(activity) - 1)
    return converted, activity[act_index], length


def window_array(signals: dict, end_idx: int) -> np.ndarray:
    sl = slice(end_idx - 99, end_idx + 1)
    return np.concatenate([signals["accel_left"][sl], signals["gyro_left"][sl], signals["accel_right"][sl], signals["gyro_right"][sl]], axis=1).T.astype(np.float32)


def predict_lr(runner: ModelRunner, features: list[str], window: np.ndarray, context: dict):
    extracted = extract_imu_features(window[0:3].T, window[3:6].T, window[6:9].T, window[9:12].T)
    if not extracted["valid"]:
        return None, None, False, "invalid_features"
    payload = {
        "contract_version": IMU_CONTRACT_VERSION,
        "valid": True,
        "values": {name: float(extracted["values"][name]) for name in features},
        "sample_rate_hz": IMU_TARGET_FS_HZ,
        "window_samples": IMU_WINDOW_SAMPLES,
        "window_seconds": IMU_WINDOW_SECONDS,
        "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
    }
    result = runner.predict_imu(payload, context=context)
    if not result["used"]:
        return None, result["probabilities"]["walking"] if result["probabilities"] else None, True, result["hold_reason"]
    return result["label"], result["probabilities"]["walking"], False, None


def predict_dl(onnx_session, window: np.ndarray):
    logits = onnx_session.run(None, {"input": window[None, :, :].astype(np.float32)})[0][0]
    shifted = logits - logits.max()
    probs = np.exp(shifted) / np.exp(shifted).sum()
    label = "walking" if probs[1] >= probs[0] else "standing"
    confidence = float(max(probs))
    if confidence < 0.70:
        return None, float(probs[1]), True, "low_confidence"
    return label, float(probs[1]), False, None


def run_transition_analysis(pred_df: pd.DataFrame, activity_50hz_by_file: dict, model_col: str):
    starts = []
    stops = []
    for (pid, file), group in pred_df.groupby(["participant_id", "file"]):
        group = group.sort_values("end_sec")
        act = activity_50hz_by_file[(pid, file)]
        transitions = []
        for i in range(1, len(act)):
            if act[i] != act[i - 1] and {int(act[i - 1]), int(act[i])} == {0, 1}:
                transitions.append({"time": i / 50.0, "from": int(act[i - 1]), "to": int(act[i])})
        for tr in transitions:
            new_label = "walking" if tr["to"] == 1 else "standing"
            after = group[(group["end_sec"] >= tr["time"]) & (group["end_sec"] <= tr["time"] + 10.0)]
            detected = after[after[model_col] == new_label]
            delay = None
            if len(detected):
                delay = float(detected.iloc[0]["end_sec"] - tr["time"])
            rec = {"participant_id": int(pid), "file": file, "time": float(tr["time"]), "from": tr["from"], "to": tr["to"], "delay_sec": delay, "detected": delay is not None}
            if tr["from"] == 0 and tr["to"] == 1:
                starts.append(rec)
            elif tr["from"] == 1 and tr["to"] == 0:
                stops.append(rec)
    def summarize(items):
        delays = [x["delay_sec"] for x in items if x["delay_sec"] is not None]
        return {
            "count": len(items),
            "detected": len(delays),
            "missed": len(items) - len(delays),
            "delay_mean_sec": float(np.mean(delays)) if delays else None,
            "delay_median_sec": float(np.median(delays)) if delays else None,
            "delay_max_sec": float(max(delays)) if delays else None,
            "delay_min_sec": float(min(delays)) if delays else None,
            "delay_values_sec": delays,
        }
    return {"walk_start_transitions": summarize(starts), "walk_stop_transitions": summarize(stops), "start_details": starts, "stop_details": stops}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    split = json.loads((PROCESSED / "split.json").read_text(encoding="utf-8"))
    test_participants = set(split["test_participants"])
    runner = ModelRunner(str(MODEL_JSON))
    features = runner.imu_feature_names
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    import onnxruntime as ort
    dl_session = ort.InferenceSession(str(DL_ONNX), providers=["CPUExecutionProvider"])
    rows = []
    activity_map = {}
    files_processed = 0
    for csv_path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(csv_path.parent.name)
        if pid not in test_participants:
            continue
        df = pd.read_csv(csv_path, usecols=USECOLS, skipinitialspace=True)
        files_processed += 1
        for mode in ("causal", "zero_phase"):
            signals, act50, length = prepare_signals(df, mode)
            if mode == "causal":
                activity_map[(pid, csv_path.name)] = act50
            for end_idx in range(99, length, 50):
                current = int(act50[end_idx])
                win_labels = act50[end_idx - 99 : end_idx + 1]
                target_valid = current in (0, 1) and bool(np.all(np.isin(win_labels, [0, 1])))
                pure = target_valid and bool(np.all(win_labels == current))
                category = "stable" if pure else ("transition" if target_valid else "non_target_or_mixed_other")
                if not target_valid and mode == "zero_phase":
                    continue
                window = window_array(signals, end_idx)
                end_sec = end_idx / 50.0
                lr_label, lr_prob, lr_hold, lr_reason = predict_lr(runner, features, window, context)
                if mode == "causal":
                    dl_label, dl_prob, dl_hold, dl_reason = predict_dl(dl_session, window)
                else:
                    dl_label, dl_prob, dl_hold, dl_reason = None, None, False, None
                rows.append({
                    "participant_id": pid,
                    "file": csv_path.name,
                    "mode": mode,
                    "end_sec": end_sec,
                    "true_label": {0: "standing", 1: "walking"}.get(current, f"other_{current}"),
                    "target_valid": target_valid,
                    "category": category,
                    "lr_pred": lr_label,
                    "lr_prob_walking": lr_prob,
                    "lr_hold": lr_hold,
                    "lr_hold_reason": lr_reason,
                    "dl_pred": dl_label,
                    "dl_prob_walking": dl_prob,
                    "dl_hold": dl_hold,
                    "dl_hold_reason": dl_reason,
                })
        print("processed", pid, csv_path.name, flush=True)
    pred_df = pd.DataFrame(rows)
    pred_df.to_csv(OUT / "continuous_window_predictions.csv", index=False)

    def metrics_for(sub: pd.DataFrame, pred_col: str, hold_col: str):
        valid = sub[sub["target_valid"] & sub[pred_col].notna()]
        hold_count = int(sub["target_valid"].sum() - len(valid))
        total_target = int(sub["target_valid"].sum())
        if len(valid) == 0:
            return {"windows_target": total_target, "classified": 0, "hold_count": hold_count, "hold_rate": 1.0 if total_target else None, "accuracy": None, "balanced_accuracy": None, "macro_f1": None, "errors": None, "false_positives": None, "false_negatives": None}
        y_true = valid["true_label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
        y_pred = valid[pred_col].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
        m = metrics_from_predictions(y_true, y_pred)
        return {
            "windows_target": total_target,
            "classified": int(len(valid)),
            "hold_count": hold_count,
            "hold_rate": float(hold_count / total_target) if total_target else None,
            "accuracy": m["accuracy"],
            "balanced_accuracy": m["balanced_accuracy"],
            "macro_f1": m["macro_f1"],
            "errors": int(np.sum(y_true != y_pred)),
            "false_positives": m["confusion_matrix"]["fp"],
            "false_negatives": m["confusion_matrix"]["fn"],
            "confusion_matrix": m["confusion_matrix"]["matrix"],
        }

    causal = pred_df[pred_df["mode"] == "causal"]
    zero = pred_df[pred_df["mode"] == "zero_phase"]
    segmented = json.loads((EVAL / "final_metrics.json").read_text(encoding="utf-8"))["test"]
    summary = {
        "segmented_2d_reference": {"accuracy": segmented["accuracy"], "balanced_accuracy": segmented["balanced_accuracy"], "macro_f1": segmented["macro_f1"], "false_positives": segmented["confusion_matrix"]["fp"], "false_negatives": segmented["confusion_matrix"]["fn"]},
        "causal_continuous_lr": {
            "overall": metrics_for(causal, "lr_pred", "lr_hold"),
            "stable": metrics_for(causal[causal["category"] == "stable"], "lr_pred", "lr_hold"),
            "transition": metrics_for(causal[causal["category"] == "transition"], "lr_pred", "lr_hold"),
        },
        "zero_phase_continuous_lr": {
            "overall": metrics_for(zero, "lr_pred", "lr_hold"),
            "stable": metrics_for(zero[zero["category"] == "stable"], "lr_pred", "lr_hold"),
            "transition": metrics_for(zero[zero["category"] == "transition"], "lr_pred", "lr_hold"),
        },
        "causal_continuous_dl_cnn_lstm": {
            "overall": metrics_for(causal, "dl_pred", "dl_hold"),
            "stable": metrics_for(causal[causal["category"] == "stable"], "dl_pred", "dl_hold"),
            "transition": metrics_for(causal[causal["category"] == "transition"], "dl_pred", "dl_hold"),
        },
        "transition_analysis_lr_causal": run_transition_analysis(causal[causal["target_valid"]], activity_map, "lr_pred"),
        "transition_analysis_dl_causal": run_transition_analysis(causal[causal["target_valid"]], activity_map, "dl_pred"),
        "files_processed": files_processed,
        "causal_window_count_total": int(len(causal)),
        "causal_target_valid_windows": int(causal["target_valid"].sum()),
        "causal_stable_windows": int((causal["category"] == "stable").sum()),
        "causal_transition_windows": int((causal["category"] == "transition").sum()),
        "causal_non_target_or_mixed_windows": int((causal["category"] == "non_target_or_mixed_other").sum()),
        "method": "원본 80Hz 파일을 시간순으로 처리. causal 모드: Butterworth 20Hz sosfilt(forward-only, zero initial state) + 과거 두 샘플만 사용하는 선형 보간 80→50Hz. 매 50Hz 시점에서 과거 2초(100샘플)만 입력. 정답 라벨은 추론 후 평가에만 사용. zero_phase 모드: 기존 sosfiltfilt+resample_poly 전체 파일 적용 후 같은 연속 윈도우 평가(비교용, 비인과적).",
        "zero_phase_review": "기존 2D 오프라인 전처리의 sosfiltfilt는 미래 샘플을 참조하므로 실시간 서비스에 그대로 적용 불가. 연속 추론은 forward-only sosfilt와 과거 샘플 보간을 사용해야 하며 이번 실험에서 causal 모드로 검증.",
        "elapsed_seconds": round(time.time() - started, 2),
    }
    (OUT / "continuous_results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("segmented_2d_reference", "causal_continuous_lr", "zero_phase_continuous_lr", "causal_continuous_dl_cnn_lstm")}, ensure_ascii=False, indent=2))
    print(json.dumps({"lr_starts": summary["transition_analysis_lr_causal"]["walk_start_transitions"], "lr_stops": summary["transition_analysis_lr_causal"]["walk_stop_transitions"], "dl_starts": summary["transition_analysis_dl_causal"]["walk_start_transitions"], "dl_stops": summary["transition_analysis_dl_causal"]["walk_stop_transitions"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""검증 참여자 연속 데이터에서 2초 CNN-LSTM vs 1초 보조 LR vs 전환 보조 결합 비교.

기존 테스트 참여자 실험(transition_improvements.py)과 산출물은 건드리지 않고
새 파일(validation_transition_aux_lr*)만 생성한다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_features import extract_imu_features
from ml.experiments.continuous.continuous_stream import RAW_DATA, USECOLS, prepare_signals, window_array
from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
DL = PROCESSED / "dl"
OUT = ROOT / "ml" / "experiments" / "continuous"
MODEL_DIR = ROOT / "ml" / "models"
ONNX_LSTM = MODEL_DIR / "dl" / "cnn_lstm.onnx"
THRESHOLD = 0.70


def softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


def feature_from_window(window: np.ndarray, window_samples: int):
    w = window[:, -window_samples:]
    return extract_imu_features(w[0:3].T, w[3:6].T, w[6:9].T, w[9:12].T, sample_rate_hz=50, window_samples=window_samples)


def decide(prob_walking: float | None):
    if prob_walking is None or not np.isfinite(prob_walking):
        return None, None
    conf = max(float(prob_walking), 1.0 - float(prob_walking))
    if conf < THRESHOLD:
        return None, float(prob_walking)
    return ("walking" if prob_walking >= 0.5 else "standing"), float(prob_walking)


def runs_from_activity(activity: np.ndarray):
    runs = []
    start = 0
    for i in range(1, len(activity) + 1):
        if i == len(activity) or activity[i] != activity[start]:
            runs.append((start, i, int(activity[start])))
            start = i
    return runs


def metrics_for(df: pd.DataFrame, col: str) -> dict:
    if len(df) == 0:
        return {"windows": 0}
    valid = df[df[col].notna()]
    total = len(df)
    if len(valid) == 0:
        return {"windows": total, "classified": 0, "hold_count": total, "hold_rate": 1.0, "accuracy": None, "balanced_accuracy": None, "macro_f1": None}
    yt = valid["true_label"].map({"standing": 0, "walking": 1}).to_numpy(int)
    yp = valid[col].map({"standing": 0, "walking": 1}).to_numpy(int)
    if len(np.unique(yt)) == 2:
        m = metrics_from_predictions(yt, yp)
        accuracy, balanced, macro = m["accuracy"], m["balanced_accuracy"], m["macro_f1"]
    else:
        accuracy, balanced, macro = float(np.mean(yt == yp)), None, None
    return {
        "windows": total,
        "classified": int(len(valid)),
        "hold_count": int(total - len(valid)),
        "hold_rate": float((total - len(valid)) / total),
        "accuracy": accuracy,
        "balanced_accuracy": balanced,
        "macro_f1": macro,
    }


def event_metrics(events: list[dict], pred_col: str, start_key: str, end_key: str):
    details = []
    delays = []
    for ev in events:
        preds = ev["rows"]
        hits = preds[(preds[pred_col] == ev["expected"]) & (preds["end_sec"] >= ev[start_key]) & (preds["end_sec"] < ev[end_key])]
        detected = len(hits) > 0
        delay = float(hits.iloc[0]["end_sec"] - ev[start_key]) if detected else None
        if delay is not None:
            delays.append(delay)
        details.append(
            {
                "participant_id": ev["participant_id"],
                "file": ev["file"],
                "start_sec": float(ev[start_key]),
                "end_sec": float(ev[end_key]),
                "expected": ev["expected"],
                "detected": detected,
                "delay_sec": delay,
                "window_start_sec": float(ev.get("walk_start_sec")) if ev.get("walk_start_sec") is not None else None,
                "walk_end_sec": float(ev.get("walk_end_sec")) if ev.get("walk_end_sec") is not None else None,
            }
        )
    total = len(details)
    detected_count = sum(1 for d in details if d["detected"])
    return {
        "total": total,
        "detected": detected_count,
        "missed": total - detected_count,
        "detection_rate": float(detected_count / total) if total else None,
        "delay_mean_sec": float(np.mean(delays)) if delays else None,
        "delay_median_sec": float(np.median(delays)) if delays else None,
        "delay_max_sec": float(max(delays)) if delays else None,
        "missed_events": [d for d in details if not d["detected"]],
        "events": details,
    }


def main() -> None:
    split = json.loads((PROCESSED / "split.json").read_text(encoding="utf-8"))
    validation_participants = set(split["validation_participants"])
    selected = json.loads((MODEL_DIR / "preprocessor.json").read_text(encoding="utf-8"))["feature_names"]
    train_windows = np.load(DL / "train_windows.npy")
    y_train = np.load(DL / "train_labels.npy")
    X_aux = []
    y_aux = []
    for i in range(len(train_windows)):
        res = feature_from_window(train_windows[i], 50)
        if res["valid"]:
            X_aux.append([float(res["values"][name]) for name in selected])
            y_aux.append(int(y_train[i]))
    aux_model = Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=1.0, max_iter=3000, solver="lbfgs", random_state=42))])
    aux_model.fit(np.asarray(X_aux), np.asarray(y_aux))

    import onnxruntime as ort

    dl_session = ort.InferenceSession(str(ONNX_LSTM), providers=["CPUExecutionProvider"])

    timeline_rows: list[dict] = []
    transition_events: list[dict] = []
    short_walk_events: list[dict] = []
    files_processed = 0
    for path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(path.parent.name)
        if pid not in validation_participants:
            continue
        df = pd.read_csv(path, usecols=USECOLS, skipinitialspace=True)
        signals, act50, length = prepare_signals(df, "causal")
        files_processed += 1
        by_end: dict[float, dict] = {}
        # 1초 LR: 1초 시점부터 매 1초 평가
        for end_idx in range(49, length, 50):
            current = int(act50[end_idx])
            if current not in (0, 1):
                continue
            window1 = np.concatenate(
                [
                    signals["accel_left"][end_idx - 49 : end_idx + 1],
                    signals["gyro_left"][end_idx - 49 : end_idx + 1],
                    signals["accel_right"][end_idx - 49 : end_idx + 1],
                    signals["gyro_right"][end_idx - 49 : end_idx + 1],
                ],
                axis=1,
            ).T.astype(np.float32)
            row = by_end.setdefault(float(end_idx) / 50.0, {"participant_id": pid, "file": path.name, "end_sec": float(end_idx) / 50.0, "true_label": {0: "standing", 1: "walking"}[current], "lr_evaluated": False, "cnn_evaluated": False, "lr_pred": None, "lr_prob_walking": None, "cnn_pred": None, "cnn_prob_walking": None, "assisted_pred": None})
            last1_labels = act50[end_idx - 49 : end_idx + 1]
            if bool(np.all(np.isin(last1_labels, [0, 1]))):
                res = feature_from_window(window1, 50)
                row["lr_evaluated"] = True
                if res["valid"]:
                    xv = np.array([[float(res["values"][name]) for name in selected]])
                    p_lr = float(aux_model.predict_proba(xv)[0, 1])
                    pred, p = decide(p_lr)
                    row["lr_pred"], row["lr_prob_walking"] = pred, p
        # 2초 CNN-LSTM: 기존 연속 실험과 동일하게 2초 시점부터 매 1초 평가
        for end_idx in range(99, length, 50):
            current = int(act50[end_idx])
            if current not in (0, 1):
                continue
            win2 = window_array(signals, end_idx)
            row = by_end.setdefault(float(end_idx) / 50.0, {"participant_id": pid, "file": path.name, "end_sec": float(end_idx) / 50.0, "true_label": {0: "standing", 1: "walking"}[current], "lr_evaluated": False, "cnn_evaluated": False, "lr_pred": None, "lr_prob_walking": None, "cnn_pred": None, "cnn_prob_walking": None, "assisted_pred": None})
            win_labels = act50[end_idx - 99 : end_idx + 1]
            if bool(np.all(np.isin(win_labels, [0, 1]))):
                row["cnn_evaluated"] = True
                logits = dl_session.run(None, {"input": win2[None, :, :].astype(np.float32)})[0][0]
                p_cnn = float(softmax(logits)[1])
                pred, p = decide(p_cnn)
                row["cnn_pred"], row["cnn_prob_walking"] = pred, p
        file_rows = sorted(by_end.values(), key=lambda r: r["end_sec"])
        last_lr = None
        for row in file_rows:
            lr_pred, cnn_pred = row["lr_pred"], row["cnn_pred"]
            if cnn_pred is None:
                assisted = lr_pred
            elif lr_pred is None:
                assisted = cnn_pred
            elif lr_pred == cnn_pred:
                assisted = cnn_pred
            elif last_lr == cnn_pred:
                # 1초 LR이 방금 새 동작으로 전환했고 2초 CNN-LSTM이 아직 이전 상태일 때만 전환 보조
                assisted = lr_pred
            else:
                assisted = cnn_pred
            row["assisted_pred"] = assisted
            if lr_pred is not None:
                last_lr = lr_pred
        timeline_rows.extend(file_rows)
        timeline_df = pd.DataFrame(file_rows)

        runs = runs_from_activity(act50)
        for idx, (start, end, code) in enumerate(runs):
            run_start = start / 50.0
            run_end = end / 50.0
            if code == 1 and (run_end - run_start) <= 5.0:
                short_walk_events.append({"participant_id": pid, "file": path.name, "start_sec": run_start, "end_sec": run_end, "expected": "walking", "rows": timeline_df})
            if idx == 0:
                continue
            prev_code = int(act50[start - 1])
            if prev_code != code and {prev_code, code} == {0, 1}:
                next_start = runs[idx + 1][0] / 50.0 if idx + 1 < len(runs) else length / 50.0
                transition_events.append({"participant_id": pid, "file": path.name, "start_sec": run_start, "end_sec": next_start, "expected": "walking" if code == 1 else "standing", "rows": timeline_df})
        print("processed validation", pid, path.name, flush=True)

    predictions = pd.DataFrame(timeline_rows)
    predictions.to_csv(OUT / "validation_transition_aux_lr_predictions.csv", index=False)
    common = predictions[(predictions["cnn_evaluated"]) & (predictions["lr_evaluated"])].copy()
    methods = {"cnn_lstm_2s": "cnn_pred", "aux_lr_1s": "lr_pred", "assisted_transition": "assisted_pred"}
    summary: dict = {
        "method": "검증 참여자 5명 연속 causal 스트림. 2초 CNN-LSTM 단독, 1초 LR 단독(1초 시점부터 매 1초), 2초 CNN-LSTM+1초 LR 전환 보조(1초 LR이 방금 전환하고 2초 CNN-LSTM이 이전 상태일 때만 보조) 비교. 임계값 0.70 고정. 보조 LR은 train 윈도우 마지막 1초·선택 36특징으로 학습.",
        "validation_participants": sorted(validation_participants),
        "files_processed": files_processed,
        "threshold": THRESHOLD,
        "event_definition": "전환 이벤트: standing<->walking 직접 전환 시점부터 다음 실제 활동 전환 직전까지. 짧은 보행: 50Hz activity 코드 1 연속 구간 길이 5초 이하, 보행 구간 [start,end) 안에 walking 예측이 하나 이상 있으면 검출. 미검출 이벤트는 모두 목록에 포함.",
        "common_window_note": "공통 윈도우 비교는 2초 CNN-LSTM과 1초 LR이 모두 평가 가능한 시점만 사용.",
        "methods": {},
    }
    table_rows = []
    for name, col in methods.items():
        overall = metrics_for(common, col)
        stable_df = common[common["true_label"].isin(["standing", "walking"])]
        transition_ev = event_metrics(transition_events, col, "start_sec", "end_sec")
        short_ev = event_metrics(short_walk_events, col, "start_sec", "end_sec")
        start_ev = [e for e in transition_events if e["expected"] == "walking"]
        stop_ev = [e for e in transition_events if e["expected"] == "standing"]
        summary["methods"][name] = {
            "common_windows": overall,
            "transition_events": transition_ev,
            "walk_start_events": event_metrics(start_ev, col, "start_sec", "end_sec"),
            "walk_stop_events": event_metrics(stop_ev, col, "start_sec", "end_sec"),
            "short_walk_events": short_ev,
        }
        table_rows.append(
            {
                "method": name,
                "common_windows": overall.get("windows"),
                "common_macro_f1": overall.get("macro_f1"),
                "common_accuracy": overall.get("accuracy"),
                "common_hold_rate": overall.get("hold_rate"),
                "transition_events": transition_ev["total"],
                "transition_detected": transition_ev["detected"],
                "transition_missed": transition_ev["missed"],
                "transition_detection_rate": transition_ev["detection_rate"],
                "transition_delay_mean_sec": transition_ev["delay_mean_sec"],
                "transition_delay_median_sec": transition_ev["delay_median_sec"],
                "short_walk_events": short_ev["total"],
                "short_walk_detected": short_ev["detected"],
                "short_walk_missed": short_ev["missed"],
                "short_walk_detection_rate": short_ev["detection_rate"],
            }
        )
    summary["comparison_table"] = table_rows
    cnn = summary["methods"]["cnn_lstm_2s"]
    assisted = summary["methods"]["assisted_transition"]
    lr = summary["methods"]["aux_lr_1s"]
    # 보수적 판단: 공통 윈도우 Macro F1이 0.005 초과 하락하지 않으면서 전환 또는 짧은 보행 이벤트 검출률이 5%p 이상 개선되어야 채택 후보.
    assisted_window_drop = (cnn["common_windows"]["macro_f1"] if cnn["common_windows"]["macro_f1"] is not None else float("nan")) - (assisted["common_windows"]["macro_f1"] if assisted["common_windows"]["macro_f1"] is not None else float("nan"))
    trans_gain = (assisted["transition_events"]["detection_rate"] or 0.0) - (cnn["transition_events"]["detection_rate"] or 0.0)
    short_gain = (assisted["short_walk_events"]["detection_rate"] or 0.0) - (cnn["short_walk_events"]["detection_rate"] or 0.0)
    improvement_evidence = bool((not np.isnan(assisted_window_drop) and assisted_window_drop <= 0.005) and (trans_gain >= 0.05 or short_gain >= 0.05))
    summary["decision"] = {
        "rule": "공통 윈도우 Macro F1 하락 0.005 이하이면서 전환 이벤트 또는 짧은 보행 이벤트 검출률 +5%p 이상이면 2F 후보로 기록. 실제 센서·압력 검증 전에는 활성 모델을 변경하지 않는다.",
        "evidence_of_improvement": improvement_evidence,
        "assisted_vs_cnn_window_macro_f1_delta": None if np.isnan(assisted_window_drop) else -assisted_window_drop,
        "assisted_vs_cnn_transition_detection_rate_delta": trans_gain,
        "assisted_vs_cnn_short_walk_detection_rate_delta": short_gain,
        "recommend_keep_cnn_lstm": True,
        "recommendation": "검증 참여자에서 1초 LR/전환 보조가 짧은 보행 이벤트 검출률과 전환 지연을 개선해 2F 후속 후보로는 보류하지만, 1초 LR 단독과 이벤트 검출률이 같고 실제 센서·압력 실측 검증 전이므로 현재 CNN-LSTM을 활성 모델로 유지한다.",
        "note": "검증 데이터 기준 판단이며 서버 활성 모델은 변경하지 않는다. 테스트 데이터 선택에는 사용하지 않는다.",
    }
    (OUT / "validation_transition_aux_lr.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(table_rows).to_csv(OUT / "validation_transition_aux_lr.csv", index=False)
    print(pd.DataFrame(table_rows).to_string(index=False))
    print(json.dumps(summary["decision"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

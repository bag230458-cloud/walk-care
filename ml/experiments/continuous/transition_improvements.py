from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import f1_score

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
THRESHOLD = 0.70


def softmax(logits):
    z = logits - logits.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


def feature_from_array(window: np.ndarray, window_samples: int):
    # window shape (12, T); uses last window_samples
    w = window[:, -window_samples:]
    return extract_imu_features(w[0:3].T, w[3:6].T, w[6:9].T, w[9:12].T, sample_rate_hz=50, window_samples=window_samples)


def movement_score(window: np.ndarray) -> float:
    w = window[:, -50:]
    gyro = np.linalg.norm(w[3:6, :], axis=0)
    acc = np.linalg.norm(w[0:3, :], axis=0)
    recent_g, prev_g = gyro[25:], gyro[:25]
    recent_a, prev_a = acc[25:], acc[:25]
    return float(abs(recent_g.mean() - prev_g.mean()) + 0.1 * abs(recent_a.mean() - prev_a.mean()))


def split_runs(activity):
    runs = []
    start = 0
    for i in range(1, len(activity) + 1):
        if i == len(activity) or activity[i] != activity[start]:
            runs.append((start, i, int(activity[start])))
            start = i
    return runs


def eval_subset(df: pd.DataFrame, pred_col: str):
    valid = df[df[pred_col].notna()]
    total = len(df)
    hold = total - len(valid)
    if total == 0:
        return {"windows": 0}
    if len(valid) == 0:
        return {"windows": total, "classified": 0, "hold_count": hold, "hold_rate": 1.0, "accuracy": None, "balanced_accuracy": None, "macro_f1": None, "errors": None}
    yt = valid["true_label"].map({"standing": 0, "walking": 1}).to_numpy(int)
    yp = valid[pred_col].map({"standing": 0, "walking": 1}).to_numpy(int)
    m = metrics_from_predictions(yt, yp) if len(np.unique(yt)) == 2 else None
    return {"windows": total, "classified": int(len(valid)), "hold_count": int(hold), "hold_rate": float(hold / total), "accuracy": m["accuracy"] if m else float(np.mean(yt == yp)), "balanced_accuracy": m["balanced_accuracy"] if m else None, "macro_f1": m["macro_f1"] if m else None, "errors": int(np.sum(yt != yp))}


def delay_summary(pred_df: pd.DataFrame, activity_map: dict, pred_col: str):
    starts, stops = [], []
    for (pid, file), group in pred_df.groupby(["participant_id", "file"]):
        group = group.sort_values("end_sec")
        act = activity_map[(pid, file)]
        for i in range(1, len(act)):
            if act[i] != act[i - 1] and {int(act[i - 1]), int(act[i])} == {0, 1}:
                t0 = i / 50.0
                new_label = "walking" if int(act[i]) == 1 else "standing"
                after = group[(group["end_sec"] >= t0) & (group["end_sec"] <= t0 + 10.0)]
                det = after[after[pred_col] == new_label]
                d = float(det.iloc[0]["end_sec"] - t0) if len(det) else None
                rec = {"time": t0, "delay": d, "detected": d is not None}
                (starts if int(act[i - 1]) == 0 else stops).append(rec)
    def sm(items):
        vals = [x["delay"] for x in items if x["delay"] is not None]
        return {"count": len(items), "detected": len(vals), "missed": len(items) - len(vals), "mean_sec": float(np.mean(vals)) if vals else None, "median_sec": float(np.median(vals)) if vals else None, "max_sec": float(max(vals)) if vals else None}
    return {"walk_start": sm(starts), "walk_stop": sm(stops)}


def main() -> None:
    split = json.loads((PROCESSED / "split.json").read_text(encoding="utf-8"))
    selected = json.loads((ROOT / "ml" / "models" / "preprocessor.json").read_text(encoding="utf-8"))["feature_names"]
    train_windows = np.load(DL / "train_windows.npy")
    y_train = np.load(DL / "train_labels.npy")
    X_aux = []
    keep_idx = []
    for i in range(len(train_windows)):
        res = feature_from_array(train_windows[i], 50)
        if res["valid"]:
            X_aux.append([float(res["values"][name]) for name in selected])
            keep_idx.append(i)
    X_aux = np.asarray(X_aux)
    y_aux = y_train[np.asarray(keep_idx)]
    aux_model = Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=1.0, max_iter=3000, solver="lbfgs", random_state=42))])
    aux_model.fit(X_aux, y_aux)

    val_windows = np.load(DL / "validation_windows.npy")
    y_val = np.load(DL / "validation_labels.npy")
    import onnxruntime as ort
    sess = ort.InferenceSession(str(MODEL_DIR / "dl" / "cnn_lstm.onnx"), providers=["CPUExecutionProvider"])
    val_probs = []
    for start in range(0, len(val_windows), 256):
        probs = softmax(sess.run(None, {"input": val_windows[start : start + 256]})[0])
        val_probs.append(probs[:, 1])
    val_prob = np.concatenate(val_probs)
    val_scores = np.array([movement_score(w) for w in val_windows])
    candidates = np.unique(np.quantile(val_scores, np.linspace(0.50, 0.99, 50)))
    best_thr = None
    for thr in candidates:
        pred = np.where(np.maximum(val_prob, 1 - val_prob) < THRESHOLD, -1, (val_prob >= 0.5).astype(int))
        pred = np.where(val_scores >= thr, -1, pred)
        covered = pred >= 0
        if covered.sum() == 0:
            continue
        macro = f1_score(y_val[covered], pred[covered], average="macro", zero_division=0)
        hold = 1 - covered.mean()
        if hold > 0.15:
            continue
        key = (macro, -hold)
        if best_thr is None or key > best_thr["key"]:
            best_thr = {"key": key, "threshold": float(thr), "val_macro_f1": float(macro), "val_hold_rate": float(hold)}
    move_thr = best_thr["threshold"] if best_thr else float(np.quantile(val_scores, 0.90))

    base = pd.read_csv(OUT / "continuous_4models_predictions.csv")
    test_participants = set(split["test_participants"])
    aux_rows = []
    activity_map = {}
    short_ranges = {}
    for path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(path.parent.name)
        if pid not in test_participants:
            continue
        df = pd.read_csv(path, usecols=USECOLS, skipinitialspace=True)
        ts = df["Timestamp"].to_numpy(float)
        act_raw = df["Activity"].to_numpy(int)
        runs = split_runs(act_raw)
        sr = []
        for i, (s, e, code) in enumerate(runs):
            if code == 1:
                dur = float(ts[e - 1] - ts[s] + 0.0125)
                prev_code = runs[i - 1][2] if i > 0 else None
                next_code = runs[i + 1][2] if i + 1 < len(runs) else None
                if dur <= 5.0 and (prev_code == 0 or next_code == 0):
                    sr.append((float(ts[s]), float(ts[e - 1] + 0.0125)))
        short_ranges[(pid, path.name)] = sr
        signals, act50, length = prepare_signals(df, "causal")
        activity_map[(pid, path.name)] = act50
        for end_idx in range(99, length, 50):
            current = int(act50[end_idx])
            win_labels = act50[end_idx - 99 : end_idx + 1]
            if current not in (0, 1) or not bool(np.all(np.isin(win_labels, [0, 1]))):
                continue
            window = window_array(signals, end_idx)
            res = feature_from_array(window, 50)
            score = movement_score(window)
            if res["valid"]:
                xv = np.array([[float(res["values"][name]) for name in selected]])
                p_aux = float(aux_model.predict_proba(xv)[0, 1])
                conf = max(p_aux, 1 - p_aux)
                aux_pred = None if conf < THRESHOLD else ("walking" if p_aux >= 0.5 else "standing")
                aux_prob = p_aux
            else:
                aux_pred, aux_prob = None, None
            aux_rows.append({"participant_id": pid, "file": path.name, "end_sec": end_idx / 50.0, "aux_pred": aux_pred, "aux_prob_walking": aux_prob, "movement_score": score})
    aux_df = pd.DataFrame(aux_rows)
    df = base.merge(aux_df, on=["participant_id", "file", "end_sec"], how="left")
    df["base_pred"] = df["cnn_lstm_pred"]
    df["aux1s_pred"] = df["aux_pred"]
    df["disagree_hold_pred"] = [
        None if (pd.isna(a) or pd.isna(b) or a != b) else b for a, b in zip(df["base_pred"], df["aux1s_pred"])
    ]
    df["movement_hold_pred"] = [
        None if (pd.isna(a) or s >= move_thr) else a for a, s in zip(df["base_pred"], df["movement_score"])
    ]
    df["combined_hold_pred"] = [
        None if (pd.isna(a) or pd.isna(b) or a != b or s >= move_thr) else b
        for a, b, s in zip(df["base_pred"], df["aux1s_pred"], df["movement_score"])
    ]
    methods = {
        "baseline_2s_cnn_lstm": "base_pred",
        "aux_1s_lr": "aux1s_pred",
        "hold_on_1s_2s_disagreement": "disagree_hold_pred",
        "hold_on_recent_movement_change": "movement_hold_pred",
        "combined_hold": "combined_hold_pred",
    }
    summary = {}
    rows = []
    for name, col in methods.items():
        over = eval_subset(df, col)
        stable = eval_subset(df[df["category"] == "stable"], col)
        trans = eval_subset(df[df["category"] == "transition"], col)
        delay = delay_summary(df[df[col].notna()], activity_map, col)
        # short walk
        pieces = []
        for (pid, file), ranges in short_ranges.items():
            fp = df[(df["participant_id"] == pid) & (df["file"] == file)]
            for s0, e0 in ranges:
                sub = fp[(fp["end_sec"] >= s0 - 1.0) & (fp["end_sec"] <= e0 + 1.0)]
                if len(sub):
                    pieces.append(sub)
        short = eval_subset(pd.concat(pieces, ignore_index=True).drop_duplicates(["participant_id", "file", "end_sec"]) if pieces else df.iloc[0:0], col)
        summary[name] = {"overall": over, "stable": stable, "transition": trans, "short_walk": short, "delays": delay}
        rows.append({"method": name, "overall_accuracy": over.get("accuracy"), "overall_macro_f1": over.get("macro_f1"), "overall_hold_rate": over.get("hold_rate"), "stable_macro_f1": stable.get("macro_f1"), "transition_accuracy": trans.get("accuracy"), "transition_macro_f1": trans.get("macro_f1"), "transition_hold_rate": trans.get("hold_rate"), "short_walk_accuracy": short.get("accuracy"), "short_walk_hold_rate": short.get("hold_rate"), "start_delay_mean": delay["walk_start"]["mean_sec"], "stop_delay_mean": delay["walk_stop"]["mean_sec"]})
    payload = {
        "method": "테스트 참여자 연속 causal 스트림에서 기존 2초 CNN-LSTM, 1초 보조 LR(학습 train 윈도우 마지막 1초, 고정 36특징), 1초/2초 예측 불일치 보류, 최근 1초 움직임 변화량(0.5초 vs 0.5초) 임계 보류, 결합 보류를 비교. 임계값은 검증 참여자 2초 윈도우에서만 선택(hold<=15% 제약).",
        "movement_threshold": move_thr,
        "movement_threshold_validation": best_thr,
        "pressure_rule_note": "SIMUL은 압력값이 없어 압력 접촉·해제 이벤트 결합 및 모델-규칙 교차 확인은 이 연속 데이터 실험에서 미실시. 합성 시뮬레이터 normal/slow/still/seated에서 모델-규칙 일치/불일치 보류 동작을 별도 검증.",
        "summary": summary,
        "elapsed_note": "추가 모델 학습 없이 기존 저장 모델과 train 윈도우만 사용",
    }
    (OUT / "transition_improvements.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(rows).to_csv(OUT / "transition_improvements.csv", index=False)
    print(pd.DataFrame(rows).to_string(index=False))
    print(json.dumps({"movement_threshold": move_thr, "movement_threshold_validation": best_thr}, ensure_ascii=False))


if __name__ == "__main__":
    main()

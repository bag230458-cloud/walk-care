"""검증 참여자 연속 기록에서 오른발 6채널 CNN-LSTM vs 2채널 magnitude 경량 CNN-LSTM 비교."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.experiments.continuous.continuous_stream import RAW_DATA, USECOLS, prepare_signals
from ml.experiments.right_foot.analysis.train_magnitude_model import MagCNNLSTM
from ml.experiments.right_foot.right_models import build_right_model
from ml.training.metrics_utils import metrics_from_predictions

EXP = ROOT / "ml" / "experiments" / "right_foot"
AN = EXP / "analysis"
OUT = AN / "outputs"
OUT.mkdir(parents=True, exist_ok=True)
THRESHOLD = 0.70


def softmax(logits):
    z = logits - logits.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def batch_predict(model, x: np.ndarray) -> np.ndarray:
    outs = []
    model.eval()
    with torch.no_grad():
        for i in range(0, len(x), 256):
            outs.append(model(torch.from_numpy(x[i : i + 256].astype(np.float32))).numpy())
    return softmax(np.concatenate(outs, axis=0))


def classify(probs):
    p = probs[:, 1]
    argmax = np.where(p >= 0.5, "walking", "standing")
    conf = np.maximum(p, 1 - p)
    hold = conf < THRESHOLD
    return argmax, np.where(hold, None, argmax), hold, p


def metrics_block(df: pd.DataFrame, col: str):
    valid = df[df[col].notna()]
    total = len(df)
    if total == 0:
        return {"windows": 0}
    if len(valid) == 0:
        return {"windows": total, "classified": 0, "hold_count": total, "hold_rate": 1.0}
    yt = valid["true_label"].map({"standing": 0, "walking": 1}).to_numpy(int)
    yp = valid[col].map({"standing": 0, "walking": 1}).to_numpy(int)
    m = metrics_from_predictions(yt, yp) if len(np.unique(yt)) == 2 else None
    return {"windows": total, "classified": int(len(valid)), "hold_count": int(total - len(valid)), "hold_rate": float((total - len(valid)) / total), "accuracy": m["accuracy"] if m else float(np.mean(yt == yp)), "balanced_accuracy": m["balanced_accuracy"] if m else None, "macro_f1": m["macro_f1"] if m else None}


def runs_from_activity(activity: np.ndarray):
    runs = []
    start = 0
    for i in range(1, len(activity) + 1):
        if i == len(activity) or activity[i] != activity[start]:
            runs.append((start, i, int(activity[start])))
            start = i
    return runs


def event_metrics(events: list[dict], pred_col: str, start_key: str, end_key: str):
    details = []
    for ev in events:
        sub = ev["rows"]
        hits = sub[(sub[pred_col] == ev["expected"]) & (sub["end_sec"] >= ev[start_key]) & (sub["end_sec"] < ev[end_key])]
        delay = float(hits.iloc[0]["end_sec"] - ev[start_key]) if len(hits) else None
        details.append({"participant_id": ev["participant_id"], "file": ev["file"], "start_sec": float(ev[start_key]), "end_sec": float(ev[end_key]), "expected": ev["expected"], "detected": delay is not None, "delay_sec": delay})
    delays = [d["delay_sec"] for d in details if d["detected"]]
    return {"total": len(details), "detected": len(delays), "missed": len(details) - len(delays), "detection_rate": len(delays) / len(details) if details else None, "delay_mean_sec": float(np.mean(delays)) if delays else None, "delay_median_sec": float(np.median(delays)) if delays else None, "missed_events": [d for d in details if not d["detected"]], "events": details}


def main() -> int:
    split = json.loads((ROOT / "ml" / "data" / "processed" / "split.json").read_text(encoding="utf-8"))
    validation = set(split["validation_participants"])
    ck6 = torch.load(EXP / "models" / "right_cnn_lstm_best.pt", map_location="cpu", weights_only=False)
    m6 = build_right_model("cnn_lstm", ck6["normalization"], dropout=0.2)
    m6.load_state_dict(ck6["state_dict"]); m6.eval()
    ckm = torch.load(AN / "models" / "right_mag_cnn_lstm_best.pt", map_location="cpu", weights_only=False)
    mm = MagCNNLSTM(ckm["normalization"]["mean"], ckm["normalization"]["std"], dropout=0.2)
    mm.load_state_dict(ckm["state_dict"]); mm.eval()

    rows = []
    event_rows = []
    transition_events = []
    short_events = []
    d = ROOT / "ml" / "experiments" / "right_foot" / "analysis" / "outputs"
    for path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(path.parent.name)
        if pid not in validation:
            continue
        df = pd.read_csv(path, usecols=USECOLS, skipinitialspace=True)
        signals, act50, length = prepare_signals(df, "causal")
        file_rows = []
        windows6, windows2 = [], []
        for end_idx in range(99, length, 50):
            current = int(act50[end_idx])
            win_labels = act50[end_idx - 99 : end_idx + 1]
            if current not in (0, 1) or not bool(np.all(np.isin(win_labels, [0, 1]))):
                continue
            sl = slice(end_idx - 99, end_idx + 1)
            acc = signals["accel_right"][sl]
            gyr = signals["gyro_right"][sl]
            w6 = np.concatenate([acc, gyr], axis=1).T.astype(np.float32)
            w2 = np.stack([np.linalg.norm(acc, axis=1), np.linalg.norm(gyr, axis=1)], axis=0).astype(np.float32)
            windows6.append(w6); windows2.append(w2)
            file_rows.append({"participant_id": pid, "file": path.name, "end_sec": end_idx / 50.0, "true_label": "walking" if current == 1 else "standing", "category": "stable" if bool(np.all(win_labels == current)) else "transition"})
        if not file_rows:
            continue
        p6 = batch_predict(m6, np.asarray(windows6))
        p2 = batch_predict(mm, np.asarray(windows2))
        for i, row in enumerate(file_rows):
            a6, l6, h6, pr6 = classify(p6[i:i+1]); a2, l2, h2, pr2 = classify(p2[i:i+1])
            row.update({"cnn_lstm_6ch_argmax": a6[0], "cnn_lstm_6ch_label": l6[0], "cnn_lstm_6ch_hold": bool(h6[0]), "cnn_lstm_6ch_prob_walking": float(pr6[0]), "mag_2ch_argmax": a2[0], "mag_2ch_label": l2[0], "mag_2ch_hold": bool(h2[0]), "mag_2ch_prob_walking": float(pr2[0])})
            rows.append(row)
        sub = pd.DataFrame(file_rows)
        runs = runs_from_activity(act50)
        for idx, (start, end, code) in enumerate(runs):
            if code == 1 and (end - start) / 50.0 <= 5.0:
                short_events.append({"participant_id": pid, "file": path.name, "start_sec": start / 50.0, "end_sec": end / 50.0, "expected": "walking", "rows": sub})
            if idx == 0:
                continue
            prev_code = int(act50[start - 1])
            if prev_code != code and {prev_code, code} == {0, 1}:
                next_start = runs[idx + 1][0] / 50.0 if idx + 1 < len(runs) else length / 50.0
                transition_events.append({"participant_id": pid, "file": path.name, "start_sec": start / 50.0, "end_sec": next_start, "expected": "walking" if code == 1 else "standing", "rows": sub})
        print("processed", pid, path.name, len(file_rows), flush=True)
    all_df = pd.DataFrame(rows)
    all_df.to_csv(OUT / "magnitude_validation_continuous_predictions.csv", index=False)
    common = all_df[all_df["cnn_lstm_6ch_label"].notna() | all_df["mag_2ch_label"].notna()].copy()
    methods = {"cnn_lstm_6ch": "cnn_lstm_6ch_label", "mag_cnn_lstm_2ch": "mag_2ch_label"}
    summary = {
        "method": "검증 참여자 5명 연속 causal 50Hz 기록, 공통 target-valid 2초 windows, 1초 step. 오른발 6ch CNN-LSTM vs 회전 불변 2ch magnitude 경량 CNN-LSTM (동일 split, 실측 파일은 사용하지 않음).",
        "validation_participants": sorted(validation),
        "files_processed": int(all_df["file"].nunique()) if len(all_df) else 0,
        "windows": int(len(all_df)),
        "threshold": THRESHOLD,
        "event_definitions": "전환 이벤트: standing<->walking 직접 전환부터 다음 실제 활동 전환 전까지. 짧은 보행: 50Hz 코드 1 연속 구간 5초 이하, 해당 보행 구간 [start,end) 안에 walking 예측이 하나 이상 있으면 검출. 미검출 이벤트 모두 기록.",
        "models": {},
    }
    for name, col in methods.items():
        argmax_col = col.replace("_label", "_argmax")
        overall = metrics_block(common, col)
        stable = metrics_block(common[common["category"] == "stable"], col)
        trans = metrics_block(common[common["category"] == "transition"], col)
        trans_ev = event_metrics(transition_events, col, "start_sec", "end_sec")
        short_ev = event_metrics(short_events, col, "start_sec", "end_sec")
        per_participant = {}
        for pid, group in common.groupby("participant_id"):
            per_participant[str(int(pid))] = {"windows": int(len(group)), **metrics_block(group, col)}
        summary["models"][name] = {"overall": overall, "stable": stable, "transition": trans, "transition_events": trans_ev, "short_walk_events": short_ev, "per_participant": per_participant}
    (OUT / "magnitude_validation_continuous_comparison.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    table = []
    for name, s in summary["models"].items():
        table.append({"model": name, "windows": s["overall"].get("windows"), "macro_f1": s["overall"].get("macro_f1"), "accuracy": s["overall"].get("accuracy"), "hold_rate": s["overall"].get("hold_rate"), "stable_macro_f1": s["stable"].get("macro_f1"), "transition_macro_f1": s["transition"].get("macro_f1"), "transition_detected": s["transition_events"]["detected"], "transition_total": s["transition_events"]["total"], "transition_delay_mean_sec": s["transition_events"]["delay_mean_sec"], "short_walk_detected": s["short_walk_events"]["detected"], "short_walk_total": s["short_walk_events"]["total"], "short_walk_rate": s["short_walk_events"]["detection_rate"]})
    pd.DataFrame(table).to_csv(OUT / "magnitude_validation_continuous_comparison.csv", index=False)
    print(pd.DataFrame(table).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

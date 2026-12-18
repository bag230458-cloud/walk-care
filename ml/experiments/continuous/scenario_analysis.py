from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_features import extract_imu_features
from ml.experiments.continuous.continuous_stream import RAW_DATA, USECOLS, prepare_signals, window_array
from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
OUT = ROOT / "ml" / "experiments" / "continuous"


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
    pred = pd.read_csv(OUT / "continuous_window_predictions.csv")
    causal = pred[(pred["mode"] == "causal") & (pred["target_valid"])].copy()
    scenario_ranges = {}
    run_stats = {"short_walk_stop_runs": 0, "long_walk_runs": 0, "direct_0_to_1_transitions": 0, "direct_1_to_0_transitions": 0}
    standing_feature_rows = []
    for path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(path.parent.name)
        if pid not in test_participants:
            continue
        df = pd.read_csv(path, usecols=USECOLS, skipinitialspace=True)
        ts = df["Timestamp"].to_numpy(dtype=float)
        act = df["Activity"].to_numpy(dtype=int)
        runs = contiguous_runs(act)
        ranges_short = []
        ranges_long = []
        for i, (s, e, code) in enumerate(runs):
            if code != 1:
                continue
            duration = float(ts[e - 1] - ts[s] + 0.0125)
            prev_code = runs[i - 1][2] if i > 0 else None
            next_code = runs[i + 1][2] if i + 1 < len(runs) else None
            if duration >= 10.0:
                run_stats["long_walk_runs"] += 1
                ranges_long.append((float(ts[s]), float(ts[e - 1] + 0.0125), duration))
            if duration <= 5.0 and ((prev_code == 0 and next_code == 0) or prev_code == 0 or next_code == 0):
                run_stats["short_walk_stop_runs"] += 1
                ranges_short.append((float(ts[s]), float(ts[e - 1] + 0.0125), duration))
        scenario_ranges[(pid, path.name)] = {"short": ranges_short, "long": ranges_long}
        signals, act50, length = prepare_signals(df, "causal")
        file_pred = causal[(causal["participant_id"] == pid) & (causal["file"] == path.name)]
        stable_standing = file_pred[(file_pred["category"] == "stable") & (file_pred["true_label"] == "standing")]
        for end_sec in stable_standing["end_sec"].tolist():
            end_idx = int(round(float(end_sec) * 50))
            if end_idx < 99 or end_idx >= length:
                continue
            window = window_array(signals, end_idx)
            extracted = extract_imu_features(window[0:3].T, window[3:6].T, window[6:9].T, window[9:12].T)
            if extracted["valid"]:
                standing_feature_rows.append({"participant_id": pid, "file": path.name, "end_sec": end_sec, "gyro_mag_std_left": extracted["values"]["gyro_mag_std_left"]})

    def scenario_metrics(ranges_key: str):
        rows = []
        for (pid, file), ranges in scenario_ranges.items():
            file_pred = causal[(causal["participant_id"] == pid) & (causal["file"] == file)]
            for start, end, duration in ranges[ranges_key]:
                sub = file_pred[(file_pred["end_sec"] >= start - 1.0) & (file_pred["end_sec"] <= end + 1.0)]
                if len(sub):
                    rows.append(sub)
        if not rows:
            return {"windows_target": 0, "note": "조건에 해당하는 50Hz 2초 윈도우 없음"}
        sub = pd.concat(rows, ignore_index=True).drop_duplicates(["participant_id", "file", "end_sec"])
        valid = sub[sub["lr_pred"].notna()]
        hold = int(len(sub) - len(valid))
        result = {"windows_target": int(len(sub)), "classified": int(len(valid)), "hold_count": hold, "hold_rate": float(hold / len(sub))}
        if len(valid) and len(valid["true_label"].unique()) == 2:
            yt = valid["true_label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
            yp = valid["lr_pred"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
            m = metrics_from_predictions(yt, yp)
            result.update({"accuracy": m["accuracy"], "balanced_accuracy": m["balanced_accuracy"], "macro_f1": m["macro_f1"], "errors": int(np.sum(yt != yp)), "false_positives": m["confusion_matrix"]["fp"], "false_negatives": m["confusion_matrix"]["fn"]})
        elif len(valid):
            yt = valid["true_label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
            yp = valid["lr_pred"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
            result.update({"accuracy": float(np.mean(yt == yp)), "balanced_accuracy": None, "macro_f1": None, "errors": int(np.sum(yt != yp)), "note": "평가 구간에 한 클래스만 존재해 macro F1/balanced accuracy 미확인"})
        return result

    long_walking = scenario_metrics("long")
    short_walk = scenario_metrics("short")

    # speed change not labeled
    speed_change = {"status": "미실시", "reason": "SIMUL에는 보행 속도 정답 라벨이 없어 걷는 속도 변화 구간을 정답 기준으로 평가할 수 없음"}
    # standing foot movement proxy
    if standing_feature_rows:
        sf = pd.DataFrame(standing_feature_rows).merge(causal, on=["participant_id", "file", "end_sec"], how="left")
        threshold = float(sf["gyro_mag_std_left"].quantile(0.75))
        high = sf[sf["gyro_mag_std_left"] >= threshold]
        low = sf[sf["gyro_mag_std_left"] < threshold]
        def standing_summary(sub):
            classified = sub[sub["lr_pred"].notna()]
            return {"windows": int(len(sub)), "hold_rate": float(sub["lr_hold"].mean()) if len(sub) else None, "false_positive_rate_stable_standing": float((classified["lr_pred"] == "walking").mean()) if len(classified) else None, "accuracy": float(np.mean(classified["true_label"] == classified["lr_pred"])) if len(classified) else None}
        foot_movement = {"status": "proxy", "note": "SIMUL에 '서서 발만 움직임' 별도 라벨이 없어 stable standing 윈도우의 gyro_mag_std_left 상위 25%를 proxy로 분석", "threshold_gyro_mag_std_left": threshold, "high_foot_motion_quartile": standing_summary(high), "lower_quartile_groups": standing_summary(low)}
    else:
        foot_movement = {"status": "미실시", "reason": "stable standing 윈도우 특징을 계산하지 못함"}

    payload = {
        "causal_lr": {
            "short_walk_then_stop": {"runs": run_stats["short_walk_stop_runs"], "metrics": short_walk},
            "long_continuous_walk": {"runs": run_stats["long_walk_runs"], "metrics": long_walking},
            "walking_speed_change": speed_change,
            "standing_with_foot_movement_proxy": foot_movement,
        },
        "note": "정답 라벨은 전처리·입력에 사용하지 않았고 추론 후 평가에만 사용. 전환 분석은 ml/experiments/continuous/continuous_results.json 참조.",
    }
    (OUT / "continuous_scenarios.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

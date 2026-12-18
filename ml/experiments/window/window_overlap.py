from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_SOURCE_FS_HZ, IMU_TARGET_FS_HZ
from app.imu_features import extract_imu_features
from app.imu_preprocess import preprocess_imu_stream
from ml.training.metrics_utils import metrics_from_predictions

RAW_DATA = ROOT / "ml" / "data" / "raw" / "SIMUL-dataset-master" / "data" / "by-person"
PROCESSED = ROOT / "ml" / "data" / "processed"
OUT = ROOT / "ml" / "experiments" / "window"
SEED = 42
LABEL_MAP = {0: "standing", 1: "walking"}
USECOLS = [
    "Timestamp", "Activity",
    "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1",
    "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2",
]
COLUMNS = {
    "accel_left": ["AccelX_1", "AccelY_1", "AccelZ_1"],
    "gyro_left": ["GyroX_1", "GyroY_1", "GyroZ_1"],
    "accel_right": ["AccelX_2", "AccelY_2", "AccelZ_2"],
    "gyro_right": ["GyroX_2", "GyroY_2", "GyroZ_2"],
}
CONFIGS = {
    "w1s_step1s": (50, 50),
    "w2s_step1s": (100, 50),
    "w2s_step2s": (100, 100),
    "w3s_step1s": (150, 50),
}


def contiguous_runs(activity: np.ndarray):
    runs = []
    start = 0
    for idx in range(1, len(activity) + 1):
        if idx == len(activity) or activity[idx] != activity[start]:
            runs.append((start, idx, int(activity[start])))
            start = idx
    return runs


def make_lr():
    return Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=1.0, max_iter=3000, solver="lbfgs", random_state=SEED))])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    split = json.loads((PROCESSED / "split.json").read_text(encoding="utf-8"))
    participant_split = {}
    for key, name in (("train_participants", "train"), ("validation_participants", "validation"), ("test_participants", "test")):
        for pid in split[key]:
            participant_split[int(pid)] = name
    feature_names = json.loads((ROOT / "ml" / "models" / "feature_names.json").read_text(encoding="utf-8"))["feature_names"]
    rows_by = {cfg: {"train": [], "validation": [], "test": []} for cfg in CONFIGS}
    for csv_path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(csv_path.parent.name)
        split_name = participant_split.get(pid)
        if split_name is None:
            continue
        df = pd.read_csv(csv_path, usecols=USECOLS, skipinitialspace=True)
        ts = df["Timestamp"].to_numpy(dtype=float)
        activity = df["Activity"].to_numpy(dtype=int)
        arrays = {k: df[cols].to_numpy(dtype=float) for k, cols in COLUMNS.items()}
        for run_idx, (start, end, code) in enumerate(contiguous_runs(activity)):
            if code not in LABEL_MAP or end - start < int(2.0 * IMU_SOURCE_FS_HZ):
                continue
            try:
                la, lg = preprocess_imu_stream(arrays["accel_left"][start:end], arrays["gyro_left"][start:end], source_fs=IMU_SOURCE_FS_HZ, target_fs=IMU_TARGET_FS_HZ)
                ra, rg = preprocess_imu_stream(arrays["accel_right"][start:end], arrays["gyro_right"][start:end], source_fs=IMU_SOURCE_FS_HZ, target_fs=IMU_TARGET_FS_HZ)
            except ValueError:
                continue
            seg_start = float(ts[start])
            for cfg, (window_samples, step_samples) in CONFIGS.items():
                if len(la) < window_samples:
                    continue
                for win_idx, w_start in enumerate(range(0, len(la) - window_samples + 1, step_samples)):
                    w_end = w_start + window_samples
                    result = extract_imu_features(la[w_start:w_end], lg[w_start:w_end], ra[w_start:w_end], rg[w_start:w_end], sample_rate_hz=IMU_TARGET_FS_HZ, window_samples=window_samples)
                    if not result["valid"]:
                        continue
                    row = {
                        "participant_id": pid,
                        "file": csv_path.name,
                        "segment_index": run_idx,
                        "window_index": win_idx,
                        "label": LABEL_MAP[code],
                        "start_time_sec": seg_start + w_start / IMU_TARGET_FS_HZ,
                        "end_time_sec": seg_start + w_end / IMU_TARGET_FS_HZ,
                    }
                    row.update(result["values"])
                    rows_by[cfg][split_name].append(row)
    results = []
    overlap_results = []
    for cfg, (window_samples, step_samples) in CONFIGS.items():
        frames = {s: pd.DataFrame(rows_by[cfg][s]) for s in ("train", "validation", "test")}
        X_train = frames["train"][feature_names].to_numpy(dtype=np.float64)
        y_train = frames["train"]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
        X_val = frames["validation"][feature_names].to_numpy(dtype=np.float64)
        y_val = frames["validation"]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
        X_test = frames["test"][feature_names].to_numpy(dtype=np.float64)
        y_test = frames["test"]["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=np.int64)
        model = make_lr()
        model.fit(X_train, y_train)
        val_metrics = metrics_from_predictions(y_val, model.predict(X_val))
        test_pred = model.predict(X_test)
        test_metrics = metrics_from_predictions(y_test, test_pred)
        results.append({
            "config": cfg,
            "window_seconds": window_samples / IMU_TARGET_FS_HZ,
            "step_seconds": step_samples / IMU_TARGET_FS_HZ,
            "window_samples": window_samples,
            "step_samples": step_samples,
            "n_train": len(frames["train"]),
            "n_validation": len(frames["validation"]),
            "n_test": len(frames["test"]),
            "train_accuracy": float(np.mean(model.predict(X_train) == y_train)),
            "val_accuracy": val_metrics["accuracy"],
            "val_balanced_accuracy": val_metrics["balanced_accuracy"],
            "val_macro_f1": val_metrics["macro_f1"],
            "test_accuracy": test_metrics["accuracy"],
            "test_balanced_accuracy": test_metrics["balanced_accuracy"],
            "test_macro_f1": test_metrics["macro_f1"],
            "test_walking_precision": test_metrics["walking_precision"],
            "test_walking_recall": test_metrics["walking_recall"],
            "test_walking_f1": test_metrics["walking_f1"],
            "test_standing_f1": test_metrics["standing_f1"],
            "test_false_positives": test_metrics["confusion_matrix"]["fp"],
            "test_false_negatives": test_metrics["confusion_matrix"]["fn"],
        })
        if cfg == "w2s_step1s":
            meta_test = frames["test"][["participant_id", "file", "segment_index", "window_index", "label", "start_time_sec", "end_time_sec"]].copy()
            meta_test["true_label"] = meta_test["label"]
            meta_test["pred_label"] = ["walking" if p == 1 else "standing" for p in test_pred]
            meta_test["prob_walking"] = model.predict_proba(X_test)[:, 1]
            meta_test["correct"] = meta_test["true_label"] == meta_test["pred_label"]
            meta_test.to_csv(OUT / "w2s_step1s_test_predictions.csv", index=False)
            even_mask = (meta_test["window_index"] % 2 == 0).to_numpy()
            m_even = metrics_from_predictions(y_test[even_mask], test_pred[even_mask])
            odd_mask = ~even_mask
            m_odd = metrics_from_predictions(y_test[odd_mask], test_pred[odd_mask]) if len(np.unique(y_test[odd_mask])) == 2 else None
            overlap_results = [
                {"evaluation_set": "all_test_windows_50pct_overlap", "n_windows": int(len(y_test)), **{f"metric_{k}": v for k, v in test_metrics.items() if isinstance(v, (int, float))}, "fp": test_metrics["confusion_matrix"]["fp"], "fn": test_metrics["confusion_matrix"]["fn"]},
                {"evaluation_set": "non_overlapping_even_windows", "n_windows": int(even_mask.sum()), **{f"metric_{k}": v for k, v in m_even.items() if isinstance(v, (int, float))}, "fp": m_even["confusion_matrix"]["fp"], "fn": m_even["confusion_matrix"]["fn"]},
            ]
            if m_odd:
                overlap_results.append({"evaluation_set": "overlapping_odd_windows", "n_windows": int(odd_mask.sum()), **{f"metric_{k}": v for k, v in m_odd.items() if isinstance(v, (int, float))}, "fp": m_odd["confusion_matrix"]["fp"], "fn": m_odd["confusion_matrix"]["fn"]})
            pd.DataFrame(overlap_results).to_csv(OUT / "overlap_evaluation.csv", index=False)
        print("done", cfg, "test_macro_f1", round(test_metrics["macro_f1"], 5), flush=True)
    df = pd.DataFrame(results)
    df.to_csv(OUT / "window_results.csv", index=False)
    payload = {
        "method": "동일 22/5/5 참여자 분할, 동일 20Hz 저역통과+50Hz 리샘플, 동일 고정 36특징·LR(alpha=1.0). 윈도우 길이/이동 간격별 특징과 모델을 다시 계산.",
        "note": "특징 36개는 2D train/validation에서 선택된 고정 목록이며 윈도우 길이별로 재선택하지 않았음. 테스트 참여자는 동일.",
        "results": results,
        "overlap_evaluation": overlap_results,
        "elapsed_seconds": round(time.time() - started, 2),
        "seed": SEED,
    }
    (OUT / "window_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(df[["config", "n_train", "n_test", "val_macro_f1", "test_accuracy", "test_balanced_accuracy", "test_macro_f1", "test_false_positives", "test_false_negatives"]].to_string(index=False))
    print(json.dumps(overlap_results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

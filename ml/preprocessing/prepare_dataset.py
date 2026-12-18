from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import (
    IMU_CONTRACT_VERSION,
    IMU_SOURCE_FS_HZ,
    IMU_STEP_SAMPLES,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_CANDIDATE_FEATURES,
)
from app.imu_features import extract_imu_features
from app.imu_preprocess import preprocess_imu_stream, window_indices

RAW_DATA = ROOT / "ml" / "data" / "raw" / "SIMUL-dataset-master" / "data" / "by-person"
PROCESSED_DIR = ROOT / "ml" / "data" / "processed"
EDA_SUMMARY = ROOT / "ml" / "evaluation" / "eda_summary.json"
SPLIT_PATH = PROCESSED_DIR / "split.json"
SEED = 42
LABEL_MAP = {0: "standing", 1: "walking"}
USECOLS = [
    "Timestamp", "Activity",
    "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1",
    "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2",
]
LABEL_COLUMNS = {
    "accel_left": ["AccelX_1", "AccelY_1", "AccelZ_1"],
    "gyro_left": ["GyroX_1", "GyroY_1", "GyroZ_1"],
    "accel_right": ["AccelX_2", "AccelY_2", "AccelZ_2"],
    "gyro_right": ["GyroX_2", "GyroY_2", "GyroZ_2"],
}


def make_split() -> dict:
    summary = json.loads(EDA_SUMMARY.read_text(encoding="utf-8"))
    participants = sorted(p["participant_id"] for p in summary["participants"])
    rng = np.random.default_rng(SEED)
    order = list(participants)
    rng.shuffle(order)
    test_ids = sorted(int(x) for x in order[:5])
    val_ids = sorted(int(x) for x in order[5:10])
    train_ids = sorted(int(x) for x in order[10:])
    return {
        "seed": SEED,
        "method": "participant-level random split before window generation; 22/5/5 of 32 participants",
        "train_participants": train_ids,
        "validation_participants": val_ids,
        "test_participants": test_ids,
        "source": "SIMUL CC-BY-SA-4.0 commit ee7eb4e89bf33a17cafb4268207b802773427493",
    }


def contiguous_runs(activity: np.ndarray) -> list[tuple[int, int, int]]:
    runs = []
    start = 0
    for idx in range(1, len(activity) + 1):
        if idx == len(activity) or activity[idx] != activity[start]:
            runs.append((start, idx, int(activity[start])))
            start = idx
    return runs


def main() -> None:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    if SPLIT_PATH.exists():
        split = json.loads(SPLIT_PATH.read_text(encoding="utf-8"))
    else:
        split = make_split()
        SPLIT_PATH.write_text(json.dumps(split, ensure_ascii=False, indent=2), encoding="utf-8")
    participant_to_split = {}
    for key, split_name in (("train_participants", "train"), ("validation_participants", "validation"), ("test_participants", "test")):
        for pid in split[key]:
            participant_to_split[int(pid)] = split_name

    rows_by_split: dict[str, list[dict]] = {"train": [], "validation": [], "test": []}
    stats = {
        "files_read": 0,
        "segments_total": 0,
        "segments_used": 0,
        "segments_too_short": 0,
        "segments_filter_error": 0,
        "windows_attempted": 0,
        "windows_invalid_features": 0,
        "windows_by_split_label": {},
        "windows_by_participant": {},
        "invalid_reasons": {},
    }
    started = time.time()
    for csv_path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(csv_path.parent.name)
        split_name = participant_to_split.get(pid)
        if split_name is None:
            continue
        df = pd.read_csv(csv_path, usecols=USECOLS, skipinitialspace=True)
        stats["files_read"] += 1
        ts = df["Timestamp"].to_numpy(dtype=float)
        activity = df["Activity"].to_numpy(dtype=int)
        arrays = {key: df[cols].to_numpy(dtype=float) for key, cols in LABEL_COLUMNS.items()}
        for run_idx, (start, end, code) in enumerate(contiguous_runs(activity)):
            if code not in LABEL_MAP:
                continue
            stats["segments_total"] += 1
            length = end - start
            if length < int(2.0 * IMU_SOURCE_FS_HZ):
                stats["segments_too_short"] += 1
                continue
            seg_acc_l = arrays["accel_left"][start:end]
            seg_gyro_l = arrays["gyro_left"][start:end]
            seg_acc_r = arrays["accel_right"][start:end]
            seg_gyro_r = arrays["gyro_right"][start:end]
            try:
                la, lg = preprocess_imu_stream(seg_acc_l, seg_gyro_l, source_fs=IMU_SOURCE_FS_HZ, target_fs=IMU_TARGET_FS_HZ)
                ra, rg = preprocess_imu_stream(seg_acc_r, seg_gyro_r, source_fs=IMU_SOURCE_FS_HZ, target_fs=IMU_TARGET_FS_HZ)
            except ValueError:
                stats["segments_filter_error"] += 1
                continue
            stats["segments_used"] += 1
            indices = window_indices(len(la), IMU_WINDOW_SAMPLES, IMU_STEP_SAMPLES)
            seg_start_time = float(ts[start])
            label = LABEL_MAP[code]
            for win_idx, (w_start, w_end) in enumerate(indices):
                stats["windows_attempted"] += 1
                result = extract_imu_features(
                    la[w_start:w_end], lg[w_start:w_end], ra[w_start:w_end], rg[w_start:w_end],
                    sample_rate_hz=IMU_TARGET_FS_HZ,
                    window_samples=IMU_WINDOW_SAMPLES,
                )
                if not result["valid"]:
                    stats["windows_invalid_features"] += 1
                    for reason in result["reasons"]:
                        stats["invalid_reasons"][reason] = stats["invalid_reasons"].get(reason, 0) + 1
                    continue
                row = {
                    "participant_id": pid,
                    "file": csv_path.name,
                    "segment_index": run_idx,
                    "window_index": win_idx,
                    "label": label,
                    "label_code": code,
                    "start_time_sec": seg_start_time + w_start / IMU_TARGET_FS_HZ,
                    "end_time_sec": seg_start_time + w_end / IMU_TARGET_FS_HZ,
                    "source_fs_hz": IMU_SOURCE_FS_HZ,
                    "target_fs_hz": IMU_TARGET_FS_HZ,
                    "window_samples": IMU_WINDOW_SAMPLES,
                }
                row.update(result["values"])
                rows_by_split[split_name].append(row)
    for split_name, rows in rows_by_split.items():
        frame = pd.DataFrame(rows)
        frame.to_csv(PROCESSED_DIR / f"{split_name}_features.csv", index=False)
        counts = frame["label"].value_counts().to_dict() if len(frame) else {}
        stats["windows_by_split_label"][split_name] = {str(k): int(v) for k, v in counts.items()}
        pcounts = frame.groupby(["participant_id", "label"]).size().unstack(fill_value=0).to_dict(orient="index") if len(frame) else {}
        stats["windows_by_participant"][split_name] = {
            str(int(pid)): {str(label): int(count) for label, count in counts.items()} for pid, counts in pcounts.items()
        }
    metadata = {
        "contract_version": IMU_CONTRACT_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "elapsed_seconds": round(time.time() - started, 2),
        "split": split,
        "preprocessing": {
            "source_fs_hz": IMU_SOURCE_FS_HZ,
            "target_fs_hz": IMU_TARGET_FS_HZ,
            "lowpass": "Butterworth order 4, cutoff 20Hz, zero-phase sosfiltfilt at 80Hz before resampling",
            "resampling": "scipy.signal.resample_poly 80Hz -> 50Hz (up=5, down=8)",
            "window_samples_50hz": IMU_WINDOW_SAMPLES,
            "window_seconds": 2.0,
            "step_samples_50hz": IMU_STEP_SAMPLES,
            "step_seconds": 1.0,
            "window_segmentation": "contiguous same-participant/same-file/same-activity segments only; windows never cross labels/files/participants",
            "label_map": {"0": "standing", "1": "walking"},
            "excluded_activities": {"2": "stairs_up", "3": "stairs_down", "4": "elevator_up", "5": "elevator_down"},
            "accel_unit": "m/s^2 (gravity included, SIMUL Accel columns)",
            "gyro_unit": "rad/s",
            "lowpass_reason": "80Hz raw signal low-pass at 20Hz to suppress impact noise and stay well below 25Hz Nyquist after 50Hz resampling; preserves walking 0.5-5Hz dynamics",
            "orientation_handling": "orientation-invariant vector magnitudes, magnitude differences/correlations and spectral/autocorrelation features; raw axes not used",
        },
        "feature_names": list(IMU_CANDIDATE_FEATURES),
        "feature_count": len(IMU_CANDIDATE_FEATURES),
        "stats": stats,
    }
    (PROCESSED_DIR / "dataset_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"split": split, "windows": {k: len(v) for k, v in rows_by_split.items()}, "stats": {k: v for k, v in stats.items() if k not in ("invalid_reasons", "windows_by_participant")}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

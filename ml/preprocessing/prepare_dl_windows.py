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
    IMU_ACCEL_INCLUDES_GRAVITY,
    IMU_ACCEL_UNIT,
    IMU_CONTRACT_VERSION,
    IMU_GYRO_UNIT,
    IMU_SOURCE_FS_HZ,
    IMU_STEP_SAMPLES,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_WINDOW_SECONDS,
)
from app.imu_preprocess import preprocess_imu_stream, window_indices

RAW_DATA = ROOT / "ml" / "data" / "raw" / "SIMUL-dataset-master" / "data" / "by-person"
PROCESSED_DIR = ROOT / "ml" / "data" / "processed"
DL_DIR = PROCESSED_DIR / "dl"
SPLIT_PATH = PROCESSED_DIR / "split.json"
LABEL_MAP = {0: "standing", 1: "walking"}
USECOLS = [
    "Timestamp", "Activity",
    "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1",
    "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2",
]
CHANNEL_NAMES = [
    "left_accel_x", "left_accel_y", "left_accel_z",
    "left_gyro_x", "left_gyro_y", "left_gyro_z",
    "right_accel_x", "right_accel_y", "right_accel_z",
    "right_gyro_x", "right_gyro_y", "right_gyro_z",
]
COLUMNS = {
    "accel_left": ["AccelX_1", "AccelY_1", "AccelZ_1"],
    "gyro_left": ["GyroX_1", "GyroY_1", "GyroZ_1"],
    "accel_right": ["AccelX_2", "AccelY_2", "AccelZ_2"],
    "gyro_right": ["GyroX_2", "GyroY_2", "GyroZ_2"],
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
    DL_DIR.mkdir(parents=True, exist_ok=True)
    split = json.loads(SPLIT_PATH.read_text(encoding="utf-8"))
    participant_to_split = {}
    for key, split_name in (("train_participants", "train"), ("validation_participants", "validation"), ("test_participants", "test")):
        for pid in split[key]:
            participant_to_split[int(pid)] = split_name
    windows_by_split: dict[str, list[np.ndarray]] = {"train": [], "validation": [], "test": []}
    meta_rows: dict[str, list[dict]] = {"train": [], "validation": [], "test": []}
    labels_by_split: dict[str, list[int]] = {"train": [], "validation": [], "test": []}
    started = time.time()
    for csv_path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(csv_path.parent.name)
        split_name = participant_to_split.get(pid)
        if split_name is None:
            continue
        df = pd.read_csv(csv_path, usecols=USECOLS, skipinitialspace=True)
        ts = df["Timestamp"].to_numpy(dtype=float)
        activity = df["Activity"].to_numpy(dtype=int)
        arrays = {key: df[cols].to_numpy(dtype=float) for key, cols in COLUMNS.items()}
        for run_idx, (start, end, code) in enumerate(contiguous_runs(activity)):
            if code not in LABEL_MAP:
                continue
            if end - start < int(2.0 * IMU_SOURCE_FS_HZ):
                continue
            try:
                la, lg = preprocess_imu_stream(arrays["accel_left"][start:end], arrays["gyro_left"][start:end], source_fs=IMU_SOURCE_FS_HZ, target_fs=IMU_TARGET_FS_HZ)
                ra, rg = preprocess_imu_stream(arrays["accel_right"][start:end], arrays["gyro_right"][start:end], source_fs=IMU_SOURCE_FS_HZ, target_fs=IMU_TARGET_FS_HZ)
            except ValueError:
                continue
            indices = window_indices(len(la), IMU_WINDOW_SAMPLES, IMU_STEP_SAMPLES)
            seg_start_time = float(ts[start])
            label = LABEL_MAP[code]
            for win_idx, (w_start, w_end) in enumerate(indices):
                window = np.concatenate(
                    [
                        la[w_start:w_end],
                        lg[w_start:w_end],
                        ra[w_start:w_end],
                        rg[w_start:w_end],
                    ],
                    axis=1,
                ).T.astype(np.float32)
                if window.shape != (12, IMU_WINDOW_SAMPLES) or not np.isfinite(window).all():
                    continue
                windows_by_split[split_name].append(window)
                labels_by_split[split_name].append(code)
                meta_rows[split_name].append(
                    {
                        "participant_id": pid,
                        "file": csv_path.name,
                        "segment_index": run_idx,
                        "window_index": win_idx,
                        "label": label,
                        "label_code": code,
                        "start_time_sec": seg_start_time + w_start / IMU_TARGET_FS_HZ,
                        "end_time_sec": seg_start_time + w_end / IMU_TARGET_FS_HZ,
                    }
                )
    normalization = {}
    for split_name in ("train", "validation", "test"):
        X = np.stack(windows_by_split[split_name], axis=0).astype(np.float32)
        y = np.asarray(labels_by_split[split_name], dtype=np.int64)
        meta = pd.DataFrame(meta_rows[split_name])
        feature_meta = pd.read_csv(PROCESSED_DIR / f"{split_name}_features.csv")
        if len(X) != len(feature_meta) or len(meta) != len(feature_meta):
            raise RuntimeError(f"{split_name} 윈도우 수가 특징 테이블과 다릅니다: {len(X)} vs {len(feature_meta)}")
        for col in ("participant_id", "file", "segment_index", "window_index", "label"):
            if not np.array_equal(meta[col].to_numpy(), feature_meta[col].to_numpy()):
                raise RuntimeError(f"{split_name} 메타데이터 불일치: {col}")
        np.save(DL_DIR / f"{split_name}_windows.npy", X)
        np.save(DL_DIR / f"{split_name}_labels.npy", y)
        meta.to_csv(DL_DIR / f"{split_name}_meta.csv", index=False)
        if split_name == "train":
            channel_mean = X.mean(axis=(0, 2)).astype(np.float64)
            channel_std = X.std(axis=(0, 2)).astype(np.float64)
            channel_std = np.where(channel_std < 1e-8, 1.0, channel_std)
            normalization = {
                "mean": [float(v) for v in channel_mean],
                "std": [float(v) for v in channel_std],
            }
    metadata = {
        "contract_version": "dl-imu-v1",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "elapsed_seconds": round(time.time() - started, 2),
        "split": split,
        "input_shape": ["N", 12, 100],
        "channels": CHANNEL_NAMES,
        "channel_units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
        "source_fs_hz": IMU_SOURCE_FS_HZ,
        "target_fs_hz": IMU_TARGET_FS_HZ,
        "window_samples": IMU_WINDOW_SAMPLES,
        "window_seconds": IMU_WINDOW_SECONDS,
        "step_samples": IMU_STEP_SAMPLES,
        "normalization": normalization,
        "normalization_fit": "train_windows_only",
        "label_map": {"0": "standing", "1": "walking"},
        "counts": {
            name: {
                "total": int(len(windows_by_split[name])),
                "standing": int(sum(1 for v in labels_by_split[name] if v == 0)),
                "walking": int(sum(1 for v in labels_by_split[name] if v == 1)),
            }
            for name in ("train", "validation", "test")
        },
    }
    (DL_DIR / "dl_dataset_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"counts": metadata["counts"], "normalization": normalization, "channels": CHANNEL_NAMES}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

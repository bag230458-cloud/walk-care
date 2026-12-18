from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW_ROOT = ROOT / "ml" / "data" / "raw" / "SIMUL-dataset-master"
DATA_ROOT = RAW_ROOT / "data" / "by-person"
FIG_DIR = ROOT / "ml" / "figures"
REPORT_DIR = ROOT / "ml" / "reports"
EVAL_DIR = ROOT / "ml" / "evaluation"

ACTIVITY_LABELS = {
    0: "서 있기",
    1: "걷기",
    2: "계단 오르기",
    3: "계단 내리기",
    4: "엘리베이터 상승",
    5: "엘리베이터 하강",
}
USECOLS = [
    "Timestamp", "Activity",
    "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1",
    "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2",
]
XSENS_ACCEL_FULL_SCALE = 160.0
XSENS_GYRO_FULL_SCALE = 2000.0 * np.pi / 180.0


def setup_plot() -> None:
    plt.rcParams["font.family"] = ["Apple SD Gothic Neo", "AppleGothic", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False


def mag(df: pd.DataFrame, cols: list[str]) -> np.ndarray:
    return np.sqrt(np.square(df[cols].to_numpy(dtype=float)).sum(axis=1))


def find_longest_run(activity: np.ndarray, label: int) -> tuple[int, int]:
    best = (0, 0)
    start = None
    for idx, value in enumerate(activity):
        if value == label and start is None:
            start = idx
        elif value != label and start is not None:
            if idx - start > best[1] - best[0]:
                best = (start, idx)
            start = None
    if start is not None and len(activity) - start > best[1] - best[0]:
        best = (start, len(activity))
    return best


def plot_activity_distribution(activity_minutes: dict[str, float]) -> None:
    labels = list(activity_minutes.keys())
    values = [activity_minutes[k] for k in labels]
    colors = ["#2e5d7a" if k == "서 있기" else "#1f6b4f" if k == "걷기" else "#b8b2a3" for k in labels]
    fig, ax = plt.subplots(figsize=(10, 5))
    bars = ax.bar(labels, values, color=colors)
    ax.set_title("SIMUL 활동별 데이터 분포 (전체 32명)", fontsize=14, pad=12)
    ax.set_ylabel("측정 시간 (분)")
    ax.set_xlabel("활동 라벨")
    ax.grid(axis="y", alpha=0.25)
    for bar, value in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height(), f"{value:.1f}분", ha="center", va="bottom", fontsize=9)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "01_activity_distribution.png", dpi=160)
    plt.close(fig)


def plot_participant_distribution(participant_rows: list[dict]) -> None:
    participants = [str(r["participant_id"]) for r in participant_rows]
    keys = ["서 있기", "걷기", "계단 오르기", "계단 내리기", "엘리베이터 상승", "엘리베이터 하강"]
    colors = ["#2e5d7a", "#1f6b4f", "#b1731b", "#a63a2a", "#5b4b8a", "#8c7bb5"]
    bottoms = np.zeros(len(participants))
    fig, ax = plt.subplots(figsize=(13, 8))
    for key, color in zip(keys, colors):
        values = np.array([p["activity_minutes"].get(key, 0.0) for p in participant_rows])
        ax.barh(participants, values, left=bottoms, color=color, label=key)
        bottoms += values
    ax.set_title("참여자별 활동 데이터 분포 (측정 시간, 분)", fontsize=14, pad=12)
    ax.set_xlabel("측정 시간 (분)")
    ax.set_ylabel("참여자 ID")
    ax.legend(ncol=3, fontsize=8, loc="lower right")
    ax.grid(axis="x", alpha=0.25)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "02_participant_distribution.png", dpi=160)
    plt.close(fig)


def load_recording(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, usecols=USECOLS, skipinitialspace=True)


def plot_walking_vs_standing(file_path: Path) -> None:
    df = load_recording(file_path)
    activity = df["Activity"].to_numpy()
    t = df["Timestamp"].to_numpy(dtype=float)
    acc_l = mag(df, ["AccelX_1", "AccelY_1", "AccelZ_1"])
    acc_r = mag(df, ["AccelX_2", "AccelY_2", "AccelZ_2"])
    gyro_l = mag(df, ["GyroX_1", "GyroY_1", "GyroZ_1"])
    gyro_r = mag(df, ["GyroX_2", "GyroY_2", "GyroZ_2"])
    fs = 80
    n = fs * 5
    w0, w1 = find_longest_run(activity, 1)
    s0, s1 = find_longest_run(activity, 0)
    w_idx = np.arange(min(w0, w1 - n), min(w0, w1 - n) + n)
    s_idx = np.arange(min(s0, s1 - n), min(s0, s1 - n) + n)
    t_rel = np.arange(n) / fs

    fig, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    axes[0].plot(t_rel, acc_l[w_idx], label="왼발 가속도 크기", color="#1f6b4f")
    axes[0].plot(t_rel, acc_r[w_idx], label="오른발 가속도 크기", color="#a55a0a", alpha=0.8)
    axes[0].set_title("걷기 상태 가속도 크기 시계열", fontsize=13)
    axes[0].set_ylabel("가속도 크기 (m/s²)")
    axes[0].legend()
    axes[0].grid(alpha=0.25)
    axes[1].plot(t_rel, acc_l[s_idx], label="왼발 가속도 크기", color="#1f6b4f")
    axes[1].plot(t_rel, acc_r[s_idx], label="오른발 가속도 크기", color="#a55a0a", alpha=0.8)
    axes[1].set_title("서 있기 상태 가속도 크기 시계열", fontsize=13)
    axes[1].set_xlabel("시간 (초)")
    axes[1].set_ylabel("가속도 크기 (m/s²)")
    axes[1].legend()
    axes[1].grid(alpha=0.25)
    fig.suptitle(f"걷기와 정지 상태 가속도 비교 · 참여자 0 · {file_path.name}", fontsize=14)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(FIG_DIR / "03_accel_walking_vs_standing.png", dpi=160)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    axes[0].plot(t_rel, gyro_l[w_idx], label="왼발 각속도 크기", color="#2e5d7a")
    axes[0].plot(t_rel, gyro_r[w_idx], label="오른발 각속도 크기", color="#a63a2a", alpha=0.8)
    axes[0].set_title("걷기 상태 각속도 크기 시계열", fontsize=13)
    axes[0].set_ylabel("각속도 크기 (rad/s)")
    axes[0].legend()
    axes[0].grid(alpha=0.25)
    axes[1].plot(t_rel, gyro_l[s_idx], label="왼발 각속도 크기", color="#2e5d7a")
    axes[1].plot(t_rel, gyro_r[s_idx], label="오른발 각속도 크기", color="#a63a2a", alpha=0.8)
    axes[1].set_title("서 있기 상태 각속도 크기 시계열", fontsize=13)
    axes[1].set_xlabel("시간 (초)")
    axes[1].set_ylabel("각속도 크기 (rad/s)")
    axes[1].legend()
    axes[1].grid(alpha=0.25)
    fig.suptitle(f"걷기와 정지 상태 각속도 비교 · 참여자 0 · {file_path.name}", fontsize=14)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(FIG_DIR / "04_gyro_walking_vs_standing.png", dpi=160)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    axes[0].plot(t_rel, acc_l[w_idx], label="왼발", color="#1f6b4f")
    axes[0].plot(t_rel, acc_r[w_idx], label="오른발", color="#a55a0a", alpha=0.85)
    axes[0].set_title("걷기 중 좌우 발 가속도 크기 비교", fontsize=13)
    axes[0].set_ylabel("가속도 크기 (m/s²)")
    axes[0].legend()
    axes[0].grid(alpha=0.25)
    axes[1].plot(t_rel, gyro_l[w_idx], label="왼발", color="#2e5d7a")
    axes[1].plot(t_rel, gyro_r[w_idx], label="오른발", color="#a63a2a", alpha=0.85)
    axes[1].set_title("걷기 중 좌우 발 각속도 크기 비교", fontsize=13)
    axes[1].set_xlabel("시간 (초)")
    axes[1].set_ylabel("각속도 크기 (rad/s)")
    axes[1].legend()
    axes[1].grid(alpha=0.25)
    fig.suptitle("좌우 발 센서 신호 비교 (걷기 5초 구간)", fontsize=14)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(FIG_DIR / "05_left_right_signal_comparison.png", dpi=160)
    plt.close(fig)


def main() -> None:
    setup_plot()
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    EVAL_DIR.mkdir(parents=True, exist_ok=True)

    csv_paths = sorted(DATA_ROOT.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name))
    global_rows = 0
    global_duration = 0.0
    activity_rows = {label: 0 for label in ACTIVITY_LABELS.values()}
    activity_seconds = {label: 0.0 for label in ACTIVITY_LABELS.values()}
    participant_agg: dict[int, dict] = {}
    per_file_rows: list[dict] = []
    dt_all_median: list[float] = []
    dt_min_all = np.inf
    dt_max_all = -np.inf
    dt_bad_fraction_sum = 0.0
    missing_cells = 0
    duplicate_timestamp_rows = 0
    duplicate_full_rows = 0
    saturation_accel = 0
    saturation_gyro = 0
    max_abs_accel = 0.0
    max_abs_gyro = 0.0
    quantiles_accel = {0: [], 1: []}
    quantiles_gyro = {0: [], 1: []}
    walk_stand_stats = {0: {"n": 0, "sum": {}, "sumsq": {}, "min": {}, "max": {}}, 1: {"n": 0, "sum": {}, "sumsq": {}, "min": {}, "max": {}}}
    signal_keys = ["acc_l", "acc_r", "gyro_l", "gyro_r"]

    for pid_idx, participant in enumerate(sorted(DATA_ROOT.iterdir(), key=lambda p: int(p.name))):
        if not participant.is_dir():
            continue
        pid = int(participant.name)
        participant_agg[pid] = {
            "participant_id": pid,
            "files": 0,
            "rows": 0,
            "duration_s": 0.0,
            "activity_rows": {label: 0 for label in ACTIVITY_LABELS.values()},
            "activity_minutes": {label: 0.0 for label in ACTIVITY_LABELS.values()},
            "walk_stand": {0: {"n": 0, "sum": {}, "sumsq": {}}, 1: {"n": 0, "sum": {}, "sumsq": {}}},
        }
        for csv_path in sorted(participant.glob("*.csv")):
            df = load_recording(csv_path)
            rows = len(df)
            if rows == 0:
                continue
            ts = df["Timestamp"].to_numpy(dtype=float)
            act = df["Activity"].to_numpy(dtype=int)
            dt = np.diff(ts)
            pos_dt = dt[dt > 0]
            dt_med = float(np.median(pos_dt)) if len(pos_dt) else 0.0
            dt_min = float(np.min(pos_dt)) if len(pos_dt) else 0.0
            dt_max = float(np.max(pos_dt)) if len(pos_dt) else 0.0
            bad_dt_frac = float(np.mean(np.abs(dt - 0.0125) > 0.002)) if len(dt) else 0.0
            file_duration = float(ts[-1] - ts[0]) if rows > 1 else 0.0
            file_nan = int(df.isna().sum().sum())
            file_dup_ts = int(np.sum(dt == 0))
            file_dup_full = int(df.duplicated().sum())
            acc_l = mag(df, ["AccelX_1", "AccelY_1", "AccelZ_1"])
            acc_r = mag(df, ["AccelX_2", "AccelY_2", "AccelZ_2"])
            gyro_l = mag(df, ["GyroX_1", "GyroY_1", "GyroZ_1"])
            gyro_r = mag(df, ["GyroX_2", "GyroY_2", "GyroZ_2"])
            arrays = {"acc_l": acc_l, "acc_r": acc_r, "gyro_l": gyro_l, "gyro_r": gyro_r}
            accel_abs = np.abs(df[["AccelX_1", "AccelY_1", "AccelZ_1", "AccelX_2", "AccelY_2", "AccelZ_2"]].to_numpy(dtype=float))
            gyro_abs = np.abs(df[["GyroX_1", "GyroY_1", "GyroZ_1", "GyroX_2", "GyroY_2", "GyroZ_2"]].to_numpy(dtype=float))
            file_sat_accel = int(np.sum(accel_abs >= XSENS_ACCEL_FULL_SCALE * 0.999))
            file_sat_gyro = int(np.sum(gyro_abs >= XSENS_GYRO_FULL_SCALE * 0.999))
            file_max_accel = float(accel_abs.max())
            file_max_gyro = float(gyro_abs.max())
            max_abs_accel = max(max_abs_accel, file_max_accel)
            max_abs_gyro = max(max_abs_gyro, file_max_gyro)
            saturation_accel += file_sat_accel
            saturation_gyro += file_sat_gyro
            missing_cells += file_nan
            duplicate_timestamp_rows += file_dup_ts
            duplicate_full_rows += file_dup_full
            global_rows += rows
            global_duration += file_duration
            dt_all_median.append(dt_med)
            dt_min_all = min(dt_min_all, dt_min)
            dt_max_all = max(dt_max_all, dt_max)
            dt_bad_fraction_sum += bad_dt_frac
            participant_agg[pid]["files"] += 1
            participant_agg[pid]["rows"] += rows
            participant_agg[pid]["duration_s"] += file_duration
            file_activity_seconds: dict[int, float] = {}
            for label_code, label_name in ACTIVITY_LABELS.items():
                mask = act == label_code
                count = int(mask.sum())
                seconds = count / 80.0
                activity_rows[label_name] += count
                activity_seconds[label_name] += seconds
                participant_agg[pid]["activity_rows"][label_name] += count
                participant_agg[pid]["activity_minutes"][label_name] += seconds / 60.0
                file_activity_seconds[label_code] = seconds
            for code in (0, 1):
                mask = act == code
                n = int(mask.sum())
                if n == 0:
                    continue
                walk_stand_stats[code]["n"] += n
                participant_agg[pid]["walk_stand"][code]["n"] += n
                for key in signal_keys:
                    x = arrays[key][mask]
                    total = float(x.sum())
                    total_sq = float(np.square(x).sum())
                    walk_stand_stats[code]["sum"][key] = walk_stand_stats[code]["sum"].get(key, 0.0) + total
                    walk_stand_stats[code]["sumsq"][key] = walk_stand_stats[code]["sumsq"].get(key, 0.0) + total_sq
                    walk_stand_stats[code]["min"][key] = min(walk_stand_stats[code]["min"].get(key, np.inf), float(x.min()))
                    walk_stand_stats[code]["max"][key] = max(walk_stand_stats[code]["max"].get(key, -np.inf), float(x.max()))
                    pg = participant_agg[pid]["walk_stand"][code]
                    pg["sum"][key] = pg["sum"].get(key, 0.0) + total
                    pg["sumsq"][key] = pg["sumsq"].get(key, 0.0) + total_sq
                step = max(1, n // 3000)
                quantiles_accel[code].append((acc_l[mask][::step].astype(np.float32), acc_r[mask][::step].astype(np.float32)))
                quantiles_gyro[code].append((gyro_l[mask][::step].astype(np.float32), gyro_r[mask][::step].astype(np.float32)))
            per_file_rows.append(
                {
                    "participant_id": pid,
                    "file": csv_path.name,
                    "rows": rows,
                    "duration_s": round(file_duration, 2),
                    "dt_median_s": round(dt_med, 6),
                    "dt_min_s": round(dt_min, 6),
                    "dt_max_s": round(dt_max, 6),
                    "dt_irregular_fraction": round(bad_dt_frac, 6),
                    "missing_cells": file_nan,
                    "duplicate_timestamps": file_dup_ts,
                    "duplicate_rows": file_dup_full,
                    "max_abs_accel": round(file_max_accel, 3),
                    "max_abs_gyro_rad_s": round(file_max_gyro, 3),
                    "accel_saturation_count": file_sat_accel,
                    "gyro_saturation_count": file_sat_gyro,
                }
            )

    activity_minutes = {k: v / 60.0 for k, v in activity_seconds.items()}
    plot_activity_distribution(activity_minutes)
    participant_rows = []
    for pid in sorted(participant_agg):
        item = dict(participant_agg[pid])
        for code in (0, 1):
            stats = item["walk_stand"][code]
            n = stats["n"]
            means = {key: (stats["sum"].get(key, 0.0) / n if n else None) for key in signal_keys}
            stds = {}
            for key in signal_keys:
                total = stats["sum"].get(key, 0.0)
                total_sq = stats["sumsq"].get(key, 0.0)
                stds[key] = float(np.sqrt(max(0.0, total_sq / n - (total / n) ** 2))) if n else None
            item[f"activity_{code}_mean"] = means
            item[f"activity_{code}_std"] = stds
        participant_rows.append(item)
    plot_participant_distribution(participant_rows)

    plots_dir = sorted(DATA_ROOT.glob("0/*.csv"))
    if plots_dir:
        plot_walking_vs_standing(plots_dir[0])

    def combined_quantiles(buckets: list[tuple[np.ndarray, np.ndarray]], key: int) -> dict[str, float]:
        if not buckets:
            return {}
        arr = np.concatenate([b[key] for b in buckets])
        return {str(q): float(np.quantile(arr, q)) for q in (0.5, 0.9, 0.95, 0.99, 1.0)}

    walk_stand_summary = {}
    for code in (0, 1):
        stats = walk_stand_stats[code]
        n = stats["n"]
        summary = {"rows": n, "seconds": n / 80.0, "minutes": n / 4800.0}
        for key in signal_keys:
            mean = stats["sum"].get(key, 0.0) / n if n else None
            var = max(0.0, stats["sumsq"].get(key, 0.0) / n - mean * mean) if n else 0.0
            summary[key] = {
                "mean": mean,
                "std": float(np.sqrt(var)),
                "min": stats["min"].get(key),
                "max": stats["max"].get(key),
                "p50": None,
                "p90": None,
                "p95": None,
                "p99": None,
                "max_observed": None,
            }
        for key, qkey in (("acc_l", "accel_left"), ("acc_r", "accel_right")):
            summary[key].update({"p50": None, "p90": None, "p95": None, "p99": None})
        summary["accel_mag_quantiles_left"] = combined_quantiles(quantiles_accel[code], 0)
        summary["accel_mag_quantiles_right"] = combined_quantiles(quantiles_accel[code], 1)
        summary["gyro_mag_quantiles_left"] = combined_quantiles(quantiles_gyro[code], 0)
        summary["gyro_mag_quantiles_right"] = combined_quantiles(quantiles_gyro[code], 1)
        walk_stand_summary[ACTIVITY_LABELS[code]] = summary

    participant_walk_gyro_std = [p["activity_1_std"].get("gyro_l") for p in participant_rows if p["activity_1_std"].get("gyro_l") is not None]
    participant_walk_accel_std = [p["activity_1_std"].get("acc_l") for p in participant_rows if p["activity_1_std"].get("acc_l") is not None]
    summary = {
        "dataset": {
            "name": "SIMUL: Synchronized IMU Dataset of Walking People at Six Body Locations",
            "repository": "https://github.com/simpleLoc/SIMUL-dataset",
            "homepage": "https://simpleloc.github.io/SIMUL-dataset/",
            "paper_doi": "10.1109/IPIN57070.2023.10332491",
            "license": "CC-BY-SA-4.0",
            "commit": "ee7eb4e89bf33a17cafb4268207b802773427493",
            "raw_root": str(RAW_ROOT.relative_to(ROOT)),
            "raw_size_bytes": int(sum(p.stat().st_size for p in RAW_ROOT.rglob("*") if p.is_file())),
            "csv_size_bytes": int(sum(p.stat().st_size for p in DATA_ROOT.glob("*/*.csv"))),
            "csv_files": len(csv_paths),
            "participants": len(participant_rows),
            "rows": global_rows,
            "duration_hours": global_duration / 3600.0,
            "activity_rows": activity_rows,
            "activity_minutes": activity_minutes,
            "binary_rows": activity_rows["서 있기"] + activity_rows["걷기"],
            "binary_ratio_walking": activity_rows["걷기"] / max(1, activity_rows["서 있기"] + activity_rows["걷기"]),
        },
        "quality": {
            "missing_cells_used_columns": missing_cells,
            "duplicate_timestamp_rows": duplicate_timestamp_rows,
            "duplicate_full_rows_used_columns": duplicate_full_rows,
            "dt_median_s_across_files": float(np.median(dt_all_median)),
            "dt_min_s": float(dt_min_all),
            "dt_max_s": float(dt_max_all),
            "dt_irregular_fraction_mean": float(dt_bad_fraction_sum / max(1, len(csv_paths))),
            "max_abs_accel_m_s2": max_abs_accel,
            "max_abs_gyro_rad_s": max_abs_gyro,
            "xsens_accel_full_scale_m_s2": XSENS_ACCEL_FULL_SCALE,
            "xsens_gyro_full_scale_rad_s": XSENS_GYRO_FULL_SCALE,
            "accel_saturation_count": saturation_accel,
            "gyro_saturation_count": saturation_gyro,
        },
        "units": {
            "accel": "m/s² (중력 포함; Accel 열. FreeAccel 열은 중력 제거)",
            "gyro": "rad/s (SIMUL src/KameHeuristics.m의 [rad/s] 주석과 보행 시 각속도 크기 분포로 확인)",
            "readme_explicit_units": False,
            "evidence": "README에는 단위가 명시되지 않았으나, 서 있기 AccelZ ~9.8 m/s², FreeAccelZ ~0, 보행 Gyro 최대 ~11.2 rad/s, SIMUL KameHeuristics.m의 THRESHOLD_GYRO [rad/s] 주석으로 확인",
            "sensor": "Xsens MTw Awinda",
            "sampling_hz_measured": 1.0 / float(np.median(dt_all_median)) if dt_all_median else None,
            "official_sampling_hz": 80,
        },
        "walking_vs_standing": walk_stand_summary,
        "participant_variation": {
            "walking_left_gyro_std_mean": float(np.mean(participant_walk_gyro_std)),
            "walking_left_gyro_std_min": float(np.min(participant_walk_gyro_std)),
            "walking_left_gyro_std_max": float(np.max(participant_walk_gyro_std)),
            "walking_left_accel_std_mean": float(np.mean(participant_walk_accel_std)),
            "walking_left_accel_std_min": float(np.min(participant_walk_accel_std)),
            "walking_left_accel_std_max": float(np.max(participant_walk_accel_std)),
        },
        "participants": participant_rows,
    }
    (EVAL_DIR / "eda_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (EVAL_DIR / "per_file_summary.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(per_file_rows[0].keys()))
        writer.writeheader()
        writer.writerows(per_file_rows)
    print(json.dumps({"files": len(csv_paths), "participants": len(participant_rows), "rows": global_rows, "duration_hours": global_duration / 3600.0, "activity_minutes": activity_minutes}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

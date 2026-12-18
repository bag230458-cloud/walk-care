"""SIMUL 오른발 학습 분포 vs 실제 오른발 CSV 분포·방향/중력/자이로 편향 비교."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXP = ROOT / "ml" / "experiments" / "right_foot"
OUT = EXP / "analysis" / "outputs"
OUT.mkdir(parents=True, exist_ok=True)


def angle_deg(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return float("nan")
    cos = max(-1.0, min(1.0, float(np.dot(a, b) / denom)))
    return math.degrees(math.acos(cos))


def dist(values: np.ndarray) -> dict:
    v = np.asarray(values, dtype=np.float64)
    return {
        "n": int(len(v)),
        "mean": float(np.mean(v)) if len(v) else None,
        "std": float(np.std(v)) if len(v) else None,
        "min": float(np.min(v)) if len(v) else None,
        "p05": float(np.quantile(v, 0.05)) if len(v) else None,
        "p25": float(np.quantile(v, 0.25)) if len(v) else None,
        "median": float(np.median(v)) if len(v) else None,
        "p75": float(np.quantile(v, 0.75)) if len(v) else None,
        "p95": float(np.quantile(v, 0.95)) if len(v) else None,
        "max": float(np.max(v)) if len(v) else None,
    }


def window_magnitudes(windows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    acc = windows[:, 0:3, :]
    gyro = windows[:, 3:6, :]
    acc_mag_mean = np.linalg.norm(acc, axis=1).mean(axis=1)
    gyro_mag_mean = np.linalg.norm(gyro, axis=1).mean(axis=1)
    return acc_mag_mean, gyro_mag_mean


def main() -> int:
    ds = json.loads((EXP / "data" / "right_dataset_metadata.json").read_text(encoding="utf-8"))
    train_x = np.load(EXP / "data" / "right_train_windows.npy")
    train_y = np.load(EXP / "data" / "right_train_labels.npy")
    train_meta = pd.read_csv(ROOT / "ml" / "data" / "processed" / "dl" / "train_meta.csv")
    if len(train_meta) != len(train_x):
        raise RuntimeError("train_meta and train windows length mismatch")
    actual = np.load(EXP / "outputs" / "actual_processed.npz")
    actual_windows = actual["windows_raw"]
    actual_acc = actual["accel_m_s2"]
    actual_times = actual["t_ms"]
    actual_gyro = actual["gyro_rad_s"]
    actual_bias = np.load(EXP / "analysis" / "outputs" / "unit_channel_audit.json", allow_pickle=False) if False else None
    summary_actual = json.loads((EXP / "outputs" / "actual_inference_summary.json").read_text(encoding="utf-8"))
    actual_bias_vec = np.asarray(summary_actual["initial_rest_and_orientation"]["gyro_bias_rad_s"], dtype=np.float64)

    # 1) SIMUL 오른발 train 서기 창들의 per-window mean accel vector
    standing = train_x[train_y == 0]
    walking = train_x[train_y == 1]
    standing_vecs = standing[:, 0:3, :].mean(axis=2)  # (N,3) m/s^2
    standing_axis_median = np.median(standing_vecs, axis=0)
    standing_axis_mean = np.mean(standing_vecs, axis=0)
    standing_axis_q25 = np.quantile(standing_vecs, 0.25, axis=0)
    standing_axis_q75 = np.quantile(standing_vecs, 0.75, axis=0)
    # 참여자별 서기 벡터 중앙값
    meta_standing = train_meta.loc[train_y == 0].reset_index(drop=True)
    per_participant_vectors = {}
    for pid, group in meta_standing.groupby("participant_id"):
        idx = group.index.to_numpy()
        vec = np.median(standing_vecs[idx], axis=0)
        per_participant_vectors[str(int(pid))] = {
            "n_windows": int(len(idx)),
            "median_accel_vector_m_s2": [float(v) for v in vec],
            "norm_m_s2": float(np.linalg.norm(vec)),
            "angle_to_overall_deg": angle_deg(vec, standing_axis_median),
        }
    # 실제 첫 10초 평균 (t_ms 기준)
    t0 = float(actual_times[0])
    rest_mask = (actual_times >= t0) & (actual_times < t0 + 10000.0)
    actual_rest_acc_mean = actual_acc[rest_mask].mean(axis=0)
    actual_rest_acc_g = actual_rest_acc_mean / 9.80665
    actual_rest_gyro_mean = actual_gyro[rest_mask].mean(axis=0)
    angle_actual_simul = angle_deg(actual_rest_acc_mean, standing_axis_median)
    # SIMUL standing per-window gyro mean vector median (참고용)
    simul_stand_gyro_vecs = standing[:, 3:6, :].mean(axis=2)
    simul_stand_gyro_median = np.median(simul_stand_gyro_vecs, axis=0)
    comparison = {
        "simul_right_standing_train_windows": {
            "n": int(len(standing)),
            "axis_order": ["ax", "ay", "az"],
            "per_window_mean_accel_vector_axis_median_m_s2": [float(v) for v in standing_axis_median],
            "per_window_mean_accel_vector_axis_mean_m_s2": [float(v) for v in standing_axis_mean],
            "per_window_mean_accel_vector_axis_q25_m_s2": [float(v) for v in standing_axis_q25],
            "per_window_mean_accel_vector_axis_q75_m_s2": [float(v) for v in standing_axis_q75],
            "median_vector_norm_m_s2": float(np.linalg.norm(standing_axis_median)),
            "median_vector_norm_g": float(np.linalg.norm(standing_axis_median) / 9.80665),
            "per_participant_median_vector_norm_m_s2": dist(np.asarray([np.linalg.norm(v["median_accel_vector_m_s2"]) for v in per_participant_vectors.values()])),
            "per_participant_angle_to_overall_median_deg": dist(np.asarray([v["angle_to_overall_deg"] for v in per_participant_vectors.values()])),
            "per_participant": per_participant_vectors,
        },
        "actual_first_10s_rest_estimate": {
            "rows": int(rest_mask.sum()),
            "time_range_ms": [t0, t0 + 10000.0],
            "mean_accel_vector_m_s2": [float(v) for v in actual_rest_acc_mean],
            "mean_accel_vector_g": [float(v) for v in actual_rest_acc_g],
            "mean_accel_vector_norm_m_s2": float(np.linalg.norm(actual_rest_acc_mean)),
            "mean_accel_vector_norm_g": float(np.linalg.norm(actual_rest_acc_mean) / 9.80665),
            "mean_gyro_vector_rad_s": [float(v) for v in actual_rest_gyro_mean],
            "mean_gyro_vector_dps": [float(v * 180 / math.pi) for v in actual_rest_gyro_mean],
            "gyro_bias_rad_s": [float(v) for v in actual_bias_vec],
            "posture_note": "초기 10초는 저운동 정지 추정 구간이며 실제 자세(서기·앉기·기대기 등)는 확정하지 않는다.",
        },
        "angle_between_actual_first10s_and_simul_standing_median_accel_deg": angle_actual_simul,
        "gravity_norm_ratio_actual_over_simul": float(np.linalg.norm(actual_rest_acc_mean) / np.linalg.norm(standing_axis_median)),
        "simul_standing_median_gyro_vector_rad_s": [float(v) for v in simul_stand_gyro_median],
        "simul_standing_median_gyro_magnitude_rad_s": float(np.linalg.norm(simul_stand_gyro_median)),
        "actual_gyro_bias_magnitude_rad_s": float(np.linalg.norm(actual_bias_vec)),
        "note": "벡터 방향 비교는 좌표축·장착 방향이 같은지 확인되지 않은 상태의 기술 통계다. 각도·중력 크기 차이는 장착 방향/스케일/센서 차이를 포함하며 어느 하나로 확정할 수 없다.",
    }

    # 2) 2초 창별 magnitude 통계
    simul_stand_acc, simul_stand_gyro = window_magnitudes(standing)
    simul_walk_acc, simul_walk_gyro = window_magnitudes(walking)
    actual_acc_m, actual_gyro_m = window_magnitudes(actual_windows)
    actual_start_sec = np.array([float(x) for x in actual["window_start_sec"]]) if "window_start_sec" in actual.files else np.arange(len(actual_windows))
    actual_rest_window_mask = actual_start_sec < 10.0

    def per_participant_var(meta_subset, values):
        out = {}
        for pid, group in meta_subset.groupby("participant_id"):
            vals = values[group.index.to_numpy()]
            out[str(int(pid))] = {"n": int(len(vals)), "median": float(np.median(vals)), "mean": float(np.mean(vals))}
        vals = np.asarray([v["median"] for v in out.values()])
        return out, dist(vals)

    meta_walk = train_meta.loc[train_y == 1].reset_index(drop=True)
    stand_acc_pp, stand_acc_pp_dist = per_participant_var(meta_standing, simul_stand_acc)
    walk_acc_pp, walk_acc_pp_dist = per_participant_var(meta_walk, simul_walk_acc)
    stand_gyro_pp, stand_gyro_pp_dist = per_participant_var(meta_standing, simul_stand_gyro)
    walk_gyro_pp, walk_gyro_pp_dist = per_participant_var(meta_walk, simul_walk_gyro)
    magnitude_distribution = {
        "definitions": {
            "accel_magnitude_mean_2s": "2초 100샘플 각 시점 ||(ax,ay,az)||의 평균 (m/s²)",
            "gyro_magnitude_mean_2s": "2초 100샘플 각 시점 ||(gx,gy,gz)||의 평균 (rad/s)",
            "simul_preprocessing": "SIMUL 80Hz lowpass+resample 50Hz windows",
            "actual_preprocessing": "실제 50Hz 파일 값, 추가 필터 없음; ±8ms grid window 68개",
            "actual_labels": "없음(임의 정답 부여하지 않음)",
        },
        "simul_train_standing": {
            "n_windows": int(len(simul_stand_acc)),
            "accel_magnitude_mean_2s": dist(simul_stand_acc),
            "gyro_magnitude_mean_2s": dist(simul_stand_gyro),
            "per_participant_accel_median_distribution": stand_acc_pp_dist,
            "per_participant_gyro_median_distribution": stand_gyro_pp_dist,
            "per_participant_accel": stand_acc_pp,
            "per_participant_gyro": stand_gyro_pp,
        },
        "simul_train_walking": {
            "n_windows": int(len(simul_walk_acc)),
            "accel_magnitude_mean_2s": dist(simul_walk_acc),
            "gyro_magnitude_mean_2s": dist(simul_walk_gyro),
            "per_participant_accel_median_distribution": walk_acc_pp_dist,
            "per_participant_gyro_median_distribution": walk_gyro_pp_dist,
            "per_participant_accel": walk_acc_pp,
            "per_participant_gyro": walk_gyro_pp,
        },
        "actual_all_68_windows": {
            "n_windows": int(len(actual_acc_m)),
            "accel_magnitude_mean_2s": dist(actual_acc_m),
            "gyro_magnitude_mean_2s": dist(actual_gyro_m),
            "disclaimer": "실제 창에는 정답 라벨이 없으므로 SIMUL 클래스와 직접 대응시키지 않는다.",
        },
        "actual_first_10s_rest_estimate_windows": {
            "n_windows": int(actual_rest_window_mask.sum()),
            "window_indices": [int(i) for i in np.where(actual_rest_window_mask)[0]],
            "accel_magnitude_mean_2s": dist(actual_acc_m[actual_rest_window_mask]),
            "gyro_magnitude_mean_2s": dist(actual_gyro_m[actual_rest_window_mask]),
            "note": "초기 10초 정지 추정 구간의 창 단위 descriptive 통계이며 자세 확정 아님",
        },
    }
    result = {"comparison": comparison, "magnitude_distribution": magnitude_distribution}
    (OUT / "simul_vs_actual_distribution.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    # CSV 요약
    rows = []
    for name, d in (("simul_standing", magnitude_distribution["simul_train_standing"]), ("simul_walking", magnitude_distribution["simul_train_walking"]), ("actual_all_68", magnitude_distribution["actual_all_68_windows"]), ("actual_first10s_est", magnitude_distribution["actual_first_10s_rest_estimate_windows"])):
        rows.append({"group": name, "metric": "accel_mag_mean_2s", **d["accel_magnitude_mean_2s"]})
        rows.append({"group": name, "metric": "gyro_mag_mean_2s", **d["gyro_magnitude_mean_2s"]})
    pd.DataFrame(rows).to_csv(OUT / "simul_vs_actual_distribution.csv", index=False)
    pd.DataFrame([{"participant_id": pid, "class": "standing", "n_windows": v["n"], "median_accel_mag_mean_2s": v["median"], "mean_accel_mag_mean_2s": v["mean"], "median_gyro_mag_mean_2s": stand_gyro_pp[pid]["median"]} for pid, v in stand_acc_pp.items()] + [{"participant_id": pid, "class": "walking", "n_windows": v["n"], "median_accel_mag_mean_2s": v["median"], "mean_accel_mag_mean_2s": v["mean"], "median_gyro_mag_mean_2s": walk_gyro_pp[pid]["median"]} for pid, v in walk_acc_pp.items()]).to_csv(OUT / "simul_per_participant_magnitude_stats.csv", index=False)
    print(json.dumps({"angle_deg": angle_actual_simul, "actual_rest_norm_g": comparison["actual_first_10s_rest_estimate"]["mean_accel_vector_norm_g"], "simul_stand_median_vec": comparison["simul_right_standing_train_windows"]["per_window_mean_accel_vector_axis_median_m_s2"], "actual_rest_vec": comparison["actual_first_10s_rest_estimate"]["mean_accel_vector_m_s2"], "actual_acc_mag": magnitude_distribution["actual_all_68_windows"]["accel_magnitude_mean_2s"], "actual_gyro_mag": magnitude_distribution["actual_all_68_windows"]["gyro_magnitude_mean_2s"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

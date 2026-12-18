"""검증되지 않은 방향 후보별 민감도 실험(후보 결과 전체 기록, 어떤 회전도 최종 채택하지 않음)."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.experiments.right_foot.right_models import build_right_model
from ml.experiments.right_foot.run_actual_inference import predict_dl, predict_right_lr, predictions_to_records
from ml.experiments.right_foot.right_models import INPUT_CHANNELS, RIGHT_CHANNELS

EXP = ROOT / "ml" / "experiments" / "right_foot"
OUT = EXP / "analysis" / "outputs"
OUT.mkdir(parents=True, exist_ok=True)
THRESHOLD = 0.70


def rotation_align(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    s = float(np.linalg.norm(v))
    if s < 1e-12:
        return np.eye(3) if c > 0 else -np.eye(3)
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]], dtype=np.float64)
    return np.eye(3) + k + k @ k * ((1 - c) / (s * s))


def rotation_axis(axis: np.ndarray, angle_deg: float) -> np.ndarray:
    axis = axis / np.linalg.norm(axis)
    theta = math.radians(angle_deg)
    c, s = math.cos(theta), math.sin(theta)
    x, y, z = axis
    return np.array(
        [
            [c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
            [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
            [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)],
        ],
        dtype=np.float64,
    )


def rotate_windows(windows: np.ndarray, R: np.ndarray) -> np.ndarray:
    out = windows.copy()
    # windows (N,6,100): [acc_x,acc_y,acc_z,gyro_x,gyro_y,gyro_z]
    out[:, 0:3, :] = np.einsum("ij,njt->nit", R, windows[:, 0:3, :])
    out[:, 3:6, :] = np.einsum("ij,njt->nit", R, windows[:, 3:6, :])
    return out


def main() -> int:
    dist = json.loads((OUT / "simul_vs_actual_distribution.json").read_text(encoding="utf-8"))
    actual = np.load(EXP / "outputs" / "actual_processed.npz")
    windows_raw = actual["windows_raw"]
    metas_src = json.loads((EXP / "outputs" / "actual_inference_summary.json").read_text(encoding="utf-8"))
    # rebuild metas from predictions CSV unique windows
    pred_orig = pd.read_csv(EXP / "outputs" / "actual_predictions_right_models.csv")
    metas = []
    for _, r in pred_orig[(pred_orig.model_name == "right_cnn_lstm") & (pred_orig.input_variant == "raw")].sort_values("window_index").iterrows():
        metas.append(
            {
                "window_index": int(r["window_index"]),
                "start_sec": float(r["start_sec"]),
                "end_sec": float(r["end_sec"]),
                "grid_start_ms": float(r["grid_start_ms"]),
                "grid_end_ms": float(r["grid_end_ms"]),
                "actual_first_ms": float(r["actual_first_ms"]),
                "actual_last_ms": float(r["actual_last_ms"]),
                "max_abs_jitter_ms": float(r["max_abs_jitter_ms"]),
            }
        )
    sim_vec = np.asarray(dist["comparison"]["simul_right_standing_train_windows"]["per_window_mean_accel_vector_axis_median_m_s2"], dtype=np.float64)
    actual_vec = np.asarray(dist["comparison"]["actual_first_10s_rest_estimate"]["mean_accel_vector_m_s2"], dtype=np.float64)
    R_align = rotation_align(actual_vec, sim_vec)
    candidates = {
        "none": {"rotation": np.eye(3), "description": "원본 좌표(기준)"},
        "align_rest_gravity_shortest": {"rotation": R_align, "description": "초기 정지 평균 중력 벡터를 SIMUL 서기 중력 벡터 방향으로 최단 회전(수평 yaw 미결정)"},
        "align_gravity_yaw_90": {"rotation": rotation_axis(sim_vec, 90) @ R_align, "description": "중력 정렬 후 SIMUL 중력축 주위 +90° yaw(미검증 후보)"},
        "align_gravity_yaw_180": {"rotation": rotation_axis(sim_vec, 180) @ R_align, "description": "중력 정렬 후 SIMUL 중력축 주위 +180° yaw(미검증 후보)"},
        "align_gravity_yaw_270": {"rotation": rotation_axis(sim_vec, 270) @ R_align, "description": "중력 정렬 후 SIMUL 중력축 주위 +270° yaw(미검증 후보)"},
    }
    # load models
    models = {}
    for key in ("cnn_lstm", "cnn1d"):
        ck = torch.load(EXP / "models" / f"right_{key}_best.pt", map_location="cpu", weights_only=False)
        m = build_right_model(key, ck["normalization"], dropout=ck["model_config"].get("dropout", 0.2))
        m.load_state_dict(ck["state_dict"]); m.eval()
        models[f"right_{key}"] = m
    lr_payload = json.loads((EXP / "models" / "right_lr.json").read_text(encoding="utf-8"))
    rows = []
    summary = {
        "applied_to_main_results": False,
        "firmware_or_mount_orientation_confirmed": False,
        "reference_simul_standing_accel_vector_m_s2": [float(v) for v in sim_vec],
        "actual_initial_rest_accel_vector_m_s2": [float(v) for v in actual_vec],
        "note": "초기 중력 방향 정렬만으로는 수평(yaw) 방향이 결정되지 않는다. 아래 후보들은 민감도 실험용이며 어떤 회전도 최종 모델 입력/서비스/저장 결과에 적용하지 않았다. 실측 라벨이 없으므로 후보 중 정답을 고를 수 없다.",
        "candidates": {},
        "all_candidate_predictions_csv": str((OUT / "rotation_sensitivity_predictions.csv").name),
    }
    base_probs = {}
    for cname, c in candidates.items():
        R = c["rotation"]
        rotated = rotate_windows(windows_raw, R)
        summary["candidates"][cname] = {"description": c["description"], "rotation_matrix": [[float(x) for x in row] for row in R], "models": {}}
        for mname, m in models.items():
            probs = predict_dl(m, rotated)
            recs = predictions_to_records(metas, mname, cname, probs)
            rows.extend(recs)
            p = probs[:, 1]
            labels = [r["label"] for r in recs]
            summary["candidates"][cname]["models"][mname] = {
                "predicted_windows": sum(1 for x in labels if x is not None),
                "hold_windows": sum(1 for x in labels if x is None),
                "hold_rate": sum(1 for x in labels if x is None) / len(labels),
                "label_counts": {k: sum(1 for x in labels if x == k) for k in ("walking", "standing", None)},
                "prob_walking_min": float(p.min()), "prob_walking_median": float(np.median(p)), "prob_walking_max": float(p.max()),
                "argmax_counts_before_threshold": {"walking": int((p >= 0.5).sum()), "standing": int((p < 0.5).sum())},
                "mean_abs_prob_diff_vs_none": float(np.mean(np.abs(p - base_probs.get(mname, p)))) if mname in base_probs else 0.0,
            }
            if cname == "none":
                base_probs[mname] = p
        probs_lr = predict_right_lr(rotated, lr_payload)
        recs = predictions_to_records(metas, "right_lr", cname, probs_lr)
        rows.extend(recs)
        p = probs_lr[:, 1]; labels = [r["label"] for r in recs]
        summary["candidates"][cname]["models"]["right_lr"] = {
            "predicted_windows": sum(1 for x in labels if x is not None),
            "hold_windows": sum(1 for x in labels if x is None),
            "hold_rate": sum(1 for x in labels if x is None) / len(labels),
            "label_counts": {k: sum(1 for x in labels if x == k) for k in ("walking", "standing", None)},
            "prob_walking_min": float(p.min()), "prob_walking_median": float(np.median(p)), "prob_walking_max": float(p.max()),
            "argmax_counts_before_threshold": {"walking": int((p >= 0.5).sum()), "standing": int((p < 0.5).sum())},
            "mean_abs_prob_diff_vs_none": float(np.mean(np.abs(p - base_probs.get("right_lr", p)))) if "right_lr" in base_probs else 0.0,
        }
        if cname == "none":
            base_probs["right_lr"] = p
        print(cname, "done", flush=True)
    pd.DataFrame(rows).to_csv(OUT / "rotation_sensitivity_predictions.csv", index=False)
    (OUT / "rotation_sensitivity.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: {m: v["label_counts"] for m, v in d["models"].items()} for k, d in summary["candidates"].items()}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

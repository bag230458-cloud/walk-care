"""실측 오른발 CSV 전처리·오른발 전용 모델 추론·압력 비교(실측은 학습/선정에 미사용)."""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_features import extract_imu_features
from app.sensor_csv import SAMPLE9_COLUMNS, SAMPLE_INTERVAL_MS
from ml.experiments.right_foot.right_models import RIGHT_CHANNELS, build_right_model
from ml.training.metrics_utils import INT_TO_LABEL, LABELS

EXP = ROOT / "ml" / "experiments" / "right_foot"
OUT = EXP / "outputs"
MODELS = EXP / "models"
DATA = EXP / "data"
ACTUAL_DEFAULT = "/Users/<user>/Documents/Codex/2026-12-19/base-<user>-10-farming-ipconfig/outputs/R_시나리오1_20261219_015746.csv"
THRESHOLD = 0.70
GRID_TOL_MS = 8.0
ACCEL_LSB_PER_G = 4096.0
GYRO_LSB_PER_DPS = 65.5
GRAVITY = 9.80665


def load_actual(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path, comment="#")
    expected = ["t_ms", "ax", "ay", "az", "gx", "gy", "gz", "fsr_heel", "fsr_ball"]
    if list(df.columns)[:9] != expected:
        # 앞에 다른 열이 없는지 확인(첫 열 t_ms)
        if list(df.columns) != expected:
            raise ValueError(f"예상 컬럼과 다름: {list(df.columns)}")
    return df


def convert_units(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    t_ms = df["t_ms"].to_numpy(dtype=np.float64)
    accel = df[["ax", "ay", "az"]].to_numpy(dtype=np.float64) / ACCEL_LSB_PER_G * GRAVITY  # m/s^2, gravity included
    gyro = df[["gx", "gy", "gz"]].to_numpy(dtype=np.float64) / GYRO_LSB_PER_DPS * math.pi / 180.0  # rad/s
    fsr = df[["fsr_heel", "fsr_ball"]].to_numpy(dtype=np.float64)
    return t_ms, accel, gyro, fsr


def detect_initial_rest(t_ms: np.ndarray, accel: np.ndarray, gyro: np.ndarray) -> dict:
    t0 = float(t_ms[0])
    gm = np.linalg.norm(gyro, axis=1)
    # 초기 10초를 우선 정지 후보로 검증하고, 실제 움직임 시작 시점도 별도 추정
    initial_mask = (t_ms >= t0) & (t_ms < t0 + 10000.0)
    initial_gm = gm[initial_mask]
    initial_acc = accel[initial_mask]
    initial_ok = bool(len(initial_gm) > 0 and initial_gm.max() < 0.2 and initial_acc.std(axis=0).max() < 0.2)
    # rolling 1s low motion start detection
    motion_start_ms = None
    for s in range(0, 69):
        m = (t_ms >= t0 + s * 1000.0) & (t_ms < t0 + (s + 1) * 1000.0)
        if not m.any():
            continue
        if gm[m].max() > 0.5 or accel[m].std(axis=0).max() > 0.5:
            motion_start_ms = t_ms[m][0]
            break
    bias = gyro[initial_mask].mean(axis=0) if len(initial_gm) else np.zeros(3)
    accel_mean = accel[initial_mask].mean(axis=0) if len(initial_gm) else np.zeros(3)
    accel_mean_g = accel_mean / GRAVITY
    accel_norm = float(np.linalg.norm(accel_mean))
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, float(accel_mean[2] / accel_norm))))) if accel_norm > 0 else None
    return {
        "initial_rest_window": {"start_ms": t0, "end_ms": t0 + 10000.0, "sample_count": int(initial_mask.sum()), "valid_low_motion": initial_ok, "criteria": "gyro magnitude max <0.2 rad/s and per-axis accel std <0.2 m/s² during first 10s"},
        "initial_gyro_magnitude_mean_rad_s": float(initial_gm.mean()),
        "initial_gyro_magnitude_max_rad_s": float(initial_gm.max()),
        "gyro_bias_rad_s": [float(v) for v in bias],
        "gyro_bias_dps": [float(v * 180 / math.pi) for v in bias],
        "gyro_bias_source": "mean gyro over initial 10s stationary estimate (not field-calibrated truth)",
        "mean_accel_rest_m_s2": [float(v) for v in accel_mean],
        "mean_accel_rest_g": [float(v) for v in accel_mean_g],
        "mean_accel_rest_norm_m_s2": accel_norm,
        "mean_accel_rest_norm_g": accel_norm / GRAVITY,
        "tilt_from_z_deg": tilt,
        "estimated_motion_onset_ms": motion_start_ms,
        "orientation_note": "정지 구간 평균 중력 벡터가 z축과 일치하지 않아 센서가 평평하게 장착되지 않았다(축 방향/기울기 확인 필요). SIMUL 오른발 좌표계와 동일한 축 방향인지는 별도 실물 확인이 필요하며, 이 스크립트는 축 회전을 임의 적용하지 않는다.",
    }


def build_windows(t_ms: np.ndarray, accel: np.ndarray, gyro: np.ndarray, fsr: np.ndarray) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    """실제 시간축을 유지하면서 50Hz 2초(100샘플)/1초 이동 창을 grid tolerance ±8ms로 구성."""
    t0 = float(t_ms[0])
    # sample stream 6ch physical for right foot: ax,ay,az,gx,gy,gz
    series = np.concatenate([accel, gyro], axis=1)
    windows, fsr_windows, metas = [], [], []
    max_k = int(math.floor(((t_ms[-1] - t0) - 1980.0) / 1000.0))
    for k in range(max_k + 1):
        grid_start = t0 + k * 1000.0
        expected = grid_start + np.arange(100, dtype=np.float64) * SAMPLE_INTERVAL_MS
        idxs = []
        used = set()
        ok = True
        for exp_t in expected:
            # 가장 가까운 실제 샘플을 |차| <= 8ms에서 찾는다(샘플을 복제/이동하지 않음)
            candidates = np.where(np.abs(t_ms - exp_t) <= GRID_TOL_MS + 1e-9)[0]
            candidates = [int(i) for i in candidates if int(i) not in used]
            if len(candidates) != 1:
                # ±8ms 안에 정확히 하나가 없으면 이 창은 불완전(임의 보간/이전 샘플 사용 금지)
                ok = False
                break
            idx = candidates[0]
            used.add(idx)
            idxs.append(idx)
        if not ok:
            continue
        idx_arr = np.asarray(idxs)
        windows.append(series[idx_arr].T.astype(np.float32))
        fsr_windows.append(fsr[idx_arr].T.astype(np.float32))
        actual_t = t_ms[idx_arr]
        metas.append(
            {
                "window_index": k,
                "grid_start_ms": grid_start,
                "grid_end_ms": grid_start + 1980.0,
                "actual_first_ms": float(actual_t[0]),
                "actual_last_ms": float(actual_t[-1]),
                "max_abs_jitter_ms": float(np.max(np.abs(actual_t - expected))),
                "start_sec": (grid_start - t0) / 1000.0,
                "end_sec": (grid_start + 1980.0 - t0) / 1000.0,
                "sample_count": 100,
            }
        )
    return np.asarray(windows, dtype=np.float32), np.asarray(fsr_windows, dtype=np.float32), metas


def softmax(logits: np.ndarray) -> np.ndarray:
    z = logits - logits.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def predict_dl(model, windows: np.ndarray) -> np.ndarray:
    model.eval()
    outs = []
    with torch.no_grad():
        for start in range(0, len(windows), 128):
            xb = torch.from_numpy(windows[start : start + 128].astype(np.float32))
            outs.append(model(xb).cpu().numpy())
    return softmax(np.concatenate(outs, axis=0))


def predict_right_lr(windows: np.ndarray, lr_payload: dict) -> np.ndarray:
    feature_names = lr_payload["feature_names"]
    scaler = lr_payload["scaler"]
    mean = np.asarray(scaler["mean"], dtype=np.float64)
    scale = np.asarray(scaler["scale"], dtype=np.float64)
    coef = np.asarray(lr_payload["coefficients"][0], dtype=np.float64)
    intercept = float(lr_payload["intercepts"][0])
    feats = []
    for window in windows:
        ra = window[0:3].T
        rg = window[3:6].T
        extracted = extract_imu_features(ra, rg, ra, rg, sample_rate_hz=50, window_samples=100)
        if not extracted["valid"]:
            raise RuntimeError(extracted["reasons"])
        feats.append([float(extracted["values"][name]) for name in feature_names])
    X = (np.asarray(feats, dtype=np.float64) - mean) / scale
    logits = X @ coef + intercept
    # sigmoid; class order [standing, walking] consistent with existing right_lr fit
    p1 = 1.0 / (1.0 + np.exp(-logits))
    return np.column_stack([1.0 - p1, p1])


def predictions_to_records(metas, model_name, variant, probs):
    rows = []
    for meta, p in zip(metas, probs):
        p_stand, p_walk = float(p[0]), float(p[1])
        conf = max(p_stand, p_walk)
        argmax = "walking" if p_walk >= p_stand else "standing"
        hold = conf < THRESHOLD
        rows.append(
            {
                "window_index": meta["window_index"],
                "start_sec": meta["start_sec"],
                "end_sec": meta["end_sec"],
                "grid_start_ms": meta["grid_start_ms"],
                "grid_end_ms": meta["grid_end_ms"],
                "actual_first_ms": meta["actual_first_ms"],
                "actual_last_ms": meta["actual_last_ms"],
                "max_abs_jitter_ms": meta["max_abs_jitter_ms"],
                "model_name": model_name,
                "input_variant": variant,
                "prob_standing": p_stand,
                "prob_walking": p_walk,
                "argmax_label": argmax,
                "confidence": conf,
                "prediction_status": "hold" if hold else "predicted",
                "label": None if hold else argmax,
                "hold_reason": "low_confidence" if hold else None,
            }
        )
    return rows


def summarize_states(rows: list[dict], model_name: str, variant: str) -> dict:
    sub = sorted([r for r in rows if r["model_name"] == model_name and r["input_variant"] == variant], key=lambda r: r["window_index"])
    labels = [r["label"] for r in sub]
    times = [r["end_sec"] for r in sub]
    transitions = []
    for i in range(1, len(labels)):
        prev = labels[i - 1] if labels[i - 1] is not None else "hold"
        cur = labels[i] if labels[i] is not None else "hold"
        if cur != prev:
            transitions.append({"at_sec": times[i], "from": prev, "to": cur, "prob_walking": sub[i]["prob_walking"]})
    return {
        "windows": len(sub),
        "predicted_windows": sum(1 for x in labels if x is not None),
        "hold_windows": sum(1 for x in labels if x is None),
        "hold_rate": (sum(1 for x in labels if x is None) / len(labels)) if labels else None,
        "label_counts": {k: sum(1 for x in labels if x == k) for k in ("walking", "standing", None)},
        "transitions": transitions,
        "first_window_sec": times[0] if times else None,
        "last_window_sec": times[-1] if times else None,
    }


def pressure_window_stats(fsr_windows: np.ndarray) -> dict:
    heel = fsr_windows[:, 0, :]
    ball = fsr_windows[:, 1, :]
    return {
        "heel_mean_adc": heel.mean(axis=1),
        "ball_mean_adc": ball.mean(axis=1),
        "heel_saturation_ratio": (heel >= 4095).mean(axis=1),
        "ball_saturation_ratio": (ball >= 4095).mean(axis=1),
        "heel_gt0_ratio": (heel > 0).mean(axis=1),
        "ball_gt0_ratio": (ball > 0).mean(axis=1),
    }


def crosscorr_lag(x: np.ndarray, y: np.ndarray, max_lag: int = 5) -> dict:
    """window-level exploratory cross-correlation; x/y are 1s-window series."""
    best = {"lag_windows": 0, "lag_sec": 0.0, "correlation": None}
    n = min(len(x), len(y))
    if n < 5:
        return best
    x = x[:n] - np.mean(x[:n]); y = y[:n] - np.mean(y[:n])
    if np.std(x) < 1e-12 or np.std(y) < 1e-12:
        return best
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            a, b = x[: n - lag], y[lag:]
        else:
            a, b = x[-lag:], y[: n + lag]
        if len(a) < 5 or np.std(a) < 1e-12 or np.std(b) < 1e-12:
            continue
        c = float(np.corrcoef(a, b)[0, 1])
        if best["correlation"] is None or abs(c) > abs(best["correlation"]):
            best = {"lag_windows": lag, "lag_sec": float(lag), "correlation": c}
    return best


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="실측 오른발 CSV 전처리·오른발 전용 모델 추론·압력 비교")
    parser.add_argument("--csv", default=ACTUAL_DEFAULT)
    parser.add_argument("--out-dir", default=str(OUT))
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics = json.loads((OUT / "right_model_metrics.json").read_text(encoding="utf-8"))
    ds_meta = json.loads((DATA / "right_dataset_metadata.json").read_text(encoding="utf-8"))
    normalization = ds_meta["normalization"]
    device = torch.device("cpu")

    df = load_actual(args.csv)
    t_ms, accel, gyro, fsr = convert_units(df)
    rest = detect_initial_rest(t_ms, accel, gyro)
    bias = np.asarray(rest["gyro_bias_rad_s"], dtype=np.float64)
    gyro_corrected = gyro - bias[None, :]
    delta = np.diff(t_ms)
    time_quality = {
        "row_count": int(len(df)),
        "sample_columns": list(df.columns),
        "t_ms_start": float(t_ms[0]),
        "t_ms_end": float(t_ms[-1]),
        "duration_ms": float(t_ms[-1] - t_ms[0]),
        "duration_sec": float((t_ms[-1] - t_ms[0]) / 1000.0),
        "median_interval_ms": float(np.median(delta)),
        "min_interval_ms": float(delta.min()),
        "max_interval_ms": float(delta.max()),
        "interval_counts": {str(float(v)): int((delta == v).sum()) for v in sorted(set(delta.tolist()))},
        "max_jitter_from_20ms_ms": float(np.max(np.abs(delta - 20.0))),
        "duplicate_time_count": int(df["t_ms"].duplicated().sum()),
        "missing_value_cells": int(df.isna().sum().sum()),
        "time_monotonic": bool(df["t_ms"].is_monotonic_increasing),
        "grid_tolerance_ms": GRID_TOL_MS,
    }
    fsr_sat = {
        "heel_saturation_ratio": float((fsr[:, 0] >= 4095).mean()),
        "ball_saturation_ratio": float((fsr[:, 1] >= 4095).mean()),
        "heel_gt0_ratio": float((fsr[:, 0] > 0).mean()),
        "ball_gt0_ratio": float((fsr[:, 1] > 0).mean()),
        "heel_min": float(fsr[:, 0].min()), "heel_max": float(fsr[:, 0].max()),
        "ball_min": float(fsr[:, 1].min()), "ball_max": float(fsr[:, 1].max()),
        "heel_mean_adc": float(fsr[:, 0].mean()), "ball_mean_adc": float(fsr[:, 1].mean()),
    }

    windows_raw, fsr_windows, metas = build_windows(t_ms, accel, gyro, fsr)
    windows_bias, _, metas_bias = build_windows(t_ms, accel, gyro_corrected, fsr)
    # 두 창 세트는 동일한 시간 슬롯이어야 한다.
    assert len(windows_raw) == len(metas) and len(windows_bias) == len(metas)
    if metas_bias != metas:
        raise RuntimeError("bias-corrected window alignment mismatch")
    print(f"windows={len(windows_raw)} duration={time_quality['duration_sec']:.2f}s rest_ok={rest['initial_rest_window']['valid_low_motion']} bias={bias}", flush=True)

    prediction_rows: list[dict] = []
    # DL models
    for model_key in ("cnn_lstm", "cnn1d"):
        checkpoint = torch.load(MODELS / f"right_{model_key}_best.pt", map_location="cpu", weights_only=False)
        model = build_right_model(model_key, checkpoint["normalization"], dropout=checkpoint["model_config"].get("dropout", 0.2)).to(device)
        model.load_state_dict(checkpoint["state_dict"])
        model.eval()
        for variant, wins in (("raw", windows_raw), ("bias_corrected", windows_bias)):
            probs = predict_dl(model, wins)
            prediction_rows.extend(predictions_to_records(metas, f"right_{model_key}", variant, probs))
    # Right-foot LR
    lr_payload = json.loads((MODELS / "right_lr.json").read_text(encoding="utf-8"))
    for variant, wins in (("raw", windows_raw), ("bias_corrected", windows_bias)):
        probs = predict_right_lr(wins, lr_payload)
        prediction_rows.extend(predictions_to_records(metas, "right_lr", variant, probs))
    pred_df = pd.DataFrame(prediction_rows)
    # 압력 window 통계 결합
    pw = pressure_window_stats(fsr_windows)
    merge_pressure = pd.DataFrame({**{k: v for k, v in pw.items()}, "window_index": np.arange(len(metas))})
    pred_df = pred_df.merge(merge_pressure, on="window_index", how="left")
    pred_df.to_csv(out_dir / "actual_predictions_right_models.csv", index=False)

    model_names = ["right_cnn_lstm", "right_cnn1d", "right_lr"]
    summary_methods = {}
    for m in model_names:
        for variant in ("raw", "bias_corrected"):
            summary_methods[f"{m}:{variant}"] = summarize_states(prediction_rows, m, variant)

    # 모델 간 일치 여부 (window/variant)
    agreement = {}
    for variant in ("raw", "bias_corrected"):
        per_window = []
        for widx in range(len(metas)):
            vals = {}
            for m in model_names:
                r = pred_df[(pred_df.model_name == m) & (pred_df.input_variant == variant) & (pred_df.window_index == widx)].iloc[0]
                vals[m] = None if pd.isna(r["label"]) else r["label"]
            predicted = [v for v in vals.values() if v is not None]
            per_window.append({"window_index": widx, "labels": vals, "all_agree": bool(predicted and len(predicted) == len(model_names) and len(set(predicted)) == 1), "predicted_count": len(predicted), "hold_count": sum(1 for v in vals.values() if v is None)})
        agreement[variant] = {
            "windows": len(per_window),
            "all_three_agree": sum(1 for x in per_window if x["all_agree"]),
            "all_three_agree_rate": sum(1 for x in per_window if x["all_agree"]) / max(1, len(per_window)),
            "windows_with_hold": sum(1 for x in per_window if x["hold_count"] > 0),
            "disagreements": [x for x in per_window if not x["all_agree"] and x["predicted_count"] > 0],
        }
    raw_vs_bias = {}
    for m in model_names:
        a = pred_df[(pred_df.model_name == m) & (pred_df.input_variant == "raw")].sort_values("window_index")
        b = pred_df[(pred_df.model_name == m) & (pred_df.input_variant == "bias_corrected")].sort_values("window_index")
        pa = a["prob_walking"].to_numpy(); pb = b["prob_walking"].to_numpy()
        raw_vs_bias[m] = {
            "mean_abs_prob_walking_diff": float(np.mean(np.abs(pa - pb))),
            "max_abs_prob_walking_diff": float(np.max(np.abs(pa - pb))),
            "label_changed_windows": int((a["label"].fillna("hold").to_numpy() != b["label"].fillna("hold").to_numpy()).sum()),
            "argmax_changed_windows": int((a["argmax_label"].to_numpy() != b["argmax_label"].to_numpy()).sum()),
            "raw_label_counts": {k: int((a["label"].fillna("hold") == k).sum()) for k in ("walking", "standing", "hold")},
            "bias_corrected_label_counts": {k: int((b["label"].fillna("hold") == k).sum()) for k in ("walking", "standing", "hold")},
        }

    # 압력-모델 temporal comparison (exploratory; no ground-truth labels)
    pressure_compare = {}
    for variant in ("raw", "bias_corrected"):
        sub = pred_df[(pred_df.model_name == "right_cnn_lstm") & (pred_df.input_variant == variant)].sort_values("window_index")
        pw_series = sub["prob_walking"].to_numpy()
        pressure_compare[variant] = {
            "walking_windows": int((sub["label"] == "walking").sum()),
            "standing_windows": int((sub["label"] == "standing").sum()),
            "hold_windows": int((sub["label"].isna()).sum()),
            "by_model_state": {},
            "cross_correlation": {},
        }
        for state_name in ("walking", "standing"):
            ss = sub[sub["label"] == state_name]
            if len(ss):
                pressure_compare[variant]["by_model_state"][state_name] = {
                    "n": int(len(ss)),
                    "heel_mean_adc": float(ss["heel_mean_adc"].mean()),
                    "ball_mean_adc": float(ss["ball_mean_adc"].mean()),
                    "heel_saturation_ratio_mean": float(ss["heel_saturation_ratio"].mean()),
                    "ball_saturation_ratio_mean": float(ss["ball_saturation_ratio"].mean()),
                }
            else:
                pressure_compare[variant]["by_model_state"][state_name] = {"n": 0}
        for col in ("heel_mean_adc", "ball_mean_adc", "heel_saturation_ratio", "ball_saturation_ratio"):
            if len(sub) >= 5 and np.std(pw_series) > 1e-12 and np.std(sub[col].to_numpy()) > 1e-12:
                pressure_compare[variant]["cross_correlation"][col] = crosscorr_lag(pw_series, sub[col].to_numpy(), max_lag=5)
        # pressure mode changes: simple high-level relation, not label
        pressure_compare[variant]["note"] = "압력은 정답 라벨이 아니며 ADC 포화율이 높아 exploratory 상관만 계산했다. 모델 예측과 압력의 시간 지연은 인과·정확도 근거가 아니다."

    raw_pressure = {
        "heel_saturation_ratio": fsr_sat["heel_saturation_ratio"],
        "ball_saturation_ratio": fsr_sat["ball_saturation_ratio"],
        "note": "ADC 4095 포화율. FSR402 ADC를 kgf로 환산하지 않았으며, 포화 구간의 압력 크기 비교는 신뢰할 수 없다.",
    }

    # 실측 원본/보정 시계열 저장(그래프 재현용)
    rel_t_sec = (t_ms - t_ms[0]) / 1000.0
    np.savez_compressed(
        out_dir / "actual_processed.npz",
        rel_sec=rel_t_sec,
        t_ms=t_ms,
        accel_m_s2=accel,
        gyro_rad_s=gyro,
        gyro_bias_corrected_rad_s=gyro_corrected,
        fsr_adc=fsr,
        windows_raw=windows_raw,
        windows_bias_corrected=windows_bias,
        fsr_windows=fsr_windows,
        window_end_sec=np.asarray([m["end_sec"] for m in metas]),
        window_start_sec=np.asarray([m["start_sec"] for m in metas]),
    )

    result = {
        "experiment": "right_foot_actual_arduino_inference_v1",
        "actual_csv": str(args.csv),
        "actual_data_role": "external_test_only_not_used_for_training_or_model_selection",
        "label_availability": "실제 자유 보행 데이터로 직접 기록한 걸음 수·구간 정답 라벨 없음. 따라서 실측 정확도·F1은 계산하지 않는다. 모델 출력은 추정 상태이며 정답 라벨과 구분한다.",
        "time_quality": time_quality,
        "preprocessing": {
            "accel_formula": "raw / 4096 × 9.80665 (m/s², ±8g, 중력 포함)",
            "gyro_formula": "raw / 65.5 × π/180 (rad/s, ±500°/s)",
            "fsr": "ADC 0~4095 그대로 보존, kgf 환산 없음",
            "grid": "50Hz 20ms, 2초 100샘플, 1초 이동, ±8ms 지터 허용(실제 측정 시각 보존)",
        },
        "initial_rest_and_orientation": rest,
        "raw_vs_bias_corrected": raw_vs_bias,
        "window_alignment": {"windows": len(metas), "valid_windows": len(windows_raw), "max_abs_jitter_ms": max((m["max_abs_jitter_ms"] for m in metas), default=None), "first_start_sec": metas[0]["start_sec"] if metas else None, "last_end_sec": metas[-1]["end_sec"] if metas else None},
        "fsr_saturation": fsr_sat,
        "model_outputs": summary_methods,
        "model_agreement": agreement,
        "pressure_comparison": pressure_compare,
        "pressure_caveat": "FSR402 ADC는 포화(heel 약 46.6%, ball 약 74.6%)로 압력 크기/하중 비율의 정답 라벨로 사용하지 않는다. 접촉 시점 검증도 현장 보정과 별도 동기화·직접 계수 확인이 필요하다.",
        "safety_and_limitations": [
            "기존 양발 CNN-LSTM에는 왼발이 없으므로 이 실측 데이터를 입력하지 않았다(왼발 복제/0 채움 금지).",
            "오른발 전용 모델은 SIMUL 오른발 6채널로 학습했으며, 실측은 외부 테스트에만 사용했다.",
            "센서 장착 방향이 SIMUL 오른발 좌표계와 같은지 확인되지 않았고, 초기 정지 구간에서 축 기울기/중력 방향이 관측됐다.",
            "기울기·모델 예측만으로 낙상을 판정하거나 알림을 자동 실행하지 않는다.",
            "실측 정확도/F1은 정답 라벨이 없으므로 산출하지 않는다.",
        ],
    }
    (out_dir / "actual_inference_summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    # SIMUL 성능 비교표(기존 양발 모델은 ml/evaluation에서 읽기만 함)
    two = {}
    for key, path in (("cnn_lstm", "ml/evaluation/dl/cnn_lstm_metrics.json"), ("cnn1d", "ml/evaluation/dl/cnn1d_metrics.json")):
        x = json.loads((ROOT / path).read_text(encoding="utf-8"))
        two[key] = {"validation": x["validation"], "test": x["test"], "source": path}
    lr_two = json.loads((ROOT / "ml/evaluation/final_metrics.json").read_text(encoding="utf-8"))
    two["lr"] = {"validation": lr_two["validation"], "test": lr_two["test"], "source": "ml/evaluation/final_metrics.json"}
    rows = []
    for key, label in (("lr", "양발 LR(선택 36특징)"), ("cnn1d", "양발 1D-CNN"), ("cnn_lstm", "양발 CNN-LSTM"), ("right_lr", "오른발 전용 LR(22특징)"), ("right_cnn1d", "오른발 전용 1D-CNN"), ("right_cnn_lstm", "오른발 전용 CNN-LSTM")):
        if key in two:
            val = two[key]["validation"]; test = two[key]["test"]
        else:
            val = metrics["models"][key]["validation"]; test = metrics["models"][key]["test"]
        rows.append({"model": label, "input": "양발 12ch" if key in ("lr", "cnn1d", "cnn_lstm") else "오른발 6ch", "val_macro_f1": val["macro_f1"], "val_accuracy": val["accuracy"], "test_macro_f1": test["macro_f1"], "test_accuracy": test["accuracy"]})
    pd.DataFrame(rows).to_csv(out_dir / "two_foot_vs_right_foot_metrics.csv", index=False)
    (out_dir / "two_foot_vs_right_foot_metrics.json").write_text(json.dumps({"note": "SIMUL 동일 참여자 분할/테스트 윈도우 기준. 양발 모델은 기존 저장 결과를 읽기만 했고, 오른발 모델은 오른발 6채널 전용이다.", "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"windows": len(windows_raw), "summary": summary_methods["right_cnn_lstm:raw"], "agreement": agreement["raw"]["all_three_agree_rate"], "saved": str(out_dir)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

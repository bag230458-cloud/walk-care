from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.signal import find_peaks

from .imu_contract import (
    IMU_ACCEL_INCLUDES_GRAVITY,
    IMU_ACCEL_UNIT,
    IMU_CANDIDATE_FEATURES,
    IMU_CONTRACT_VERSION,
    IMU_GYRO_UNIT,
    IMU_PEAK_PROMINENCE_RADS,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_WINDOW_SECONDS,
)

_EPS = 1e-9


def _as_side(array: Any, name: str) -> np.ndarray:
    arr = np.asarray(array, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise ValueError(f"{name}는 (N, 3) 배열이어야 합니다.")
    if not np.isfinite(arr).all():
        raise ValueError(f"{name}에 결측 또는 비유한값이 있습니다.")
    return arr


def _stats(values: np.ndarray) -> dict[str, float]:
    mean = float(np.mean(values))
    std = float(np.std(values, ddof=0))
    variance = float(np.var(values, ddof=0))
    energy = float(np.mean(np.square(values)))
    return {
        "mean": mean,
        "std": std,
        "min": float(np.min(values)),
        "max": float(np.max(values)),
        "rms": float(math.sqrt(max(0.0, energy))),
        "variance": variance,
        "energy": energy,
    }


def _diff_rate(values: np.ndarray, fs: float) -> np.ndarray:
    diffs = np.linalg.norm(np.diff(values, axis=0), axis=1) * fs
    return diffs


def _safe_corr(a: np.ndarray, b: np.ndarray) -> float | None:
    if len(a) < 2 or len(b) < 2:
        return None
    a_std = float(np.std(a))
    b_std = float(np.std(b))
    if a_std < _EPS or b_std < _EPS:
        return None
    value = float(np.corrcoef(a, b)[0, 1])
    return value if math.isfinite(value) else None


def _autocorr(values: np.ndarray, fs: float, min_lag_sec: float = 0.25, max_lag_sec: float = 1.5) -> tuple[float | None, float | None]:
    centered = values - float(np.mean(values))
    variance = float(np.mean(np.square(centered)))
    if variance < _EPS:
        return None, None
    max_lag = min(len(values) - 1, int(round(max_lag_sec * fs)))
    min_lag = max(1, int(round(min_lag_sec * fs)))
    if max_lag < min_lag:
        return None, None
    corr = np.correlate(centered, centered, mode="full")[len(centered) - 1 :]
    if corr[0] <= _EPS:
        return None, None
    corr = corr / corr[0]
    seg = corr[min_lag : max_lag + 1]
    if len(seg) == 0:
        return None, None
    best_idx = int(np.argmax(seg))
    return float(seg[best_idx]), float((min_lag + best_idx) / fs)


def _dominant_freq(values: np.ndarray, fs: float, low_hz: float = 0.5, high_hz: float = 5.0) -> float | None:
    centered = values - float(np.mean(values))
    if float(np.mean(np.square(centered))) < _EPS:
        return None
    window = np.hanning(len(centered))
    spectrum = np.fft.rfft(centered * window)
    freqs = np.fft.rfftfreq(len(centered), d=1.0 / fs)
    mask = (freqs >= low_hz) & (freqs <= high_hz)
    if not np.any(mask):
        return None
    power = np.abs(spectrum[mask]) ** 2
    if float(np.max(power)) <= _EPS:
        return None
    return float(freqs[mask][int(np.argmax(power))])


def _peak_count(values: np.ndarray, fs: float) -> int:
    distance = max(1, int(round(0.25 * fs)))
    peaks, _ = find_peaks(values, distance=distance, prominence=IMU_PEAK_PROMINENCE_RADS)
    return int(len(peaks))


def extract_imu_features(
    left_accel: Any,
    left_gyro: Any,
    right_accel: Any,
    right_gyro: Any,
    *,
    sample_rate_hz: float = IMU_TARGET_FS_HZ,
    window_samples: int = IMU_WINDOW_SAMPLES,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "contract_version": IMU_CONTRACT_VERSION,
        "valid": False,
        "reasons": [],
        "feature_names": list(IMU_CANDIDATE_FEATURES),
        "values": None,
        "sample_rate_hz": sample_rate_hz,
        "window_samples": window_samples,
        "window_seconds": window_samples / sample_rate_hz if sample_rate_hz else None,
        "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
    }
    reasons: list[str] = []
    try:
        la = _as_side(left_accel, "left_accel")
        lg = _as_side(left_gyro, "left_gyro")
        ra = _as_side(right_accel, "right_accel")
        rg = _as_side(right_gyro, "right_gyro")
    except ValueError as exc:
        base["reasons"] = [str(exc)]
        return base
    if abs(sample_rate_hz - IMU_TARGET_FS_HZ) > 1e-9:
        reasons.append(f"샘플링 주파수 불일치: {sample_rate_hz}Hz (모델 계약 {IMU_TARGET_FS_HZ}Hz)")
    for name, arr in (("left_accel", la), ("left_gyro", lg), ("right_accel", ra), ("right_gyro", rg)):
        if len(arr) != window_samples:
            reasons.append(f"{name} 샘플 수 불일치: {len(arr)} (필요 {window_samples})")
    if reasons:
        base["reasons"] = reasons
        return base

    la_mag = np.linalg.norm(la, axis=1)
    ra_mag = np.linalg.norm(ra, axis=1)
    lg_mag = np.linalg.norm(lg, axis=1)
    rg_mag = np.linalg.norm(rg, axis=1)
    la_stats = _stats(la_mag)
    ra_stats = _stats(ra_mag)
    lg_stats = _stats(lg_mag)
    rg_stats = _stats(rg_mag)
    la_jerk = _diff_rate(la, sample_rate_hz)
    ra_jerk = _diff_rate(ra, sample_rate_hz)
    lg_change = _diff_rate(lg, sample_rate_hz)
    rg_change = _diff_rate(rg, sample_rate_hz)
    lr_accel_corr = _safe_corr(la_mag, ra_mag)
    lr_gyro_corr = _safe_corr(lg_mag, rg_mag)
    la_ac, la_lag = _autocorr(lg_mag, sample_rate_hz)
    ra_ac, ra_lag = _autocorr(rg_mag, sample_rate_hz)
    la_freq = _dominant_freq(lg_mag, sample_rate_hz)
    ra_freq = _dominant_freq(rg_mag, sample_rate_hz)
    peak_left = _peak_count(lg_mag, sample_rate_hz)
    peak_right = _peak_count(rg_mag, sample_rate_hz)

    optional_missing = [
        name
        for name, value in (
            ("lr_accel_corr", lr_accel_corr),
            ("lr_gyro_corr", lr_gyro_corr),
            ("autocorr_max_left_gyro", la_ac),
            ("autocorr_max_right_gyro", ra_ac),
            ("autocorr_lag_left_sec", la_lag),
            ("autocorr_lag_right_sec", ra_lag),
            ("dominant_freq_left_hz", la_freq),
            ("dominant_freq_right_hz", ra_freq),
        )
        if value is None
    ]
    if optional_missing:
        base["reasons"] = [f"계산 불가 특징(0으로 채우지 않음): {', '.join(optional_missing)}"]
        return base

    values: dict[str, float] = {
        "acc_mag_mean_left": la_stats["mean"],
        "acc_mag_std_left": la_stats["std"],
        "acc_mag_min_left": la_stats["min"],
        "acc_mag_max_left": la_stats["max"],
        "acc_mag_rms_left": la_stats["rms"],
        "acc_mag_variance_left": la_stats["variance"],
        "acc_mag_energy_left": la_stats["energy"],
        "jerk_mag_mean_left": float(np.mean(la_jerk)),
        "jerk_mag_std_left": float(np.std(la_jerk)),
        "acc_mag_mean_right": ra_stats["mean"],
        "acc_mag_std_right": ra_stats["std"],
        "acc_mag_min_right": ra_stats["min"],
        "acc_mag_max_right": ra_stats["max"],
        "acc_mag_rms_right": ra_stats["rms"],
        "acc_mag_variance_right": ra_stats["variance"],
        "acc_mag_energy_right": ra_stats["energy"],
        "jerk_mag_mean_right": float(np.mean(ra_jerk)),
        "jerk_mag_std_right": float(np.std(ra_jerk)),
        "gyro_mag_mean_left": lg_stats["mean"],
        "gyro_mag_std_left": lg_stats["std"],
        "gyro_mag_min_left": lg_stats["min"],
        "gyro_mag_max_left": lg_stats["max"],
        "gyro_mag_rms_left": lg_stats["rms"],
        "gyro_mag_variance_left": lg_stats["variance"],
        "gyro_mag_energy_left": lg_stats["energy"],
        "rotation_change_mean_left": float(np.mean(lg_change)),
        "rotation_change_std_left": float(np.std(lg_change)),
        "gyro_mag_mean_right": rg_stats["mean"],
        "gyro_mag_std_right": rg_stats["std"],
        "gyro_mag_min_right": rg_stats["min"],
        "gyro_mag_max_right": rg_stats["max"],
        "gyro_mag_rms_right": rg_stats["rms"],
        "gyro_mag_variance_right": rg_stats["variance"],
        "gyro_mag_energy_right": rg_stats["energy"],
        "rotation_change_mean_right": float(np.mean(rg_change)),
        "rotation_change_std_right": float(np.std(rg_change)),
        "lr_accel_mean_abs_diff": float(np.mean(np.abs(la_mag - ra_mag))),
        "lr_gyro_mean_abs_diff": float(np.mean(np.abs(lg_mag - rg_mag))),
        "lr_accel_corr": float(lr_accel_corr),
        "lr_gyro_corr": float(lr_gyro_corr),
        "peak_count_left": float(peak_left),
        "peak_count_right": float(peak_right),
        "peak_rate_total_hz": float((peak_left + peak_right) / (window_samples / sample_rate_hz)),
        "autocorr_max_left_gyro": float(la_ac),
        "autocorr_max_right_gyro": float(ra_ac),
        "autocorr_lag_left_sec": float(la_lag),
        "autocorr_lag_right_sec": float(ra_lag),
        "dominant_freq_left_hz": float(la_freq),
        "dominant_freq_right_hz": float(ra_freq),
    }
    missing = [name for name in IMU_CANDIDATE_FEATURES if name not in values or not math.isfinite(values[name])]
    if missing:
        base["reasons"] = [f"특징 계산 실패: {', '.join(missing)}"]
        return base
    base["valid"] = True
    base["values"] = values
    return base

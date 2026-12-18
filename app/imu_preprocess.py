from __future__ import annotations

from fractions import Fraction

import numpy as np
from scipy.signal import butter, resample_poly, sosfiltfilt

from .imu_contract import (
    IMU_LOWPASS_CUTOFF_HZ,
    IMU_SOURCE_FS_HZ,
    IMU_STEP_SAMPLES,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
)


def lowpass_filter(data: np.ndarray, *, fs: float = IMU_SOURCE_FS_HZ, cutoff_hz: float = IMU_LOWPASS_CUTOFF_HZ, order: int = 4) -> np.ndarray:
    array = np.asarray(data, dtype=np.float64)
    if array.ndim == 1:
        array = array.reshape(-1, 1)
    if len(array) < 3 * (order + 1):
        raise ValueError("세그먼트가 저역통과 필터에 너무 짧습니다.")
    sos = butter(order, cutoff_hz, btype="low", fs=fs, output="sos")
    return sosfiltfilt(sos, array, axis=0)


def resample_to_50hz(data: np.ndarray, *, source_fs: float = IMU_SOURCE_FS_HZ, target_fs: float = IMU_TARGET_FS_HZ) -> np.ndarray:
    array = np.asarray(data, dtype=np.float64)
    ratio = Fraction(int(round(target_fs)), int(round(source_fs)))
    return resample_poly(array, ratio.numerator, ratio.denominator, axis=0)


def preprocess_imu_stream(accel: np.ndarray, gyro: np.ndarray, *, source_fs: float = IMU_SOURCE_FS_HZ, target_fs: float = IMU_TARGET_FS_HZ) -> tuple[np.ndarray, np.ndarray]:
    accel_array = np.asarray(accel, dtype=np.float64)
    gyro_array = np.asarray(gyro, dtype=np.float64)
    if accel_array.ndim != 2 or accel_array.shape[1] != 3 or gyro_array.shape != accel_array.shape:
        raise ValueError("가속도·각속도는 같은 길이의 (N, 3) 배열이어야 합니다.")
    if not np.isfinite(accel_array).all() or not np.isfinite(gyro_array).all():
        raise ValueError("가속도·각속도에 결측 또는 비유한값이 있습니다.")
    if abs(source_fs - target_fs) < 1e-9:
        return accel_array.copy(), gyro_array.copy()
    filtered_accel = lowpass_filter(accel_array, fs=source_fs)
    filtered_gyro = lowpass_filter(gyro_array, fs=source_fs)
    return resample_to_50hz(filtered_accel, source_fs=source_fs, target_fs=target_fs), resample_to_50hz(filtered_gyro, source_fs=source_fs, target_fs=target_fs)


def mpu6050_to_common(accel_g: np.ndarray, gyro_dps: np.ndarray, *, gravity: float = 9.80665) -> tuple[np.ndarray, np.ndarray]:
    accel = np.asarray(accel_g, dtype=np.float64) * gravity
    gyro = np.asarray(gyro_dps, dtype=np.float64) * np.pi / 180.0
    return accel, gyro


def window_indices(total_samples: int, window_samples: int = IMU_WINDOW_SAMPLES, step_samples: int = IMU_STEP_SAMPLES) -> list[tuple[int, int]]:
    if total_samples < window_samples:
        return []
    return [(start, start + window_samples) for start in range(0, total_samples - window_samples + 1, step_samples)]

from __future__ import annotations

from typing import Any

import numpy as np


def _finite_vec3(value: Any, field: str, errors: list[str]) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        errors.append(f"{field}는 길이 3 배열이어야 합니다.")
        return None
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not np.isfinite(float(item)):
            errors.append(f"{field}에 유한한 숫자가 아닌 값이 있습니다.")
            return None
        out.append(float(item))
    return out


def _finite_number(value: Any, field: str, errors: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(float(value)):
        errors.append(f"{field}는 유한한 숫자여야 합니다.")
        return None
    return float(value)


def validate_calibration_payload(payload: Any) -> tuple[dict[str, Any] | None, list[str]]:
    if not isinstance(payload, dict):
        return None, ["보정 데이터는 객체여야 합니다."]
    errors: list[str] = []
    device_pair_id = payload.get("device_pair_id")
    if not isinstance(device_pair_id, str) or not device_pair_id.strip():
        errors.append("device_pair_id가 필요합니다.")
    side = payload.get("side")
    if side not in ("left", "right", "both"):
        errors.append("side는 left, right, both 중 하나여야 합니다.")
    status = payload.get("status")
    if status not in ("uncalibrated", "partial", "calibrated"):
        errors.append("status는 uncalibrated, partial, calibrated 중 하나여야 합니다.")
    normalized: dict[str, Any] = {
        "device_pair_id": device_pair_id.strip() if isinstance(device_pair_id, str) else None,
        "side": side,
        "status": status,
    }
    if status == "uncalibrated":
        return normalized if not errors else None, errors
    for field in ("gyro_bias_rad_s", "accel_offset_m_s2", "accel_scale"):
        parsed = _finite_vec3(payload.get(field), field, errors)
        if parsed is not None:
            normalized[field] = parsed
    gravity = _finite_number(payload.get("gravity_m_s2"), "gravity_m_s2", errors)
    if gravity is not None:
        normalized["gravity_m_s2"] = gravity
    sample_rate = _finite_number(payload.get("sample_rate_hz"), "sample_rate_hz", errors)
    if sample_rate is not None:
        if sample_rate <= 0:
            errors.append("sample_rate_hz는 0보다 커야 합니다.")
        else:
            normalized["sample_rate_hz"] = sample_rate
    for field in ("pressure_heel_unloaded", "pressure_ball_unloaded", "pressure_heel_worn", "pressure_ball_worn", "adc_heel_unloaded", "adc_ball_unloaded", "adc_heel_worn", "adc_ball_worn"):
        if field in payload:
            parsed = _finite_number(payload.get(field), field, errors)
            if parsed is not None:
                normalized[field] = parsed
    if isinstance(payload.get("axis_orientation"), str):
        normalized["axis_orientation"] = payload["axis_orientation"]
    for field in ("saturation_accel", "saturation_gyro"):
        if field in payload:
            if not isinstance(payload[field], bool):
                errors.append(f"{field}는 불리언이어야 합니다.")
            else:
                normalized[field] = payload[field]
    if isinstance(payload.get("measured_at"), str):
        normalized["measured_at"] = payload["measured_at"]
    if status == "calibrated":
        required = ("gyro_bias_rad_s", "accel_offset_m_s2", "accel_scale", "gravity_m_s2", "sample_rate_hz", "axis_orientation", "pressure_heel_unloaded", "pressure_ball_unloaded", "pressure_heel_worn", "pressure_ball_worn", "saturation_accel", "saturation_gyro")
        missing = [field for field in required if field not in normalized]
        if missing:
            errors.append("calibrated 상태에는 필수 보정 항목이 모두 필요합니다: " + ", ".join(missing))
    return (normalized if not errors else None), errors


def apply_imu_calibration(accel_mps2: Any, gyro_rad_s: Any, calibration: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    accel = np.asarray(accel_mps2, dtype=np.float64)
    gyro = np.asarray(gyro_rad_s, dtype=np.float64)
    offset = np.asarray(calibration.get("accel_offset_m_s2", [0.0, 0.0, 0.0]), dtype=np.float64)
    scale = np.asarray(calibration.get("accel_scale", [1.0, 1.0, 1.0]), dtype=np.float64)
    bias = np.asarray(calibration.get("gyro_bias_rad_s", [0.0, 0.0, 0.0]), dtype=np.float64)
    if scale.shape != (3,) or np.any(scale == 0):
        raise ValueError("accel_scale은 0이 아닌 길이 3 배열이어야 합니다.")
    return (accel - offset) / scale, gyro - bias


from .imu_preprocess import mpu6050_to_common

DEFAULT_SENSOR_META: dict[str, Any] = {
    "imu_units": "common",
    "imu_calibrated": False,
    "pressure_mode": "normalized",
    "mpu6050_accel_range_g": None,
    "mpu6050_gyro_range_dps": None,
}
SENSOR_META_FIELDS = tuple(DEFAULT_SENSOR_META.keys())
MPU6050_LSB_PER_G = {2: 16384.0, 4: 8192.0, 8: 4096.0, 16: 2048.0}
MPU6050_LSB_PER_DPS = {250: 131.0, 500: 65.5, 1000: 32.8, 2000: 16.4}


def normalize_sensor_meta(value: Any) -> dict[str, Any]:
    meta = value if isinstance(value, dict) else {}
    return {
        "imu_units": meta.get("imu_units", "common"),
        "imu_calibrated": bool(meta.get("imu_calibrated", False)),
        "pressure_mode": meta.get("pressure_mode", "normalized"),
        "mpu6050_accel_range_g": meta.get("mpu6050_accel_range_g"),
        "mpu6050_gyro_range_dps": meta.get("mpu6050_gyro_range_dps"),
    }


def _calibrated_side_data(calibration: dict[str, Any] | None, side: str) -> dict[str, Any] | None:
    if not isinstance(calibration, dict):
        return None
    sides = calibration.get("sides")
    if not isinstance(sides, dict):
        return None
    for key in (side, "both"):
        entry = sides.get(key)
        if isinstance(entry, dict) and entry.get("status") == "calibrated" and isinstance(entry.get("data"), dict):
            return entry["data"]
    return None


def calibration_signature(calibration: dict[str, Any] | None) -> str:
    if not isinstance(calibration, dict):
        return "none"
    sides = calibration.get("sides") if isinstance(calibration.get("sides"), dict) else {}
    stable = {
        "required": bool(calibration.get("required", False)),
        "status": calibration.get("status"),
        "sides": {
            key: {
                "status": value.get("status"),
                "data": value.get("data"),
                "updated_at": value.get("updated_at"),
            }
            for key, value in sorted(sides.items())
            if isinstance(value, dict)
        },
    }
    import json

    return json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _adc_to_pressure(raw_adc: float, adc_unloaded: float, adc_worn: float, pressure_unloaded: float = 0.0, pressure_worn: float = 1.0) -> float:
    span = float(adc_worn) - float(adc_unloaded)
    if abs(span) < 1e-12:
        raise ValueError("ADC 무부하·착용 보정값이 같아 변환할 수 없습니다.")
    ratio = (float(raw_adc) - float(adc_unloaded)) / span
    value = float(pressure_unloaded) + ratio * (float(pressure_worn) - float(pressure_unloaded))
    return float(min(1.0, max(0.0, value)))


def _adc_sensor_value(raw: float, data: dict[str, Any] | None, prefix: str) -> tuple[float, bool]:
    if not isinstance(data, dict):
        return 0.0, False
    unloaded = data.get(f"adc_{prefix}_unloaded")
    worn = data.get(f"adc_{prefix}_worn")
    if any(not isinstance(value, (int, float)) or isinstance(value, bool) for value in (unloaded, worn)):
        return 0.0, False
    try:
        value = _adc_to_pressure(
            raw,
            float(unloaded),
            float(worn),
            float(data.get(f"pressure_{prefix}_unloaded", 0.0)),
            float(data.get(f"pressure_{prefix}_worn", 1.0)),
        )
    except (TypeError, ValueError):
        return 0.0, False
    return value, True


def _adc_direction(data: dict[str, Any] | None, prefix: str) -> str:
    if not isinstance(data, dict):
        return "unknown"
    unloaded = data.get(f"adc_{prefix}_unloaded")
    worn = data.get(f"adc_{prefix}_worn")
    if any(not isinstance(v, (int, float)) or isinstance(v, bool) for v in (unloaded, worn)):
        return "unknown"
    if float(worn) > float(unloaded):
        return "increasing"
    if float(worn) < float(unloaded):
        return "decreasing"
    return "unknown"


def _pressure_row(heel: float, ball: float, data: dict[str, Any] | None) -> tuple[float, float, bool, bool]:
    """뒤꿈치·발볼을 각각 독립 보정한다. 한 센서라도 보정 불가면 missing=True."""
    heel_value, heel_ok = _adc_sensor_value(heel, data, "heel")
    ball_value, ball_ok = _adc_sensor_value(ball, data, "ball")
    return heel_value, ball_value, bool(heel_ok or ball_ok), bool(not (heel_ok and ball_ok))


def transform_packet_rows(
    rows: list[list[Any]],
    *,
    side: str,
    source: str,
    is_public_replay: bool,
    sensor_meta: Any,
    calibration: dict[str, Any] | None,
) -> tuple[list[list[Any]], dict[str, Any]]:
    """Arduino 원시 행을 단위 변환·좌우 보정·ADC 변환한 v1 행으로 만든다.

    시뮬레이터와 SIMUL 공개 데이터에는 실기기 보정값을 절대 적용하지 않는다.
    펌웨어에서 보정했거나(imu_calibrated=true) 이미 공통 단위이면 중복 적용하지 않는다.
    """
    meta = normalize_sensor_meta(sensor_meta)
    allowed = source == "arduino_realtime" and not is_public_replay
    info: dict[str, Any] = {
        "actual_calibration_allowed": bool(allowed),
        "unit_conversion_applied": False,
        "register_lsb_conversion_applied": False,
        "imu_calibration_applied": False,
        "firmware_calibrated": bool(meta["imu_calibrated"]),
        "pressure_adc_conversion_applied": False,
        "pressure_adc_missing_calibration": False,
        "pressure_adc_direction": {"heel": "unknown", "ball": "unknown"},
        "pressure_raw_rows": None,
        "imu_units": meta["imu_units"],
        "pressure_mode": meta["pressure_mode"],
    }
    out_rows = [list(row) for row in rows]
    if not allowed or not out_rows:
        return out_rows, info

    data = _calibrated_side_data(calibration, side)
    if meta["imu_units"] in ("mpu6050_raw", "mpu6050_lsb"):
        accel = np.asarray([[float(r[5]), float(r[6]), float(r[7])] for r in out_rows], dtype=np.float64)
        gyro = np.asarray([[float(r[8]), float(r[9]), float(r[10])] for r in out_rows], dtype=np.float64)
        if meta["imu_units"] == "mpu6050_lsb":
            accel_range = meta.get("mpu6050_accel_range_g")
            gyro_range = meta.get("mpu6050_gyro_range_dps")
            try:
                accel_range = int(accel_range)
                gyro_range = int(gyro_range)
            except (TypeError, ValueError):
                accel_range, gyro_range = None, None
            if accel_range in MPU6050_LSB_PER_G and gyro_range in MPU6050_LSB_PER_DPS:
                accel = accel / MPU6050_LSB_PER_G[accel_range]
                gyro = gyro / MPU6050_LSB_PER_DPS[gyro_range]
                accel, gyro = mpu6050_to_common(accel, gyro)
                info["register_lsb_conversion_applied"] = True
                info["unit_conversion_applied"] = True
            else:
                # 패킷 검증에서 걸러지지만, 직접 호출된 경우 임의 범위로 추정하지 않는다.
                info["register_lsb_configuration_missing"] = True
        else:
            accel, gyro = mpu6050_to_common(accel, gyro)
            info["unit_conversion_applied"] = True
        if not info.get("register_lsb_configuration_missing"):
            for i, row in enumerate(out_rows):
                row[5], row[6], row[7] = float(accel[i, 0]), float(accel[i, 1]), float(accel[i, 2])
                row[8], row[9], row[10] = float(gyro[i, 0]), float(gyro[i, 1]), float(gyro[i, 2])

    if not meta["imu_calibrated"] and data is not None:
        accel = np.asarray([[float(r[5]), float(r[6]), float(r[7])] for r in out_rows], dtype=np.float64)
        gyro = np.asarray([[float(r[8]), float(r[9]), float(r[10])] for r in out_rows], dtype=np.float64)
        accel, gyro = apply_imu_calibration(accel, gyro, data)
        for i, row in enumerate(out_rows):
            row[5], row[6], row[7] = float(accel[i, 0]), float(accel[i, 1]), float(accel[i, 2])
            row[8], row[9], row[10] = float(gyro[i, 0]), float(gyro[i, 1]), float(gyro[i, 2])
        info["imu_calibration_applied"] = True

    if meta["pressure_mode"] == "adc":
        info["pressure_adc_direction"] = {"heel": _adc_direction(data, "heel"), "ball": _adc_direction(data, "ball")}
        info["pressure_raw_rows"] = [[float(row[1]), float(row[2])] for row in out_rows]
        converted_any = False
        missing_any = False
        for row in out_rows:
            heel, ball, converted, missing = _pressure_row(float(row[1]), float(row[2]), data)
            row[1], row[2] = heel, ball
            converted_any = converted_any or converted
            missing_any = missing_any or missing
        info["pressure_adc_conversion_applied"] = converted_any
        info["pressure_adc_missing_calibration"] = missing_any
    return out_rows, info

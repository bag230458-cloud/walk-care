from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import fmean, pstdev
from typing import Any

from .imu_contract import (
    IMU_ACCEL_INCLUDES_GRAVITY,
    IMU_ACCEL_UNIT,
    IMU_CANDIDATE_FEATURES,
    IMU_CLASSES,
    IMU_CLASS_KO,
    IMU_CONTRACT_VERSION,
    IMU_GYRO_UNIT,
    IMU_MIN_CONFIDENCE,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_WINDOW_SECONDS,
)

MODEL_CONTRACT_VERSION = "v1"
MODEL_FEATURE_WINDOW_MS = 2000
FEATURE_NAMES = (
    "left_heel_mean",
    "left_heel_std",
    "left_ball_mean",
    "left_ball_std",
    "right_heel_mean",
    "right_heel_std",
    "right_ball_mean",
    "right_ball_std",
    "gyro_mag_mean",
    "gyro_mag_std",
    "accel_mag_mean",
    "accel_mag_std",
    "left_sample_count",
    "right_sample_count",
)
MODEL_LABEL_KO = {"walking": "걷기", "stationary": "정지", "unknown": "판정 보류"}


def _mean_std(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    return float(fmean(values)), float(pstdev(values)) if len(values) > 1 else 0.0


def extract_features(samples: list[dict[str, Any]], window_ms: int = MODEL_FEATURE_WINDOW_MS) -> dict[str, Any]:
    if not samples:
        return {
            "contract_version": MODEL_CONTRACT_VERSION,
            "window_ms": window_ms,
            "sample_count": 0,
            "values": {name: 0.0 for name in FEATURE_NAMES},
        }
    latest = max(float(s["abs_ms"]) for s in samples)
    recent = [s for s in samples if float(s["abs_ms"]) >= latest - window_ms]
    left = [s for s in recent if s["side"] == "left"]
    right = [s for s in recent if s["side"] == "right"]
    gyro = [
        math.sqrt(float(s["gx"]) ** 2 + float(s["gy"]) ** 2 + float(s["gz"]) ** 2)
        for s in recent
    ]
    accel = [
        math.sqrt(float(s["ax"]) ** 2 + float(s["ay"]) ** 2 + float(s["az"]) ** 2)
        for s in recent
    ]
    values: dict[str, float] = {}
    for side_name, rows in (("left", left), ("right", right)):
        heel_mean, heel_std = _mean_std([float(s["heel"]) for s in rows])
        ball_mean, ball_std = _mean_std([float(s["ball"]) for s in rows])
        values[f"{side_name}_heel_mean"] = round(heel_mean, 6)
        values[f"{side_name}_heel_std"] = round(heel_std, 6)
        values[f"{side_name}_ball_mean"] = round(ball_mean, 6)
        values[f"{side_name}_ball_std"] = round(ball_std, 6)
    gyro_mean, gyro_std = _mean_std(gyro)
    accel_mean, accel_std = _mean_std(accel)
    values["gyro_mag_mean"] = round(gyro_mean, 6)
    values["gyro_mag_std"] = round(gyro_std, 6)
    values["accel_mag_mean"] = round(accel_mean, 6)
    values["accel_mag_std"] = round(accel_std, 6)
    values["left_sample_count"] = float(len(left))
    values["right_sample_count"] = float(len(right))
    return {
        "contract_version": MODEL_CONTRACT_VERSION,
        "window_ms": window_ms,
        "sample_count": len(recent),
        "values": values,
    }


class ModelRunner:
    def __init__(self, model_path: str | None = None):
        self.model_path = str(model_path) if model_path else None
        self.status = "not_connected"
        self.reason = "학습된 모델 파일 미연결 — 예측값·정확도를 표시하지 않음"
        self.contract_version = MODEL_CONTRACT_VERSION
        self.model_type: str | None = None
        self.model_version: str | None = None
        self.classes: list[str] = []
        self.coefficients: list[list[float]] = []
        self.intercepts: list[float] = []
        self.imu_feature_names: list[str] = []
        self.imu_scaler_mean: list[float] = []
        self.imu_scaler_scale: list[float] = []
        self.imu_coefficients: list[list[float]] = []
        self.imu_intercepts: list[float] = []
        self.confidence_threshold = IMU_MIN_CONFIDENCE
        self.model_metadata: dict[str, Any] = {}
        if self.model_path:
            self.load(self.model_path)

    def _reset_model(self) -> None:
        self.contract_version = MODEL_CONTRACT_VERSION
        self.model_type = None
        self.model_version = None
        self.classes = []
        self.coefficients = []
        self.intercepts = []
        self.imu_feature_names = []
        self.imu_scaler_mean = []
        self.imu_scaler_scale = []
        self.imu_coefficients = []
        self.imu_intercepts = []
        self.confidence_threshold = IMU_MIN_CONFIDENCE
        self.model_metadata = {}

    def _set_not_connected(self, reason: str) -> None:
        self.status = "not_connected"
        self.reason = reason
        self._reset_model()

    def _load_imu_model(self, raw: dict[str, Any]) -> None:
        if raw.get("model_type") != "logistic_regression":
            raise ValueError("model_type")
        model_version = raw.get("model_version")
        if not isinstance(model_version, str) or not model_version.strip():
            raise ValueError("version")
        classes = raw.get("classes")
        if classes != list(IMU_CLASSES):
            raise ValueError("classes")
        feature_names = raw.get("feature_names")
        if (
            not isinstance(feature_names, list)
            or not feature_names
            or len(set(feature_names)) != len(feature_names)
            or any(name not in IMU_CANDIDATE_FEATURES for name in feature_names)
        ):
            raise ValueError("features")
        scaler = raw.get("scaler")
        if not isinstance(scaler, dict) or scaler.get("type") != "standard_scaler":
            raise ValueError("scaler")
        mean = scaler.get("mean")
        scale = scaler.get("scale")
        if not isinstance(mean, list) or not isinstance(scale, list) or len(mean) != len(feature_names) or len(scale) != len(feature_names):
            raise ValueError("scaler")
        parsed_mean: list[float] = []
        parsed_scale: list[float] = []
        for value in mean:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError("scaler")
            parsed_mean.append(float(value))
        for value in scale:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
                raise ValueError("scaler")
            parsed_scale.append(float(value))
        coefficients = raw.get("coefficients")
        intercepts = raw.get("intercepts")
        if not isinstance(coefficients, list) or len(coefficients) != 1:
            raise ValueError("coefficients")
        if not isinstance(intercepts, list) or len(intercepts) != 1:
            raise ValueError("intercepts")
        row = coefficients[0]
        if not isinstance(row, list) or len(row) != len(feature_names):
            raise ValueError("coefficients")
        parsed_row: list[float] = []
        for value in row:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError("coefficients")
            parsed_row.append(float(value))
        intercept_value = intercepts[0]
        if isinstance(intercept_value, bool) or not isinstance(intercept_value, (int, float)) or not math.isfinite(float(intercept_value)):
            raise ValueError("intercepts")
        input_spec = raw.get("input")
        if not isinstance(input_spec, dict):
            raise ValueError("input")
        if input_spec.get("sample_rate_hz") != IMU_TARGET_FS_HZ or input_spec.get("window_samples") != IMU_WINDOW_SAMPLES:
            raise ValueError("input")
        if abs(float(input_spec.get("window_seconds", 0.0)) - IMU_WINDOW_SECONDS) > 1e-9:
            raise ValueError("input")
        if input_spec.get("accel_unit") != IMU_ACCEL_UNIT or input_spec.get("gyro_unit") != IMU_GYRO_UNIT:
            raise ValueError("input")
        if input_spec.get("accel_includes_gravity") is not IMU_ACCEL_INCLUDES_GRAVITY:
            raise ValueError("input")
        threshold = raw.get("confidence_threshold", IMU_MIN_CONFIDENCE)
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not (0.0 < float(threshold) <= 1.0):
            raise ValueError("threshold")
        self.contract_version = IMU_CONTRACT_VERSION
        self.model_type = "logistic_regression"
        self.model_version = model_version
        self.classes = list(classes)
        self.imu_feature_names = list(feature_names)
        self.imu_scaler_mean = parsed_mean
        self.imu_scaler_scale = parsed_scale
        self.imu_coefficients = [parsed_row]
        self.imu_intercepts = [float(intercept_value)]
        self.confidence_threshold = float(threshold)
        self.model_metadata = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        self.coefficients = []
        self.intercepts = []

    def load(self, path: str | None = None) -> dict[str, Any]:
        if path:
            self.model_path = str(path)
        if not self.model_path:
            self._set_not_connected("학습된 모델 파일 미연결 — 예측값·정확도를 표시하지 않음")
            return self.info()
        model_file = Path(self.model_path)
        if not model_file.is_file():
            self._set_not_connected("모델 파일이 없어 미연결 상태로 유지")
            return self.info()
        try:
            raw = json.loads(model_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("model")
        except Exception:
            self.status = "error"
            self.reason = "모델 파일을 읽거나 해석할 수 없어 미연결 상태로 유지"
            self._reset_model()
            return self.info()
        if raw.get("contract_version") == IMU_CONTRACT_VERSION:
            try:
                self._load_imu_model(raw)
            except Exception:
                self.status = "error"
                self.reason = "IMU 모델 파일 형식이 계약과 달라 미연결 상태로 유지"
                self._reset_model()
                return self.info()
            self.status = "connected"
            self.reason = "학습된 IMU 모델 연결됨 — 규칙 기반 걸음 검출과 별도로 표시"
            return self.info()
        try:
            if raw.get("contract_version") != MODEL_CONTRACT_VERSION:
                raise ValueError("contract")
            if raw.get("feature_names") != list(FEATURE_NAMES):
                raise ValueError("features")
            model_version = raw.get("model_version")
            classes = raw.get("classes")
            coefficients = raw.get("coefficients")
            intercepts = raw.get("intercepts")
            if not isinstance(model_version, str) or not model_version.strip():
                raise ValueError("version")
            if not isinstance(classes, list) or not classes or not all(isinstance(c, str) and c for c in classes):
                raise ValueError("classes")
            if not isinstance(coefficients, list) or len(coefficients) != len(classes):
                raise ValueError("coefficients")
            if not isinstance(intercepts, list) or len(intercepts) != len(classes):
                raise ValueError("intercepts")
            parsed_coefficients: list[list[float]] = []
            for row in coefficients:
                if not isinstance(row, list) or len(row) != len(FEATURE_NAMES):
                    raise ValueError("coefficients")
                parsed_row: list[float] = []
                for value in row:
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                        raise ValueError("coefficients")
                    parsed_row.append(float(value))
                parsed_coefficients.append(parsed_row)
            parsed_intercepts: list[float] = []
            for value in intercepts:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                    raise ValueError("intercepts")
                parsed_intercepts.append(float(value))
        except Exception:
            self.status = "error"
            self.reason = "모델 파일 형식이 계약과 달라 미연결 상태로 유지"
            self._reset_model()
            return self.info()
        self.contract_version = MODEL_CONTRACT_VERSION
        self.model_type = "linear_v1"
        self.imu_feature_names = []
        self.imu_scaler_mean = []
        self.imu_scaler_scale = []
        self.imu_coefficients = []
        self.imu_intercepts = []
        self.status = "connected"
        self.reason = "학습된 모델 연결됨 — 규칙 기반 걸음 검출과 별도로 표시"
        self.model_version = model_version
        self.classes = list(classes)
        self.coefficients = parsed_coefficients
        self.intercepts = parsed_intercepts
        self.model_metadata = {}
        return self.info()

    def info(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "status": self.status,
            "enabled": self.status == "connected",
            "used": False,
            "prediction_status": "not_run",
            "hold_reason": None,
            "contract_version": self.contract_version,
            "model_type": self.model_type,
            "feature_window_ms": MODEL_FEATURE_WINDOW_MS,
            "feature_names": list(self.imu_feature_names) if self.imu_feature_names else list(FEATURE_NAMES),
            "model_version": self.model_version,
            "label": None,
            "label_ko": None,
            "probabilities": None,
            "confidence_threshold": self.confidence_threshold,
            "note": self.reason,
        }
        if self.contract_version == IMU_CONTRACT_VERSION:
            info.update(
                {
                    "sample_rate_hz": IMU_TARGET_FS_HZ,
                    "window_samples": IMU_WINDOW_SAMPLES,
                    "window_seconds": IMU_WINDOW_SECONDS,
                    "accel_unit": IMU_ACCEL_UNIT,
                    "gyro_unit": IMU_GYRO_UNIT,
                    "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY,
                    "classes": list(self.classes),
                }
            )
        return info

    def predict(self, features: dict[str, Any]) -> dict[str, Any]:
        info = self.info()
        if self.status != "connected":
            return info
        if self.contract_version != MODEL_CONTRACT_VERSION:
            info["note"] = "입력 특징 계약 불일치 — IMU 특징 추출(predict_imu) 필요, 추론 보류"
            info["hold_reason"] = "feature_contract_mismatch"
            info["prediction_status"] = "hold"
            return info
        values = features.get("values") if isinstance(features, dict) else None
        if not isinstance(values, dict):
            return info
        try:
            vector = [float(values[name]) for name in FEATURE_NAMES]
        except (KeyError, TypeError, ValueError):
            return info
        if not all(math.isfinite(v) for v in vector):
            return info
        logits = [
            intercept + sum(coefficient * value for coefficient, value in zip(row, vector))
            for intercept, row in zip(self.intercepts, self.coefficients)
        ]
        max_logit = max(logits)
        exps = [math.exp(value - max_logit) for value in logits]
        total = sum(exps) or 1.0
        probabilities = {label: round(value / total, 4) for label, value in zip(self.classes, exps)}
        best_index = max(range(len(logits)), key=lambda i: logits[i])
        label = self.classes[best_index]
        info.update(
            {
                "used": True,
                "prediction_status": "predicted",
                "label": label,
                "label_ko": MODEL_LABEL_KO.get(label, label),
                "probabilities": probabilities,
            }
        )
        return info

    def predict_imu(self, features: dict[str, Any], *, context: dict[str, Any] | None = None, confidence_threshold: float | None = None) -> dict[str, Any]:
        info = self.info()
        if self.status != "connected" or self.contract_version != IMU_CONTRACT_VERSION:
            if self.status == "connected":
                info["prediction_status"] = "hold"
                info["hold_reason"] = "model_contract_mismatch"
                info["note"] = "IMU 모델이 연결되지 않아 추론할 수 없음"
            return info
        threshold = self.confidence_threshold if confidence_threshold is None else float(confidence_threshold)

        def hold(reason: str, note: str, probabilities: dict[str, float] | None = None) -> dict[str, Any]:
            info.update(
                {
                    "used": False,
                    "prediction_status": "hold",
                    "hold_reason": reason,
                    "label": None,
                    "label_ko": None,
                    "probabilities": probabilities,
                    "note": note,
                }
            )
            return info

        if not isinstance(context, dict):
            return hold("context_missing", "착용·측정·연결 상태가 확인되지 않아 판정 보류")
        if context.get("wear_state") != "worn":
            return hold("wear_not_confirmed", "미착용 또는 착용 미확인으로 판정 보류")
        if context.get("measurement_active") is not True:
            return hold("measurement_stopped", "측정 중단으로 판정 보류")
        if context.get("connection_status") != "connected":
            return hold("connection_not_connected", "기기 연결 끊김·지연으로 판정 보류")
        if context.get("both_feet_valid") is not True:
            return hold("sensor_missing", "양쪽 발 유효 데이터가 2초 이상 확보되지 않아 판정 보류")
        if context.get("model_version") not in (None, self.model_version):
            return hold("model_version_mismatch", "입력 모델 버전이 로드된 모델과 달라 추론 중단")
        if context.get("sensor_units") is not None:
            units = context.get("sensor_units")
            if not isinstance(units, dict) or units.get("accel") != IMU_ACCEL_UNIT or units.get("gyro") != IMU_GYRO_UNIT:
                return hold("unit_mismatch", "입력 센서 단위가 모델 계약과 달라 추론 중단")
        if not isinstance(features, dict) or features.get("contract_version") != IMU_CONTRACT_VERSION or features.get("valid") is not True:
            return hold("feature_contract_mismatch", "IMU 특징 입력 계약이 맞지 않아 추론 중단")
        if features.get("sample_rate_hz") != IMU_TARGET_FS_HZ or features.get("window_samples") != IMU_WINDOW_SAMPLES:
            return hold("feature_contract_mismatch", "샘플링 주파수·윈도우 크기가 모델 계약과 달라 추론 중단")
        if abs(float(features.get("window_seconds", 0.0)) - IMU_WINDOW_SECONDS) > 1e-9:
            return hold("feature_contract_mismatch", "윈도우 시간이 모델 계약과 달라 추론 중단")
        units = features.get("units")
        if not isinstance(units, dict) or units.get("accel") != IMU_ACCEL_UNIT or units.get("gyro") != IMU_GYRO_UNIT or units.get("accel_includes_gravity") is not IMU_ACCEL_INCLUDES_GRAVITY:
            return hold("unit_mismatch", "특징의 센서 단위가 모델 계약과 달라 추론 중단")
        values = features.get("values")
        if not isinstance(values, dict):
            return hold("feature_contract_mismatch", "특징 값이 없어 추론 보류")
        try:
            raw_vector = [float(values[name]) for name in self.imu_feature_names]
        except (KeyError, TypeError, ValueError):
            return hold("feature_contract_mismatch", "필요한 특징이 없어 추론 보류")
        if not all(math.isfinite(v) for v in raw_vector):
            return hold("feature_contract_mismatch", "특징에 비유한값이 있어 추론 보류")
        vector = [
            (value - mean) / scale
            for value, mean, scale in zip(raw_vector, self.imu_scaler_mean, self.imu_scaler_scale)
        ]
        z = self.imu_intercepts[0] + sum(c * v for c, v in zip(self.imu_coefficients[0], vector))
        p_walking = 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, z))))
        p_standing = 1.0 - p_walking
        probabilities = {"standing": round(p_standing, 4), "walking": round(p_walking, 4)}
        confidence = max(p_walking, p_standing)
        if confidence < threshold:
            return hold("low_confidence", f"분류 신뢰도 부족({confidence:.3f} < {threshold:.2f})으로 판정 보류", probabilities)
        label = "walking" if p_walking >= 0.5 else "standing"
        info.update(
            {
                "used": True,
                "prediction_status": "predicted",
                "hold_reason": None,
                "label": label,
                "label_ko": IMU_CLASS_KO.get(label, label),
                "probabilities": probabilities,
            }
        )
        return info

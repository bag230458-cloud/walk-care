from __future__ import annotations

import atexit
import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from .imu_contract import (
    IMU_ACCEL_INCLUDES_GRAVITY,
    IMU_ACCEL_UNIT,
    IMU_CONTRACT_VERSION,
    IMU_CANDIDATE_FEATURES,
    IMU_GYRO_UNIT,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_WINDOW_SECONDS,
)
from .ml_model import ModelRunner

MODEL_ORDER = ("lr", "xgb", "cnn1d", "cnn_lstm")
MODEL_LABELS = {
    "lr": "Logistic Regression",
    "xgb": "XGBoost",
    "cnn1d": "1D-CNN",
    "cnn_lstm": "CNN-LSTM",
}
MODEL_VERSIONS = {
    "cnn1d": "simul-cnn1d-v1.0.0",
    "cnn_lstm": "simul-cnn-lstm-v1.0.0",
}
THRESHOLD = 0.70


class XGBSubprocessClient:
    def __init__(self, model_path: Path, meta_path: Path, root: Path):
        self.model_path = model_path
        self.meta_path = meta_path
        self.root = root
        self.proc: subprocess.Popen[str] | None = None
        self.ready = False
        self.error: str | None = None
        self.feature_names: list[str] = list(IMU_CANDIDATE_FEATURES)
        self.lock = threading.Lock()
        self.pid: int | None = None

    def start(self) -> bool:
        if self.proc is not None and self.proc.poll() is None and self.ready:
            return True
        self.ready = False
        self.error = None
        try:
            cmd = [sys.executable, "-u", "-m", "app.xgb_worker", "--model", str(self.model_path), "--metadata", str(self.meta_path)]
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.root),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            self.proc = proc
            line = proc.stdout.readline() if proc.stdout is not None else ""
            try:
                info = json.loads(line)
            except Exception:
                info = {"ready": False, "error": "XGBoost 작업자 응답 없음"}
            if info.get("ready") is True:
                self.ready = True
                self.pid = proc.pid
                features = info.get("feature_names")
                if isinstance(features, list) and features:
                    self.feature_names = [str(x) for x in features]
                return True
            self.error = str(info.get("error") or "XGBoost 작업자 시작 실패")
            self.close()
            return False
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self.close()
            return False

    def predict(self, values: list[float]) -> tuple[float, float]:
        with self.lock:
            if not self.ready or self.proc is None or self.proc.poll() is not None:
                if not self.start():
                    raise RuntimeError(self.error or "XGBoost worker unavailable")
            if self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
                raise RuntimeError("XGBoost worker unavailable")
            try:
                self.proc.stdin.write(json.dumps({"features": values}) + "\n")
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
                info = json.loads(line)
            except Exception as exc:
                raise RuntimeError(f"XGBoost worker 통신 실패: {type(exc).__name__}") from exc
            if "error" in info:
                raise RuntimeError(str(info["error"]))
            return float(info["probability_standing"]), float(info["probability_walking"])

    def close(self) -> None:
        proc = self.proc
        self.proc = None
        self.ready = False
        self.pid = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def _base_result(model: str, status: str, note: str, version: str | None = None) -> dict[str, Any]:
    return {
        "model": model,
        "model_label": MODEL_LABELS.get(model, model),
        "model_version": version,
        "status": status,
        "enabled": status == "connected",
        "used": False,
        "prediction_status": "not_run",
        "hold_reason": None,
        "label": None,
        "label_ko": None,
        "probabilities": None,
        "inference_ms": None,
        "note": note,
        "contract_version": None,
    }


def _hold_result(model: str, base: dict[str, Any], reason: str, note: str, probabilities: dict[str, float] | None = None, inference_ms: float | None = None) -> dict[str, Any]:
    result = dict(base)
    result.update(
        {
            "used": False,
            "prediction_status": "hold",
            "hold_reason": reason,
            "label": None,
            "label_ko": None,
            "probabilities": probabilities,
            "inference_ms": inference_ms,
            "note": note,
        }
    )
    return result


def _display_label(label: str | None) -> str | None:
    return {"standing": "서 있기", "walking": "걷기"}.get(label) if label else None


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


class ModelRuntime:
    def __init__(
        self,
        *,
        root: str | os.PathLike[str] | None = None,
        lr_path: str | os.PathLike[str] | None = None,
        model_dir: str | os.PathLike[str] | None = None,
        active_model: str | None = None,
    ):
        self.root = Path(root).resolve() if root is not None else Path(__file__).resolve().parent.parent
        self.model_dir = Path(model_dir).resolve() if model_dir is not None else self.root / "ml" / "models"
        self.active_model = (active_model or os.environ.get("WALKCARE_ACTIVE_MODEL") or "cnn_lstm").strip().lower()
        if self.active_model not in MODEL_ORDER:
            self.active_model = "cnn_lstm"
        self.lr_path = Path(lr_path).resolve() if lr_path is not None else self.model_dir / "imu_walking_standing_v1.json"
        self.lr_runner: ModelRunner | None = None
        self._lr_loaded = False
        self._xgb_client: XGBSubprocessClient | None = None
        self._xgb_loaded = False
        self.xgb_features: list[str] = list(IMU_CANDIDATE_FEATURES)
        self.xgb_version = "simul-imu-xgb-v1.0.0"
        self.xgb_status = "not_connected"
        self.xgb_note = "XGBoost 모델 파일 미연결"
        self._onnx_loaded = {"cnn1d": False, "cnn_lstm": False}
        self.onnx_sessions: dict[str, Any] = {}
        self.onnx_status: dict[str, str] = {"cnn1d": "not_connected", "cnn_lstm": "not_connected"}
        self.onnx_notes: dict[str, str] = {"cnn1d": "ONNX 모델 파일 미연결", "cnn_lstm": "ONNX 모델 파일 미연결"}
        self._ort = None
        self._closed = False
        atexit.register(self.close)
        if self.active_model == "lr":
            self._ensure_lr()
        elif self.active_model == "xgb":
            self._ensure_xgb()
        else:
            self._ensure_onnx(self.active_model)

    def _ensure_lr(self) -> ModelRunner:
        if not self._lr_loaded:
            self._lr_loaded = True
            self.lr_runner = ModelRunner(str(self.lr_path)) if self.lr_path.is_file() else ModelRunner(None)
        assert self.lr_runner is not None
        return self.lr_runner

    def _ensure_xgb(self) -> None:
        if self._xgb_loaded:
            return
        self._xgb_loaded = True
        xgb_path = self.model_dir / "xgb_imu_v1.json"
        meta_path = self.model_dir / "xgb_imu_v1_metadata.json"
        if not xgb_path.is_file():
            self.xgb_status = "not_connected"
            self.xgb_note = "XGBoost 모델 파일 미연결"
            return
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(meta.get("feature_names"), list) and meta["feature_names"]:
                    self.xgb_features = [str(f) for f in meta["feature_names"]]
                if isinstance(meta.get("model_version"), str) and meta["model_version"]:
                    self.xgb_version = meta["model_version"]
            except Exception:
                pass
        self._xgb_client = XGBSubprocessClient(xgb_path, meta_path, self.root)
        self.xgb_status = "configured"
        self.xgb_note = "XGBoost 작업자 프로세스 지연 시작 대기"

    def _ensure_onnx(self, key: str) -> Any | None:
        if self._onnx_loaded.get(key):
            return self.onnx_sessions.get(key)
        self._onnx_loaded[key] = True
        path = self.model_dir / "dl" / f"{key}.onnx"
        if not path.is_file():
            self.onnx_status[key] = "not_connected"
            self.onnx_notes[key] = "ONNX 모델 파일 미연결"
            return None
        try:
            if self._ort is None:
                import onnxruntime as ort

                self._ort = ort
            session = self._ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            self.onnx_sessions[key] = session
            self.onnx_status[key] = "connected"
            self.onnx_notes[key] = "학습된 ONNX 모델 연결됨 — CPU 추론, 규칙 기반 검출과 별도"
            return session
        except Exception as exc:
            self.onnx_status[key] = "error"
            self.onnx_notes[key] = f"ONNX 모델 로드 실패: {type(exc).__name__}"
            return None

    def _status_snapshot(self) -> dict[str, Any]:
        lr_status = self.lr_runner.status if self.lr_runner is not None else ("not_loaded" if self.lr_path.is_file() else "not_connected")
        lr_version = self.lr_runner.model_version if self.lr_runner is not None else None
        return {
            "active_model": self.active_model,
            "models": {
                "lr": {"status": lr_status, "version": lr_version, "loaded": self._lr_loaded},
                "xgb": {"status": self.xgb_status if self._xgb_loaded else ("not_loaded" if (self.model_dir / "xgb_imu_v1.json").is_file() else "not_connected"), "version": self.xgb_version if self._xgb_loaded else None, "loaded": self._xgb_loaded},
                "cnn1d": {"status": self.onnx_status.get("cnn1d", "not_connected") if self._onnx_loaded.get("cnn1d") else ("not_loaded" if (self.model_dir / "dl" / "cnn1d.onnx").is_file() else "not_connected"), "version": MODEL_VERSIONS["cnn1d"] if self.onnx_status.get("cnn1d") == "connected" else None, "loaded": bool(self._onnx_loaded.get("cnn1d"))},
                "cnn_lstm": {"status": self.onnx_status.get("cnn_lstm", "not_connected") if self._onnx_loaded.get("cnn_lstm") else ("not_loaded" if (self.model_dir / "dl" / "cnn_lstm.onnx").is_file() else "not_connected"), "version": MODEL_VERSIONS["cnn_lstm"] if self.onnx_status.get("cnn_lstm") == "connected" else None, "loaded": bool(self._onnx_loaded.get("cnn_lstm"))},
            },
        }

    def status_summary(self) -> dict[str, Any]:
        return self._status_snapshot()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._xgb_client is not None:
            self._xgb_client.close()

    def _common_gate(self, context: dict[str, Any] | None) -> tuple[str, str] | None:
        if not isinstance(context, dict):
            return "context_missing", "착용·측정·연결 상태가 확인되지 않아 판정 보류"
        if context.get("wear_state") != "worn":
            return "wear_not_confirmed", "미착용 또는 착용 미확인으로 판정 보류"
        if context.get("measurement_active") is not True:
            return "measurement_stopped", "측정 중단으로 판정 보류"
        if context.get("connection_status") != "connected":
            return "connection_not_connected", "기기 연결 끊김·지연으로 판정 보류"
        if context.get("both_feet_valid") is not True:
            reason = context.get("sensor_missing_reason") or "sensor_missing"
            return str(reason), "양쪽 발 유효 데이터가 2초 이상 확보되지 않아 판정 보류"
        calibration = context.get("calibration")
        if isinstance(calibration, dict) and calibration.get("required") is True and calibration.get("status") != "calibrated":
            return "calibration_required", "실제 센서 보정이 완료되지 않아 판정 보류"
        units = context.get("sensor_units")
        if not isinstance(units, dict) or units.get("accel") != IMU_ACCEL_UNIT or units.get("gyro") != IMU_GYRO_UNIT or units.get("accel_includes_gravity") is not IMU_ACCEL_INCLUDES_GRAVITY:
            return "unit_mismatch", "입력 센서 단위가 모델 계약(m/s², rad/s, 중력 포함)과 달라 추론 중단"
        if context.get("sample_rate_hz") != IMU_TARGET_FS_HZ or context.get("window_samples") != IMU_WINDOW_SAMPLES:
            return "feature_contract_mismatch", "샘플링 주파수·윈도우 크기가 모델 계약과 달라 추론 중단"
        return None

    def _predict_lr(self, features: dict[str, Any] | None, context: dict[str, Any]) -> dict[str, Any]:
        runner = self._ensure_lr()
        base = _base_result("lr", runner.status, runner.reason, runner.model_version)
        if runner.status != "connected" or runner.contract_version != IMU_CONTRACT_VERSION:
            base["note"] = runner.reason
            return base
        base["contract_version"] = runner.contract_version
        gate = self._common_gate(context)
        if gate:
            return _hold_result("lr", base, gate[0], gate[1])
        if not isinstance(features, dict) or features.get("valid") is not True or not isinstance(features.get("values"), dict):
            return _hold_result("lr", base, "feature_contract_mismatch", "IMU 특징 입력 계약이 맞지 않아 추론 중단")
        started = time.perf_counter()
        result = runner.predict_imu(features, context=context)
        elapsed = (time.perf_counter() - started) * 1000.0
        output = dict(base)
        output.update(
            {
                "status": result.get("status", runner.status),
                "enabled": result.get("enabled", True),
                "used": result.get("used", False),
                "prediction_status": result.get("prediction_status", "not_run"),
                "hold_reason": result.get("hold_reason"),
                "label": result.get("label"),
                "label_ko": result.get("label_ko"),
                "probabilities": result.get("probabilities"),
                "inference_ms": elapsed,
                "note": result.get("note", runner.reason),
                "feature_sample_count": features.get("sample_count"),
            }
        )
        if output["prediction_status"] == "hold" and output["label"] is None:
            output["label_ko"] = None
        return output

    def _predict_xgb(self, features: dict[str, Any] | None, context: dict[str, Any]) -> dict[str, Any]:
        self._ensure_xgb()
        if self._xgb_client is None:
            base = _base_result("xgb", self.xgb_status, self.xgb_note, None)
            base["contract_version"] = "imu-features-v1"
            return base
        version = self.xgb_version
        if self.xgb_status == "configured":
            base = _base_result("xgb", "connected", "XGBoost 작업자 프로세스 준비됨", version)
        else:
            base = _base_result("xgb", self.xgb_status, self.xgb_note, version if self.xgb_status == "connected" else None)
        base["contract_version"] = "imu-features-v1"
        gate = self._common_gate(context)
        if gate:
            return _hold_result("xgb", base, gate[0], gate[1])
        if not isinstance(features, dict) or features.get("valid") is not True or not isinstance(features.get("values"), dict):
            return _hold_result("xgb", base, "feature_contract_mismatch", "IMU 특징 입력 계약이 맞지 않아 추론 중단")
        if features.get("sample_rate_hz") != IMU_TARGET_FS_HZ or features.get("window_samples") != IMU_WINDOW_SAMPLES:
            return _hold_result("xgb", base, "feature_contract_mismatch", "샘플링 주파수·윈도우 크기가 모델 계약과 달라 추론 중단")
        units = features.get("units")
        if not isinstance(units, dict) or units.get("accel") != IMU_ACCEL_UNIT or units.get("gyro") != IMU_GYRO_UNIT or units.get("accel_includes_gravity") is not IMU_ACCEL_INCLUDES_GRAVITY:
            return _hold_result("xgb", base, "unit_mismatch", "특징의 센서 단위가 모델 계약과 달라 추론 중단")
        values = features["values"]
        try:
            vector = [float(values[name]) for name in self.xgb_features]
        except (KeyError, TypeError, ValueError):
            return _hold_result("xgb", base, "feature_contract_mismatch", "필요한 특징이 없어 추론 보류")
        if not all(math.isfinite(v) for v in vector):
            return _hold_result("xgb", base, "feature_contract_mismatch", "특징에 비유한값이 있어 추론 보류")
        started = time.perf_counter()
        try:
            p_standing, p_walking = self._xgb_client.predict(vector)
        except Exception as exc:
            self.xgb_status = "error"
            self.xgb_note = f"XGBoost 작업자 추론 실패: {type(exc).__name__}"
            base.update({"status": "error", "enabled": False, "note": self.xgb_note})
            return _hold_result("xgb", base, "inference_error", self.xgb_note)
        elapsed = (time.perf_counter() - started) * 1000.0
        self.xgb_status = "connected"
        self.xgb_note = "XGBoost 작업자 프로세스 추론 완료"
        probabilities = {"standing": round(p_standing, 4), "walking": round(p_walking, 4)}
        confidence = max(p_standing, p_walking)
        if confidence < THRESHOLD:
            return _hold_result("xgb", base, "low_confidence", f"분류 신뢰도 부족({confidence:.3f} < {THRESHOLD:.2f})으로 판정 보류", probabilities, elapsed)
        label = "walking" if p_walking >= 0.5 else "standing"
        output = dict(base)
        output.update({"status": "connected", "enabled": True, "used": True, "prediction_status": "predicted", "hold_reason": None, "label": label, "label_ko": _display_label(label), "probabilities": probabilities, "inference_ms": elapsed, "note": "XGBoost 작업자 프로세스(격리) 추론 완료"})
        return output

    def _predict_onnx(self, key: str, raw_window: np.ndarray | None, context: dict[str, Any]) -> dict[str, Any]:
        session = self._ensure_onnx(key)
        status = self.onnx_status.get(key, "not_connected")
        version = MODEL_VERSIONS[key] if status == "connected" else None
        base = _base_result(key, status, self.onnx_notes.get(key, "ONNX 모델 미연결"), version)
        base["contract_version"] = "dl-imu-v1"
        if status != "connected" or session is None:
            return base
        gate = self._common_gate(context)
        if gate:
            return _hold_result(key, base, gate[0], gate[1])
        if raw_window is None or not isinstance(raw_window, np.ndarray) or raw_window.shape != (12, IMU_WINDOW_SAMPLES) or not np.isfinite(raw_window).all():
            return _hold_result(key, base, "sensor_missing", "양발 12채널 2초 원시 시계열이 확보되지 않아 판정 보류")
        try:
            started = time.perf_counter()
            logits = session.run(None, {"input": raw_window[None, :, :].astype(np.float32)})[0][0]
            elapsed = (time.perf_counter() - started) * 1000.0
        except Exception as exc:
            return _hold_result(key, base, "inference_error", f"ONNX 추론 실패: {type(exc).__name__}")
        probs = _softmax(np.asarray(logits, dtype=np.float64))
        p_walking = float(probs[1])
        p_standing = float(probs[0])
        probabilities = {"standing": round(p_standing, 4), "walking": round(p_walking, 4)}
        confidence = max(p_walking, p_standing)
        if confidence < THRESHOLD:
            return _hold_result(key, base, "low_confidence", f"분류 신뢰도 부족({confidence:.3f} < {THRESHOLD:.2f})으로 판정 보류", probabilities, elapsed)
        label = "walking" if p_walking >= 0.5 else "standing"
        output = dict(base)
        output.update({"used": True, "prediction_status": "predicted", "hold_reason": None, "label": label, "label_ko": _display_label(label), "probabilities": probabilities, "inference_ms": elapsed, "note": f"{MODEL_LABELS.get(key, key)} ONNX CPU 추론 완료"})
        return output

    def predict_all(self, features: dict[str, Any] | None, raw_window: np.ndarray | None, context: dict[str, Any]) -> dict[str, Any]:
        self._ensure_lr()
        self._ensure_xgb()
        self._ensure_onnx("cnn1d")
        self._ensure_onnx("cnn_lstm")
        models = {
            "lr": self._predict_lr(features, context),
            "xgb": self._predict_xgb(features, context),
            "cnn1d": self._predict_onnx("cnn1d", raw_window, context),
            "cnn_lstm": self._predict_onnx("cnn_lstm", raw_window, context),
        }
        active = models.get(self.active_model) or next(iter(models.values()))
        return {
            "models": models,
            "active_model": self.active_model,
            "active_result": dict(active),
            "active_model_label": MODEL_LABELS.get(self.active_model, self.active_model),
        }

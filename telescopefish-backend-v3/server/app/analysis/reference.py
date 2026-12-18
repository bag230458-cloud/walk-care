"""Reference-only bridge to the existing CNN-LSTM models (never a score/RAG authority)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[4]
MODEL_ROOT = Path(os.environ.get("V3_LEGACY_MODEL_DIR") or (REPO_ROOT / "ml"))
DUAL_MODEL = MODEL_ROOT / "models" / "dl" / "cnn_lstm.onnx"
RIGHT_MODEL = MODEL_ROOT / "experiments" / "right_foot" / "models" / "right_cnn_lstm.onnx"
WORKER = Path(__file__).resolve().with_name("model_worker.py")
CONFIDENCE_THRESHOLD = 0.70
SAMPLE_HZ = 50
WINDOW_SAMPLES = 100
SAMPLE_INTERVAL_MS = 1000.0 / SAMPLE_HZ
MAX_GAP_MS = 30.0
SYNC_TOLERANCE_MS = 40.0
ACCEL_LSB_PER_G = 4096.0
GYRO_LSB_PER_DPS = 65.5
GRAVITY = 9.80665
_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()


def _worker_python() -> Path:
    configured = os.environ.get("V3_REFERENCE_MODEL_PYTHON")
    if configured:
        return Path(configured)
    candidate = REPO_ROOT / ".venv" / "bin" / "python"
    return candidate if candidate.is_file() else Path(sys.executable)


def _reference_window(rows: list[dict[str, Any]]) -> tuple[np.ndarray | None, str | None, list[int] | None]:
    if len(rows) < WINDOW_SAMPLES:
        return None, f"insufficient_samples_{len(rows)}_of_{WINDOW_SAMPLES}", None
    window = rows[-WINDOW_SAMPLES:]
    timestamps = [int(row["t_ms"]) for row in window]
    for previous, current in zip(timestamps, timestamps[1:]):
        delta = current - previous
        if delta <= 0 or delta > MAX_GAP_MS:
            return None, "noncontiguous_or_gapped_window", None
    span = timestamps[-1] - timestamps[0]
    if abs(span - (WINDOW_SAMPLES - 1) * SAMPLE_INTERVAL_MS) > 40:
        return None, "window_timing_contract_mismatch", None
    values: list[list[float]] = []
    for row in window:
        raw = [row.get(name) for name in ("ax", "ay", "az", "gx", "gy", "gz")]
        if any(value is None for value in raw):
            return None, "imu_missing_in_window", None
        try:
            ax, ay, az, gx, gy, gz = [float(value) for value in raw]
        except (TypeError, ValueError):
            return None, "imu_nonfinite_in_window", None
        if not all(math.isfinite(v) for v in (ax, ay, az, gx, gy, gz)):
            return None, "imu_nonfinite_in_window", None
        values.append([
            ax / ACCEL_LSB_PER_G * GRAVITY,
            ay / ACCEL_LSB_PER_G * GRAVITY,
            az / ACCEL_LSB_PER_G * GRAVITY,
            gx / GYRO_LSB_PER_DPS * math.pi / 180.0,
            gy / GYRO_LSB_PER_DPS * math.pi / 180.0,
            gz / GYRO_LSB_PER_DPS * math.pi / 180.0,
        ])
    return np.asarray(values, dtype=np.float32).T, None, timestamps


def _run_worker(model_path: Path, kind: str, array: np.ndarray) -> dict[str, Any]:
    python_path = _worker_python()
    if not python_path.is_file():
        return {"error": "reference_python_unavailable"}
    if not model_path.is_file():
        return {"error": "reference_model_unavailable"}
    payload = {"model": str(model_path), "kind": kind, "input": array.tolist()}
    try:
        proc = subprocess.run(
            [str(python_path), str(WORKER)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=8.0,
            cwd=str(REPO_ROOT),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"error": "reference_worker_failed"}
    if proc.returncode != 0:
        try:
            data = json.loads(proc.stdout)
            return {"error": str(data.get("error") or "reference_inference_failed")}
        except Exception:
            return {"error": "reference_inference_failed"}
    try:
        data = json.loads(proc.stdout)
        probs = data["probabilities"]
        return {"probabilities": {
            "standing": float(probs["standing"]),
            "walking": float(probs["walking"]),
        }, "confidence": float(data["confidence"])}
    except Exception:
        return {"error": "reference_worker_bad_response"}


def _base(status: str, model_name: str | None, reason: str | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "model": model_name,
        "reference_only": True,
        "validated_for_recommendation": False,
        "rag_eligible": False,
        "reason": reason,
        "label": None,
        "label_ko": None,
        "probabilities": None,
        "confidence": None,
        "note": "기존 CNN-LSTM을 현재 50Hz 원시값에 참고용으로 적용한 결과이며, 실측 슬리퍼 정답·현장 검증·복지 추천/RAG 근거가 아니다.",
    }


def availability() -> dict[str, Any]:
    return {
        "dual_model_present": DUAL_MODEL.is_file(),
        "right_model_present": RIGHT_MODEL.is_file(),
        "worker_python": str(_worker_python()),
        "worker_python_exists": _worker_python().is_file(),
        "onnxruntime_visible_in_server_python": importlib.util.find_spec("onnxruntime") is not None,
        "note": "reference worker는 onnxruntime이 있는 별도 Python(기본 .venv)에서 실행한다. 서버 프로세스에 없으면 참고 추론은 unavailable로 표시된다.",
    }


def reference_analysis(elder_id: int, source: str) -> dict[str, Any]:
    if source not in ("slipper", "replay"):
        return _base("unavailable", None, "source_has_no_sensor_stream")
    try:
        from app.ingest import service as ingest_service

        recent = ingest_service.recent_raw(elder_id, source, 10)
    except Exception:
        return _base("unavailable", None, "recent_buffer_unavailable")
    left_array, left_reason, left_ts = _reference_window(recent.get("L") or [])
    right_array, right_reason, right_ts = _reference_window(recent.get("R") or [])
    kind: str | None = None
    model_path: Path | None = None
    model_name: str | None = None
    if left_array is not None and right_array is not None:
        sync_ok = left_ts is not None and right_ts is not None and all(
            abs(a - b) <= SYNC_TOLERANCE_MS for a, b in zip(left_ts, right_ts)
        )
        if sync_ok:
            kind, model_path = "dual", DUAL_MODEL
            model_name = "legacy_dual_foot_cnn_lstm_12ch"
            array = np.concatenate([left_array, right_array], axis=0)
        elif right_array is not None:
            kind, model_path = "right", RIGHT_MODEL
            model_name = "legacy_right_foot_cnn_lstm_6ch"
            array = right_array
        else:
            return _base("unavailable", None, "left_right_window_not_synchronized")
    elif right_array is not None:
        kind, model_path = "right", RIGHT_MODEL
        model_name = "legacy_right_foot_cnn_lstm_6ch"
        array = right_array
    elif left_array is not None:
        return _base("unavailable", "legacy_left_single_foot_unsupported", "left_only_no_legacy_single_foot_model")
    else:
        reasons = ", ".join(
            part for part in (
                f"left:{left_reason}" if left_reason else None,
                f"right:{right_reason}" if right_reason else None,
            ) if part
        )
        return _base("unavailable", None, reasons or "insufficient_2s_window")
    assert kind is not None and model_path is not None and model_name is not None and array is not None
    if not _worker_python().is_file() or not model_path.is_file():
        return _base("unavailable", model_name, "reference_runtime_or_model_unavailable")
    digest = hashlib.sha256(array.astype(np.float32).tobytes()).hexdigest()
    cache_key = (kind, digest)
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
    if cached is not None:
        return cached
    raw_result = _run_worker(model_path, kind, array)
    if "error" in raw_result:
        result = _base("unavailable", model_name, raw_result["error"])
    else:
        probabilities = raw_result["probabilities"]
        confidence = float(raw_result["confidence"])
        label = "walking" if probabilities["walking"] >= 0.5 else "standing"
        if confidence < CONFIDENCE_THRESHOLD:
            result = _base("hold", model_name, "low_confidence")
            result["probabilities"] = probabilities
            result["confidence"] = confidence
        else:
            result = _base("reference_only", model_name)
            result["probabilities"] = probabilities
            result["confidence"] = confidence
            result["label"] = label
            result["label_ko"] = "걷기" if label == "walking" else "서 있기"
        result["input_contract"] = {
            "sample_rate_hz": SAMPLE_HZ,
            "window_samples": WINDOW_SAMPLES,
            "window_seconds": 2.0,
            "channels": "left_accel_xyz+gyro_xyz+right_accel_xyz+gyro_xyz" if kind == "dual" else "right_accel_xyz+gyro_xyz",
            "units": {"accel": "m/s^2 (gravity included)", "gyro": "rad/s"},
            "conversion": "accel=raw/4096*9.80665; gyro=raw/65.5*pi/180; raw MPU-6050 LSB preserved",
            "source_training": "SIMUL public dataset (not field-validated on this slipper)",
        }
    with _CACHE_LOCK:
        if len(_CACHE) >= 128:
            _CACHE.clear()
        _CACHE[cache_key] = result
    return result

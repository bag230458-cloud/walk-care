"""field_eval 고정 설정과 경로 상수."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

FIELD_EVAL_DIR = Path(__file__).resolve().parent
RIGHT_FOOT_DIR = FIELD_EVAL_DIR.parent
PROJECT_ROOT = FIELD_EVAL_DIR.parents[3]
FROZEN_CONFIG_PATH = FIELD_EVAL_DIR / "frozen_eval_config.json"
THRESHOLD = 0.70
TARGET_FS_HZ = 50.0
SAMPLE_INTERVAL_MS = 20.0
WINDOW_SAMPLES = 100
WINDOW_SPAN_MS = 1980.0
WINDOW_COVERAGE_MS = 2000.0
WINDOW_STEP_MS = 1000.0
JITTER_TOLERANCE_MS = 8.0
ACCEL_LSB_PER_G = 4096.0
GYRO_LSB_PER_DPS = 65.5
GRAVITY_M_S2 = 9.80665
RADIANS_PER_DEGREE = 3.141592653589793 / 180.0
PRIMARY_MODELS = ("right_6ch_cnn_lstm", "right_2ch_mag_cnn_lstm")
COMPARISON_MODEL = "right_1d_cnn"
ALL_MODELS = PRIMARY_MODELS + (COMPARISON_MODEL,)
LABELS = ("standing", "walking")
ROLE_BY_MODEL = {
    "right_6ch_cnn_lstm": "primary",
    "right_2ch_mag_cnn_lstm": "primary",
    "right_1d_cnn": "comparison_only_reversal_check",
}
MODEL_DISPLAY = {
    "right_6ch_cnn_lstm": "오른발 6채널 CNN-LSTM",
    "right_2ch_mag_cnn_lstm": "오른발 2채널 magnitude CNN-LSTM",
    "right_1d_cnn": "오른발 1D-CNN (역전 확인용, 선택 아님)",
}

DEFAULT_WINDOW = {
    "target_fs_hz": TARGET_FS_HZ,
    "sample_interval_ms": SAMPLE_INTERVAL_MS,
    "samples": WINDOW_SAMPLES,
    "window_span_ms": WINDOW_SPAN_MS,
    "window_coverage_ms": WINDOW_COVERAGE_MS,
    "step_ms": WINDOW_STEP_MS,
    "jitter_tolerance_ms": JITTER_TOLERANCE_MS,
    "coverage_convention": "window coverage is [grid_start_ms, grid_start_ms+2000ms); samples at grid_start_ms + k*20ms for k=0..99; last sample at +1980ms",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_frozen_config() -> dict[str, Any]:
    return json.loads(FROZEN_CONFIG_PATH.read_text(encoding="utf-8"))


def verify_frozen_artifacts() -> dict[str, Any]:
    """frozen_eval_config.json에 기록된 모델·정규화 파일 해시를 확인한다."""
    cfg = load_frozen_config()
    results: dict[str, Any] = {"config_path": str(FROZEN_CONFIG_PATH), "config_sha256": sha256_file(FROZEN_CONFIG_PATH), "artifacts": {}, "all_match": True}
    for item in cfg.get("artifacts", []):
        p = RIGHT_FOOT_DIR / item["path"]
        actual = sha256_file(p) if p.exists() else None
        ok = bool(actual and actual == item["sha256"])
        results["artifacts"][item["key"]] = {"path": item["path"], "expected_sha256": item["sha256"], "actual_sha256": actual, "match": ok}
        if not ok:
            results["all_match"] = False
    return results

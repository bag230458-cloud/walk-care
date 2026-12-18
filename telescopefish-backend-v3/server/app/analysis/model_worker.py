"""Reference-only ONNX CNN-LSTM worker (run with an interpreter that has onnxruntime+numpy)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np


def _softmax(values: np.ndarray) -> np.ndarray:
    shifted = values - values.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
        model_path = Path(payload["model"])
        kind = payload["kind"]
        array = np.asarray(payload["input"], dtype=np.float32)
        expected_channels = 12 if kind == "dual" else 6
        if array.shape != (expected_channels, 100):
            raise ValueError(f"input shape mismatch: {array.shape}")
        if not model_path.is_file():
            raise FileNotFoundError(model_path.name)
        import onnxruntime as ort

        session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        logits = session.run(None, {"input": array[None, :, :]})[0][0]
        probabilities = _softmax(np.asarray(logits, dtype=np.float64))
        standing = float(probabilities[0])
        walking = float(probabilities[1])
        sys.stdout.write(json.dumps({
            "probabilities": {"standing": round(standing, 6), "walking": round(walking, 6)},
            "confidence": round(max(standing, walking), 6),
        }, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001 - worker reports class only to parent
        sys.stdout.write(json.dumps({"error": f"{type(exc).__name__}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

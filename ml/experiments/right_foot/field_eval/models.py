"""저장된 오른발 모델 로더·추론 (재학습·모델 선정·임계값 변경 없음)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import nn

from .config import (
    ALL_MODELS, COMPARISON_MODEL, PRIMARY_MODELS, PROJECT_ROOT, RIGHT_FOOT_DIR, THRESHOLD,
)

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ml.experiments.right_foot.right_models import build_right_model  # noqa: E402


class MagCNNLSTM(nn.Module):
    """기존 analysis/train_magnitude_model.py의 MagCNNLSTM과 동일 구조(가중치 로드 전용)."""

    def __init__(self, mean: list[float], std: list[float], num_classes: int = 2, dropout: float = 0.2):
        super().__init__()
        self.register_buffer("input_mean", torch.tensor(mean, dtype=torch.float32).view(1, 2, 1))
        self.register_buffer("input_std", torch.tensor(std, dtype=torch.float32).view(1, 2, 1))
        self.conv = nn.Sequential(
            nn.Conv1d(2, 32, kernel_size=5, padding=2, bias=False),
            nn.BatchNorm1d(32), nn.ReLU(), nn.MaxPool1d(2), nn.Dropout(dropout),
            nn.Conv1d(32, 64, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm1d(64), nn.ReLU(), nn.MaxPool1d(2), nn.Dropout(dropout),
        )
        self.lstm = nn.LSTM(input_size=64, hidden_size=32, num_layers=1, batch_first=True)
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(32, num_classes))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = (x - self.input_mean) / self.input_std
        x = self.conv(x).permute(0, 2, 1)
        out, _ = self.lstm(x)
        return self.head(out[:, -1, :])


MODEL_PATHS = {
    "right_6ch_cnn_lstm": RIGHT_FOOT_DIR / "models" / "right_cnn_lstm_best.pt",
    "right_1d_cnn": RIGHT_FOOT_DIR / "models" / "right_cnn1d_best.pt",
    "right_2ch_mag_cnn_lstm": RIGHT_FOOT_DIR / "analysis" / "models" / "right_mag_cnn_lstm_best.pt",
}


def mag_windows(windows6: np.ndarray) -> np.ndarray:
    """(N,6,100) 물리 단위 창 -> (N,2,100) [accel_magnitude, gyro_magnitude]."""
    w = np.asarray(windows6, dtype=np.float32)
    if w.ndim != 3 or w.shape[1] != 6:
        raise ValueError(f"magnitude 변환에는 (N,6,100) 입력이 필요합니다. 실제 shape={w.shape}")
    acc = np.linalg.norm(w[:, 0:3, :], axis=1)
    gyro = np.linalg.norm(w[:, 3:6, :], axis=1)
    return np.stack([acc, gyro], axis=1).astype(np.float32)


def softmax(logits: np.ndarray) -> np.ndarray:
    z = logits.astype(np.float64) - logits.astype(np.float64).max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def batch_predict(model: nn.Module, x: np.ndarray, batch_size: int = 128) -> np.ndarray:
    model.eval()
    if len(x) == 0:
        return np.zeros((0, 2), dtype=np.float64)
    outs = []
    with torch.no_grad():
        for start in range(0, len(x), batch_size):
            xb = torch.from_numpy(np.asarray(x[start : start + batch_size], dtype=np.float32))
            outs.append(model(xb).cpu().numpy())
    return softmax(np.concatenate(outs, axis=0))


def load_frozen_models() -> dict[str, Any]:
    """세 저장 모델을 CPU로 로드한다. 정규화 통계는 체크포인트에 저장된 train 통계를 그대로 사용한다."""
    ck6 = torch.load(MODEL_PATHS["right_6ch_cnn_lstm"], map_location="cpu", weights_only=False)
    if list(ck6.get("classes", [])) != ["standing", "walking"]:
        raise RuntimeError(f"6ch CNN-LSTM 클래스 순서가 예상과 다릅니다: {ck6.get('classes')}")
    cfg6 = ck6.get("model_config", {})
    if int(cfg6.get("input_channels", 0)) != 6 or int(cfg6.get("input_length", 0)) != 100:
        raise RuntimeError(f"6ch CNN-LSTM 입력 계약 불일치: {cfg6}")
    m6 = build_right_model("cnn_lstm", ck6["normalization"], dropout=float(cfg6.get("dropout", 0.2)))
    m6.load_state_dict(ck6["state_dict"]); m6.eval()

    ck1 = torch.load(MODEL_PATHS["right_1d_cnn"], map_location="cpu", weights_only=False)
    if list(ck1.get("classes", [])) != ["standing", "walking"]:
        raise RuntimeError(f"1D-CNN 클래스 순서가 예상과 다릅니다: {ck1.get('classes')}")
    cfg1 = ck1.get("model_config", {})
    if int(cfg1.get("input_channels", 0)) != 6 or int(cfg1.get("input_length", 0)) != 100:
        raise RuntimeError(f"1D-CNN 입력 계약 불일치: {cfg1}")
    m1 = build_right_model("cnn1d", ck1["normalization"], dropout=float(cfg1.get("dropout", 0.2)))
    m1.load_state_dict(ck1["state_dict"]); m1.eval()

    ckm = torch.load(MODEL_PATHS["right_2ch_mag_cnn_lstm"], map_location="cpu", weights_only=False)
    if list(ckm.get("classes", [])) != ["standing", "walking"]:
        raise RuntimeError(f"magnitude CNN-LSTM 클래스 순서가 예상과 다릅니다: {ckm.get('classes')}")
    cfm = ckm.get("model_config", {})
    if int(cfm.get("input_channels", 0)) != 2 or int(cfm.get("input_length", 0)) != 100:
        raise RuntimeError(f"magnitude CNN-LSTM 입력 계약 불일치: {cfm}")
    normm = ckm["normalization"]
    if len(normm["mean"]) != 2 or len(normm["std"]) != 2:
        raise RuntimeError("magnitude CNN-LSTM 정규화 통계가 2채널이 아닙니다.")
    mm = MagCNNLSTM(normm["mean"], normm["std"], dropout=float(cfm.get("dropout", 0.2)))
    mm.load_state_dict(ckm["state_dict"]); mm.eval()
    return {
        "models": {"right_6ch_cnn_lstm": m6, "right_2ch_mag_cnn_lstm": mm, "right_1d_cnn": m1},
        "normalization": {"right_6ch_cnn_lstm": ck6["normalization"], "right_2ch_mag_cnn_lstm": normm, "right_1d_cnn": ck1["normalization"]},
    }


def probabilities_for_all_models(models: dict[str, nn.Module], windows6: np.ndarray) -> dict[str, np.ndarray]:
    w6 = np.asarray(windows6, dtype=np.float32)
    if w6.ndim != 3 or w6.shape[1:] != (6, 100):
        raise ValueError(f"입력 창 shape는 (N,6,100)이어야 합니다: {w6.shape}")
    probs: dict[str, np.ndarray] = {}
    for key in ALL_MODELS:
        x = mag_windows(w6) if key == "right_2ch_mag_cnn_lstm" else w6
        probs[key] = batch_predict(models[key], x)
    return probs


def decision_records(probs: np.ndarray, threshold: float = THRESHOLD) -> list[dict[str, Any]]:
    """확률 (N,2) [standing, walking] -> 0.70 보류 규칙과 argmax를 분리한 레코드."""
    out = []
    for p in probs:
        ps, pw = float(p[0]), float(p[1])
        conf = max(ps, pw)
        argmax = "walking" if pw >= ps else "standing"
        hold = conf < threshold
        out.append({
            "prob_standing": ps, "prob_walking": pw, "argmax_label": argmax, "confidence": conf,
            "prediction_status": "hold" if hold else "predicted",
            "label": None if hold else argmax,
            "hold_reason": "low_confidence" if hold else None,
        })
    return out

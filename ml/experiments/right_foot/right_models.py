from __future__ import annotations

from typing import Any

import numpy as np
import torch
from torch import nn

RIGHT_CHANNELS = ("right_accel_x", "right_accel_y", "right_accel_z", "right_gyro_x", "right_gyro_y", "right_gyro_z")
INPUT_CHANNELS = 6
INPUT_LENGTH = 100


class RightConv1DNet(nn.Module):
    def __init__(self, mean: list[float], std: list[float], num_classes: int = 2, dropout: float = 0.2):
        super().__init__()
        self.register_buffer("input_mean", torch.tensor(mean, dtype=torch.float32).view(1, INPUT_CHANNELS, 1))
        self.register_buffer("input_std", torch.tensor(std, dtype=torch.float32).view(1, INPUT_CHANNELS, 1))
        self.features = nn.Sequential(
            nn.Conv1d(INPUT_CHANNELS, 64, kernel_size=5, padding=2, bias=False),
            nn.BatchNorm1d(64), nn.ReLU(), nn.MaxPool1d(2), nn.Dropout(dropout),
            nn.Conv1d(64, 128, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm1d(128), nn.ReLU(), nn.MaxPool1d(2), nn.Dropout(dropout + 0.05),
            nn.Conv1d(128, 128, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm1d(128), nn.ReLU(), nn.AdaptiveAvgPool1d(1), nn.Dropout(0.3),
        )
        self.classifier = nn.Linear(128, num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = (x - self.input_mean) / self.input_std
        return self.classifier(self.features(x).squeeze(-1))


class RightCNNLSTM(nn.Module):
    def __init__(self, mean: list[float], std: list[float], num_classes: int = 2, dropout: float = 0.2):
        super().__init__()
        self.register_buffer("input_mean", torch.tensor(mean, dtype=torch.float32).view(1, INPUT_CHANNELS, 1))
        self.register_buffer("input_std", torch.tensor(std, dtype=torch.float32).view(1, INPUT_CHANNELS, 1))
        self.conv = nn.Sequential(
            nn.Conv1d(INPUT_CHANNELS, 64, kernel_size=5, padding=2, bias=False),
            nn.BatchNorm1d(64), nn.ReLU(), nn.MaxPool1d(2), nn.Dropout(dropout),
            nn.Conv1d(64, 128, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm1d(128), nn.ReLU(), nn.MaxPool1d(2), nn.Dropout(dropout),
        )
        self.lstm = nn.LSTM(input_size=128, hidden_size=64, num_layers=1, batch_first=True)
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(64, num_classes))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = (x - self.input_mean) / self.input_std
        x = self.conv(x).permute(0, 2, 1)
        output, _ = self.lstm(x)
        return self.head(output[:, -1, :])


def build_right_model(name: str, normalization: dict[str, Any], dropout: float = 0.2) -> nn.Module:
    mean = normalization["mean"]
    std = normalization["std"]
    if len(mean) != INPUT_CHANNELS or len(std) != INPUT_CHANNELS:
        raise ValueError("오른발 모델 정규화 통계는 6채널이어야 합니다.")
    if name == "cnn1d":
        return RightConv1DNet(mean, std, dropout=dropout)
    if name == "cnn_lstm":
        return RightCNNLSTM(mean, std, dropout=dropout)
    raise ValueError(f"알 수 없는 오른발 DL 모델: {name}")


def normalization_from_windows(train_windows: np.ndarray) -> dict[str, Any]:
    arr = np.asarray(train_windows, dtype=np.float64)
    mean = arr.mean(axis=(0, 2)).astype(float).tolist()
    std = arr.std(axis=(0, 2)).astype(float).tolist()
    std = [float(v if v > 1e-12 else 1.0) for v in std]
    return {"mean": mean, "std": std, "fit_on": "train_right_windows_only", "channels": list(RIGHT_CHANNELS)}

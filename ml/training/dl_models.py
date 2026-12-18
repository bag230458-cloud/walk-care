from __future__ import annotations

from typing import Any

import torch
from torch import nn

INPUT_CHANNELS = 12
INPUT_LENGTH = 100
MODEL_NAMES = ("cnn1d", "cnn_lstm")


class Conv1DNet(nn.Module):
    def __init__(self, mean: list[float], std: list[float], num_classes: int = 2, dropout: float = 0.2):
        super().__init__()
        mean_tensor = torch.tensor(mean, dtype=torch.float32).view(1, INPUT_CHANNELS, 1)
        std_tensor = torch.tensor(std, dtype=torch.float32).view(1, INPUT_CHANNELS, 1)
        self.register_buffer("input_mean", mean_tensor)
        self.register_buffer("input_std", std_tensor)
        self.dropout_p = dropout
        self.features = nn.Sequential(
            nn.Conv1d(INPUT_CHANNELS, 64, kernel_size=5, padding=2, bias=False),
            nn.BatchNorm1d(64),
            nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Dropout(dropout),
            nn.Conv1d(64, 128, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm1d(128),
            nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Dropout(dropout + 0.05),
            nn.Conv1d(128, 128, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm1d(128),
            nn.ReLU(),
            nn.AdaptiveAvgPool1d(1),
            nn.Dropout(0.3),
        )
        self.classifier = nn.Linear(128, num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = (x - self.input_mean) / self.input_std
        x = self.features(x).squeeze(-1)
        return self.classifier(x)


class CNNLSTM(nn.Module):
    def __init__(self, mean: list[float], std: list[float], num_classes: int = 2, dropout: float = 0.2):
        super().__init__()
        mean_tensor = torch.tensor(mean, dtype=torch.float32).view(1, INPUT_CHANNELS, 1)
        std_tensor = torch.tensor(std, dtype=torch.float32).view(1, INPUT_CHANNELS, 1)
        self.register_buffer("input_mean", mean_tensor)
        self.register_buffer("input_std", std_tensor)
        self.dropout_p = dropout
        self.conv = nn.Sequential(
            nn.Conv1d(INPUT_CHANNELS, 64, kernel_size=5, padding=2, bias=False),
            nn.BatchNorm1d(64),
            nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Dropout(dropout),
            nn.Conv1d(64, 128, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm1d(128),
            nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Dropout(dropout),
        )
        self.lstm = nn.LSTM(input_size=128, hidden_size=64, num_layers=1, batch_first=True)
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(64, num_classes))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = (x - self.input_mean) / self.input_std
        x = self.conv(x)
        x = x.permute(0, 2, 1)
        output, _ = self.lstm(x)
        last = output[:, -1, :]
        return self.head(last)


def build_model(name: str, normalization: dict[str, Any], dropout: float = 0.2) -> nn.Module:
    mean = normalization["mean"]
    std = normalization["std"]
    if len(mean) != INPUT_CHANNELS or len(std) != INPUT_CHANNELS:
        raise ValueError("정규화 통계는 12채널이어야 합니다.")
    if name == "cnn1d":
        return Conv1DNet(mean, std, dropout=dropout)
    if name == "cnn_lstm":
        return CNNLSTM(mean, std, dropout=dropout)
    raise ValueError(f"알 수 없는 DL 모델: {name}")


def count_parameters(model: nn.Module) -> int:
    return int(sum(p.numel() for p in model.parameters() if p.requires_grad))

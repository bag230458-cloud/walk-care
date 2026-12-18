"""좌표 회전에 불변인 오른발 2채널(가속도·각속도 크기) 경량 비교 모델 학습 및 실제 파일 민감도."""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.experiments.right_foot.run_actual_inference import predict_dl, predictions_to_records
from ml.training.metrics_utils import LABELS, metrics_from_predictions

EXP = ROOT / "ml" / "experiments" / "right_foot"
AN = EXP / "analysis"
OUT = AN / "outputs"
MODELS = AN / "models"
DATA = AN / "data"
for d in (OUT, MODELS, DATA):
    d.mkdir(parents=True, exist_ok=True)
THRESHOLD = 0.70


class MagCNNLSTM(nn.Module):
    def __init__(self, mean, std, num_classes=2, dropout=0.2):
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

    def forward(self, x):
        x = (x - self.input_mean) / self.input_std
        x = self.conv(x).permute(0, 2, 1)
        out, _ = self.lstm(x)
        return self.head(out[:, -1, :])


def mag_windows(windows: np.ndarray) -> np.ndarray:
    acc = np.linalg.norm(windows[:, 0:3, :], axis=1)
    gyro = np.linalg.norm(windows[:, 3:6, :], axis=1)
    return np.stack([acc, gyro], axis=1).astype(np.float32)


def softmax(logits):
    z = logits - logits.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def set_seed(seed=42):
    random.seed(seed); np.random.seed(seed); torch.manual_seed(seed)


def eval_metrics(y, logits):
    probs = softmax(logits)
    pred = logits.argmax(axis=1)
    conf = probs.max(axis=1)
    covered = conf >= THRESHOLD
    out = {
        "raw_argmax": metrics_from_predictions(y, pred),
        "threshold_070": {
            "hold_count": int((~covered).sum()),
            "hold_rate": float((~covered).mean()),
            "covered_metrics": metrics_from_predictions(y[covered], probs[covered].argmax(axis=1)) if covered.any() else None,
        },
    }
    return out, probs


def main() -> int:
    set_seed(42)
    train_x = np.load(EXP / "data" / "right_train_windows.npy")
    train_y = np.load(EXP / "data" / "right_train_labels.npy")
    val_x = np.load(EXP / "data" / "right_validation_windows.npy")
    val_y = np.load(EXP / "data" / "right_validation_labels.npy")
    test_x = np.load(EXP / "data" / "right_test_windows.npy")
    test_y = np.load(EXP / "data" / "right_test_labels.npy")
    train_m, val_m, test_m = mag_windows(train_x), mag_windows(val_x), mag_windows(test_x)
    for n, a in (("train", train_m), ("validation", val_m), ("test", test_m)):
        np.save(DATA / f"mag_{n}_windows.npy", a)
    np.save(DATA / "mag_train_labels.npy", train_y); np.save(DATA / "mag_validation_labels.npy", val_y); np.save(DATA / "mag_test_labels.npy", test_y)
    mean = train_m.mean(axis=(0, 2)).astype(float).tolist()
    std = train_m.std(axis=(0, 2)).astype(float).tolist()
    std = [v if v > 1e-12 else 1.0 for v in std]
    normalization = {"mean": mean, "std": std, "fit_on": "train_right_magnitude_windows_only", "channels": ["accel_magnitude_m_s2", "gyro_magnitude_rad_s"]}
    (DATA / "mag_dataset_metadata.json").write_text(json.dumps({"input_shape": ["N", 2, 100], "channels": normalization["channels"], "normalization": normalization, "split_preserved": "same SIMUL participant split as right_foot", "actual_data_used_for_training": False}, ensure_ascii=False, indent=2), encoding="utf-8")
    device = torch.device("cpu")
    model = MagCNNLSTM(mean, std, dropout=0.2).to(device)
    train_ds = TensorDataset(torch.from_numpy(train_m), torch.from_numpy(train_y)); val_ds = TensorDataset(torch.from_numpy(val_m), torch.from_numpy(val_y))
    gen = torch.Generator(); gen.manual_seed(42)
    train_loader = DataLoader(train_ds, batch_size=128, shuffle=True, generator=gen)
    val_loader = DataLoader(val_ds, batch_size=128, shuffle=False)
    counts = np.bincount(train_y, minlength=2).astype(np.float64)
    weights = len(train_y) / (2.0 * np.maximum(counts, 1.0))
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(weights, dtype=torch.float32))
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, mode="max", factor=0.5, patience=2, min_lr=1e-6)
    best_f1 = -1.0; best_loss = float("inf"); best_epoch = 0; best_state = None; history = []; started = time.time()
    for epoch in range(1, 31):
        model.train(); tr_loss = 0.0; n = 0
        for xb, yb in train_loader:
            xb, yb = xb.to(device), yb.to(device)
            opt.zero_grad(set_to_none=True); logits = model(xb); loss = criterion(logits, yb); loss.backward(); torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0); opt.step()
            tr_loss += float(loss.item()) * len(xb); n += len(xb)
        model.eval(); val_logits = []; val_true = []; val_loss = 0.0; vn = 0
        with torch.no_grad():
            for xb, yb in val_loader:
                xb, yb = xb.to(device), yb.to(device); logits = model(xb); loss = criterion(logits, yb); val_loss += float(loss.item()) * len(xb); vn += len(xb); val_logits.append(logits.cpu().numpy()); val_true.append(yb.cpu().numpy())
        val_logits = np.concatenate(val_logits); val_true = np.concatenate(val_true)
        val_f1 = metrics_from_predictions(val_true, val_logits.argmax(axis=1))["macro_f1"]
        val_loss /= max(1, vn); sched.step(val_f1)
        improved = val_f1 > best_f1 + 1e-12 or (abs(val_f1 - best_f1) <= 1e-12 and val_loss < best_loss)
        if improved:
            best_f1, best_loss, best_epoch = val_f1, val_loss, epoch
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        history.append({"epoch": epoch, "train_loss": tr_loss / n, "val_loss": val_loss, "val_macro_f1": val_f1, "improved": improved})
        if epoch - best_epoch >= 7:
            break
    model.load_state_dict(best_state); model.eval()

    def logits_for(x):
        outs = []
        with torch.no_grad():
            for i in range(0, len(x), 256):
                outs.append(model(torch.from_numpy(x[i : i + 256])).numpy())
        return np.concatenate(outs, axis=0)

    val_metrics, val_probs = eval_metrics(val_y, logits_for(val_m))
    test_metrics, test_probs = eval_metrics(test_y, logits_for(test_m))
    checkpoint = {"model_name": "right_mag_cnn_lstm", "normalization": normalization, "model_config": {"input_channels": 2, "input_length": 100, "dropout": 0.2, "architecture": "lightweight CNN-LSTM (32/64 filters, hidden 32)"}, "classes": list(LABELS), "state_dict": best_state, "best_epoch": best_epoch, "best_val_metrics": val_metrics, "history": history}
    torch.save(checkpoint, MODELS / "right_mag_cnn_lstm_best.pt")
    torch.save(best_state, MODELS / "right_mag_cnn_lstm_state_dict.pt")
    simul_metrics = {"model": "right_mag_cnn_lstm", "input": "2ch magnitudes [accel_magnitude, gyro_magnitude]", "validation": val_metrics, "test": test_metrics, "best_epoch": best_epoch, "parameters": int(sum(p.numel() for p in model.parameters() if p.requires_grad)), "normalization": normalization, "history": history, "actual_data_used_for_training_or_selection": False}
    (OUT / "magnitude_model_simul_metrics.json").write_text(json.dumps(simul_metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    # 실제 파일 2채널 민감도: 방향(회전) 불변, bias/scale 후보만 별도 비교(적용 안 함)
    actual = np.load(EXP / "outputs" / "actual_processed.npz")
    raw_windows = actual["windows_raw"]
    bc_windows = actual["windows_bias_corrected"]
    pred_orig = pd.read_csv(EXP / "outputs" / "actual_predictions_right_models.csv")
    metas = []
    for _, r in pred_orig[(pred_orig.model_name == "right_cnn_lstm") & (pred_orig.input_variant == "raw")].sort_values("window_index").iterrows():
        metas.append({"window_index": int(r["window_index"]), "start_sec": float(r["start_sec"]), "end_sec": float(r["end_sec"]), "grid_start_ms": float(r["grid_start_ms"]), "grid_end_ms": float(r["grid_end_ms"]), "actual_first_ms": float(r["actual_first_ms"]), "actual_last_ms": float(r["actual_last_ms"]), "max_abs_jitter_ms": float(r["max_abs_jitter_ms"])})
    dist = json.loads((OUT / "simul_vs_actual_distribution.json").read_text(encoding="utf-8"))
    gravity_ratio = float(dist["comparison"]["gravity_norm_ratio_actual_over_simul"])  # actual/simul
    scale_to_simul = 1.0 / gravity_ratio if gravity_ratio > 0 else 1.0
    candidate_specs = {
        "mag_raw": {"variant": "raw", "accel_scale": 1.0, "code": "원본 크기(accel_mag, gyro_mag)"},
        "mag_gyro_bias_corrected": {"variant": "bias_corrected", "accel_scale": 1.0, "code": "자이로 bias만 보정한 크기(accel_mag, |gyro-bias|)"},
        "mag_accel_scale_simul_rest": {"variant": "raw", "accel_scale": scale_to_simul, "code": f"가속도 크기 채널에 SIMUL 서기 수준으로 스케일 {scale_to_simul:.4f}배(탐색용, 적용 안 함)"},
        "mag_bias_plus_accel_scale": {"variant": "bias_corrected", "accel_scale": scale_to_simul, "code": "bias 보정 + 가속도 크기 스케일(탐색용, 적용 안 함)"},
        "mag_accel_scale_0_9": {"variant": "raw", "accel_scale": 0.9, "code": "가속도 크기 ×0.9 탐색용"},
        "mag_accel_scale_1_1": {"variant": "raw", "accel_scale": 1.1, "code": "가속도 크기 ×1.1 탐색용"},
    }
    rows = []; actual_summary = {"applied_to_main_results": False, "note": "2채널 크기 모델은 좌표 회전에 불변이다. 아래 스케일·바이어스 후보는 민감도 탐색용이며 어떤 배율/보정도 최종 결과에 적용하지 않았다. 실측 정답 라벨이 없어 정확도/F1을 계산하지 않는다.", "simul_gravity_ratio_actual_over_simul": gravity_ratio, "accel_scale_to_simul_rest_equivalent": scale_to_simul, "candidates": {}}
    for cname, spec in candidate_specs.items():
        wins = raw_windows if spec["variant"] == "raw" else bc_windows
        mags = mag_windows(wins)
        mags = mags.copy(); mags[:, 0, :] = mags[:, 0, :] * float(spec["accel_scale"])
        probs = softmax(predict_dl(model, mags)) if False else softmax(logits_for(mags))
        recs = predictions_to_records(metas, "right_mag_cnn_lstm", cname, probs)
        rows.extend(recs)
        p = probs[:, 1]; labels = [r["label"] for r in recs]
        actual_summary["candidates"][cname] = {"description": spec["code"], "input_variant": spec["variant"], "accel_scale": float(spec["accel_scale"]), "predicted_windows": sum(1 for x in labels if x is not None), "hold_windows": sum(1 for x in labels if x is None), "hold_rate": sum(1 for x in labels if x is None) / len(labels), "label_counts": {k: sum(1 for x in labels if x == k) for k in ("walking", "standing", None)}, "prob_walking_min": float(p.min()), "prob_walking_median": float(np.median(p)), "prob_walking_max": float(p.max()), "argmax_counts_before_threshold": {"walking": int((p >= 0.5).sum()), "standing": int((p < 0.5).sum())}}
    pd.DataFrame(rows).to_csv(OUT / "actual_magnitude_model_predictions.csv", index=False)
    (OUT / "actual_magnitude_model_summary.json").write_text(json.dumps(actual_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"simul": {"val": val_metrics["raw_argmax"]["macro_f1"], "test": test_metrics["raw_argmax"]["macro_f1"]}, "actual": {k: v["label_counts"] for k, v in actual_summary["candidates"].items()}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

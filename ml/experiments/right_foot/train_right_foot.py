"""오른발 6채널 전용 모델(CNN-LSTM/1D-CNN/Logistic Regression) 학습·SIMUL 평가.

기존 양발 모델·서비스·학습 산출물은 수정하지 않는다. 실측 CSV는 이 스크립트에서 사용하지 않는다.
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_CANDIDATE_FEATURES, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from ml.experiments.right_foot.right_models import INPUT_CHANNELS, INPUT_LENGTH, RIGHT_CHANNELS, build_right_model, normalization_from_windows
from ml.training.metrics_utils import INT_TO_LABEL, LABELS, metrics_from_predictions

EXP = ROOT / "ml" / "experiments" / "right_foot"
DL_DIR = ROOT / "ml" / "data" / "processed" / "dl"
SPLIT_JSON = ROOT / "ml" / "data" / "processed" / "split.json"
OUT_DATA = EXP / "data"
OUT_MODELS = EXP / "models"
OUT = EXP / "outputs"
THRESHOLD = 0.70
RIGHT_FEATURES = [
    name for name in IMU_CANDIDATE_FEATURES
    if ("_right" in name or name.endswith("_right_hz")) and not name.startswith("lr_") and name != "peak_rate_total_hz"
]


def set_seed(seed: int = 42) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def choose_device() -> torch.device:
    if torch.cuda.is_available():
        return torch.device("cuda")
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def load_right_split(name: str):
    windows = np.load(DL_DIR / f"{name}_windows.npy")[:, 6:12, :].astype(np.float32)
    labels = np.load(DL_DIR / f"{name}_labels.npy").astype(np.int64)
    return windows, labels


def extract_right_features(windows: np.ndarray, batch_log_every: int = 1000) -> np.ndarray:
    out = np.empty((len(windows), len(RIGHT_FEATURES)), dtype=np.float32)
    for i, window in enumerate(windows):
        ra = window[0:3].T
        rg = window[3:6].T
        extracted = extract_imu_features(ra, rg, ra, rg, sample_rate_hz=IMU_TARGET_FS_HZ, window_samples=IMU_WINDOW_SAMPLES)
        if not extracted["valid"]:
            raise RuntimeError(f"right feature extraction failed at {i}: {extracted['reasons']}")
        out[i] = [float(extracted["values"][name]) for name in RIGHT_FEATURES]
        if batch_log_every and (i + 1) % batch_log_every == 0:
            print(f"features {i + 1}/{len(windows)}", flush=True)
    return out


def softmax_np(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=1, keepdims=True)


def metrics_with_threshold(y_true: np.ndarray, probs: np.ndarray, threshold: float = THRESHOLD) -> dict:
    conf = np.max(probs, axis=1)
    covered = conf >= threshold
    out = {"threshold": threshold, "hold_count": int((~covered).sum()), "hold_rate": float((~covered).mean()), "covered": int(covered.sum())}
    if covered.any():
        pred = probs[covered].argmax(axis=1)
        out["covered_metrics"] = metrics_from_predictions(y_true[covered], pred)
    else:
        out["covered_metrics"] = None
    return out


def eval_epoch(model: nn.Module, loader: DataLoader, criterion: nn.Module, device: torch.device):
    model.eval()
    losses, preds, trues = [], [], []
    with torch.no_grad():
        for xb, yb in loader:
            xb, yb = xb.to(device), yb.to(device)
            logits = model(xb)
            losses.append(float(criterion(logits, yb).item()) * len(xb))
            preds.append(logits.argmax(dim=1).cpu().numpy())
            trues.append(yb.cpu().numpy())
    return sum(losses) / max(1, len(loader.dataset)), np.concatenate(trues), np.concatenate(preds)


def train_epoch(model, loader, criterion, optimizer, device):
    model.train()
    losses, preds, trues = [], [], []
    for xb, yb in loader:
        xb, yb = xb.to(device), yb.to(device)
        optimizer.zero_grad(set_to_none=True)
        logits = model(xb)
        loss = criterion(logits, yb)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        losses.append(float(loss.item()) * len(xb))
        preds.append(logits.detach().argmax(dim=1).cpu().numpy())
        trues.append(yb.cpu().numpy())
    return sum(losses) / max(1, len(loader.dataset)), np.concatenate(trues), np.concatenate(preds)


def predict_logits(model, x: np.ndarray, device: torch.device, batch_size: int = 256) -> np.ndarray:
    model.eval()
    out = []
    with torch.no_grad():
        for start in range(0, len(x), batch_size):
            xb = torch.from_numpy(x[start : start + batch_size].astype(np.float32)).to(device)
            out.append(model(xb).cpu().numpy())
    return np.concatenate(out, axis=0)


def main() -> int:
    set_seed(42)
    OUT_DATA.mkdir(parents=True, exist_ok=True)
    OUT_MODELS.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    split = json.loads(SPLIT_JSON.read_text(encoding="utf-8"))
    train_x, train_y = load_right_split("train")
    val_x, val_y = load_right_split("validation")
    test_x, test_y = load_right_split("test")
    for name, arr in (("train", train_x), ("validation", val_x), ("test", test_x)):
        np.save(OUT_DATA / f"right_{name}_windows.npy", arr)
        print("saved", name, arr.shape)
    np.save(OUT_DATA / "right_train_labels.npy", train_y)
    np.save(OUT_DATA / "right_validation_labels.npy", val_y)
    np.save(OUT_DATA / "right_test_labels.npy", test_y)
    normalization = normalization_from_windows(train_x)
    metadata = {
        "experiment": "right_foot_only_v1",
        "input_shape": ["N", 6, 100],
        "channels": list(RIGHT_CHANNELS),
        "channel_units": {"accel": "m/s^2", "gyro": "rad/s", "accel_includes_gravity": True},
        "window_samples": 100,
        "window_seconds": 2.0,
        "step_samples": 50,
        "target_fs_hz": 50,
        "source": "SIMUL existing processed windows right-foot channels 6:12 (same participant split)",
        "split": split,
        "normalization": normalization,
        "counts": {
            "train": {"total": int(len(train_y)), "standing": int((train_y == 0).sum()), "walking": int((train_y == 1).sum())},
            "validation": {"total": int(len(val_y)), "standing": int((val_y == 0).sum()), "walking": int((val_y == 1).sum())},
            "test": {"total": int(len(test_y)), "standing": int((test_y == 0).sum()), "walking": int((test_y == 1).sum())},
        },
        "note": "Actual Arduino CSV is held out from training/model selection; models are trained on SIMUL train participants only.",
    }
    (OUT_DATA / "right_dataset_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    device = choose_device()
    print("device", device, "right features", len(RIGHT_FEATURES), flush=True)

    summary = {"experiment": "right_foot_only_v1", "input_shape": ["N", 6, 100], "channels": list(RIGHT_CHANNELS), "split": split, "normalization": normalization, "threshold": THRESHOLD, "models": {}}

    # Logistic Regression (right-foot-only features)
    started = time.time()
    X_train_lr = extract_right_features(train_x)
    X_val_lr = extract_right_features(val_x)
    X_test_lr = extract_right_features(test_x)
    lr_pipeline = Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(alpha=1.0, max_iter=3000, solver="lbfgs", random_state=42))])
    lr_pipeline.fit(X_train_lr, train_y)
    val_probs = lr_pipeline.predict_proba(X_val_lr)
    test_probs = lr_pipeline.predict_proba(X_test_lr)
    lr_metrics = {
        "name": "right_lr",
        "family": "linear_features",
        "model_version": "simul-right-imu-lr-v1.0.0",
        "feature_count": len(RIGHT_FEATURES),
        "features": RIGHT_FEATURES,
        "validation": metrics_from_predictions(val_y, val_probs.argmax(axis=1)),
        "test": metrics_from_predictions(test_y, test_probs.argmax(axis=1)),
        "validation_threshold_070": metrics_with_threshold(val_y, val_probs),
        "test_threshold_070": metrics_with_threshold(test_y, test_probs),
        "fit_time_sec": time.time() - started,
        "parameters": len(RIGHT_FEATURES) + 1,
    }
    scaler = lr_pipeline.named_steps["scaler"]
    lr = lr_pipeline.named_steps["lr"]
    lr_payload = {
        "contract_version": "right-foot-imu-v1",
        "model_version": "simul-right-imu-lr-v1.0.0",
        "model_type": "logistic_regression",
        "classes": list(LABELS),
        "feature_names": RIGHT_FEATURES,
        "scaler": {"type": "standard_scaler", "mean": [float(v) for v in scaler.mean_], "scale": [float(v) for v in scaler.scale_]},
        "coefficients": [[float(v) for v in lr.coef_[0]]],
        "intercepts": [float(v) for v in lr.intercept_],
        "confidence_threshold": THRESHOLD,
        "input": {"sample_rate_hz": 50, "window_samples": 100, "window_seconds": 2.0, "channels": list(RIGHT_CHANNELS), "units": "m/s^2, rad/s, gravity included"},
    }
    (OUT_MODELS / "right_lr.json").write_text(json.dumps(lr_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    joblib.dump(lr_pipeline, OUT_MODELS / "right_lr.joblib")
    summary["models"]["right_lr"] = lr_metrics
    (OUT / "right_model_metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("right_lr", lr_metrics["validation"]["macro_f1"], lr_metrics["test"]["macro_f1"], flush=True)

    # Deep learning models
    normalization_tuple = normalization
    for model_name in ("cnn_lstm", "cnn1d"):
        set_seed(42)
        print("train", model_name, flush=True)
        train_ds = TensorDataset(torch.from_numpy(train_x), torch.from_numpy(train_y))
        val_ds = TensorDataset(torch.from_numpy(val_x), torch.from_numpy(val_y))
        gen = torch.Generator(); gen.manual_seed(42)
        train_loader = DataLoader(train_ds, batch_size=128, shuffle=True, generator=gen, num_workers=0)
        val_loader = DataLoader(val_ds, batch_size=128, shuffle=False, num_workers=0)
        model = build_right_model(model_name, normalization_tuple, dropout=0.2).to(device)
        class_counts = np.bincount(train_y, minlength=2).astype(np.float64)
        class_weights = len(train_y) / (2.0 * np.maximum(class_counts, 1.0))
        criterion = nn.CrossEntropyLoss(weight=torch.tensor(class_weights, dtype=torch.float32, device=device))
        optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
        scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="max", factor=0.5, patience=2, min_lr=1e-6)
        best_f1 = -1.0; best_loss = float("inf"); best_epoch = 0; best_state = None; history = []; started = time.time()
        for epoch in range(1, 31):
            train_loss, _, _ = train_epoch(model, train_loader, criterion, optimizer, device)
            val_loss, _, _ = eval_epoch(model, val_loader, criterion, device)
            logits = predict_logits(model, val_x, device)
            val_pred = logits.argmax(axis=1)
            val_metrics = metrics_from_predictions(val_y, val_pred)
            scheduler.step(val_metrics["macro_f1"])
            improved = val_metrics["macro_f1"] > best_f1 + 1e-12 or (abs(val_metrics["macro_f1"] - best_f1) <= 1e-12 and val_loss < best_loss)
            if improved:
                best_f1 = val_metrics["macro_f1"]; best_loss = val_loss; best_epoch = epoch
                best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            history.append({"epoch": epoch, "train_loss": train_loss, "val_loss": val_loss, "val_macro_f1": val_metrics["macro_f1"], "val_accuracy": val_metrics["accuracy"], "improved": improved, "lr": float(optimizer.param_groups[0]["lr"])})
            print(model_name, epoch, round(val_metrics["macro_f1"], 6), round(val_metrics["accuracy"], 6), flush=True)
            if epoch - best_epoch >= 7:
                break
        model.load_state_dict(best_state)
        model.eval()
        test_logits = predict_logits(model, test_x, device)
        test_probs = softmax_np(test_logits)
        test_pred = test_logits.argmax(axis=1)
        val_logits = predict_logits(model, val_x, device)
        val_metrics = metrics_from_predictions(val_y, val_logits.argmax(axis=1))
        test_metrics_payload = metrics_from_predictions(test_y, test_pred)
        torch.save(best_state, OUT_MODELS / f"right_{model_name}_state_dict.pt")
        checkpoint = {
            "model_name": model_name,
            "model_config": {"input_channels": INPUT_CHANNELS, "input_length": INPUT_LENGTH, "dropout": 0.2},
            "normalization": normalization_tuple,
            "classes": list(LABELS),
            "best_epoch": best_epoch,
            "best_val_metrics": val_metrics,
            "best_val_loss": best_loss,
            "history": history,
            "state_dict": best_state,
        }
        torch.save(checkpoint, OUT_MODELS / f"right_{model_name}_best.pt")
        # ONNX export optional
        onnx_path = OUT_MODELS / f"right_{model_name}.onnx"
        onnx_info = {"status": "not_attempted"}
        try:
            dummy = torch.zeros((2, INPUT_CHANNELS, INPUT_LENGTH), dtype=torch.float32, device=device)
            torch.onnx.export(model, dummy, str(onnx_path), input_names=["input"], output_names=["logits"], dynamic_axes={"input": {0: "batch"}, "logits": {0: "batch"}}, opset_version=17, dynamo=False)
            onnx_info = {"status": "exported", "path": str(onnx_path.relative_to(ROOT)), "size_bytes": onnx_path.stat().st_size}
        except Exception as exc:
            onnx_info = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        metrics_payload = {
            "name": f"right_{model_name}",
            "family": "deep_learning",
            "model_version": f"simul-right-{model_name.replace('_', '-')}-v1.0.0",
            "validation": val_metrics,
            "test": test_metrics_payload,
            "validation_threshold_070": metrics_with_threshold(val_y, softmax_np(val_logits)),
            "test_threshold_070": metrics_with_threshold(test_y, test_probs),
            "best_epoch": best_epoch,
            "parameters": int(sum(p.numel() for p in model.parameters() if p.requires_grad)),
            "fit_time_sec": time.time() - started,
            "history": history,
            "onnx": onnx_info,
            "checkpoint": str((OUT_MODELS / f"right_{model_name}_best.pt").relative_to(ROOT)),
            "state_dict": str((OUT_MODELS / f"right_{model_name}_state_dict.pt").relative_to(ROOT)),
        }
        summary["models"][f"right_{model_name}"] = metrics_payload
        (OUT / "right_model_metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        np.save(OUT / f"right_{model_name}_test_probs.npy", test_probs)
        print("done", model_name, val_metrics["macro_f1"], test_metrics_payload["macro_f1"], flush=True)
    (OUT / "right_model_metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved", OUT / "right_model_metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

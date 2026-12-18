from __future__ import annotations

import argparse
import csv
import json
import random
import sys
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.dl_models import MODEL_NAMES, build_model, count_parameters
from ml.training.metrics_utils import INT_TO_LABEL, LABELS, LABEL_TO_INT, metrics_from_predictions

DEFAULT_DATA_DIR = ROOT / "ml" / "data" / "processed" / "dl"
DEFAULT_MODEL_DIR = ROOT / "ml" / "models" / "dl"
DEFAULT_EVAL_DIR = ROOT / "ml" / "evaluation" / "dl"


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def select_device(mode: str) -> torch.device:
    if mode == "auto":
        if torch.cuda.is_available():
            return torch.device("cuda")
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return torch.device("mps")
        return torch.device("cpu")
    if mode == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA를 요청했지만 사용할 수 없습니다.")
    if mode == "mps" and not (hasattr(torch.backends, "mps") and torch.backends.mps.is_available()):
        raise RuntimeError("MPS를 요청했지만 사용할 수 없습니다.")
    if mode not in ("cpu", "cuda", "mps"):
        raise ValueError(f"알 수 없는 device: {mode}")
    return torch.device(mode)


def load_split(data_dir: Path, name: str) -> tuple[torch.Tensor, torch.Tensor]:
    windows = np.load(data_dir / f"{name}_windows.npy")
    labels = np.load(data_dir / f"{name}_labels.npy")
    return torch.from_numpy(windows.astype(np.float32)), torch.from_numpy(labels.astype(np.int64))


def evaluate_epoch(model: nn.Module, loader: DataLoader, criterion: nn.Module, device: torch.device) -> tuple[float, np.ndarray, np.ndarray]:
    model.eval()
    losses = []
    total = 0
    preds = []
    trues = []
    with torch.no_grad():
        for xb, yb in loader:
            xb = xb.to(device)
            yb = yb.to(device)
            logits = model(xb)
            loss = criterion(logits, yb)
            losses.append(float(loss.item()) * len(xb))
            total += len(xb)
            pred = logits.argmax(dim=1)
            preds.append(pred.cpu().numpy())
            trues.append(yb.cpu().numpy())
    return sum(losses) / max(1, total), np.concatenate(trues), np.concatenate(preds)


def train_one_epoch(model: nn.Module, loader: DataLoader, criterion: nn.Module, optimizer: torch.optim.Optimizer, device: torch.device, grad_clip: float = 1.0) -> tuple[float, np.ndarray, np.ndarray]:
    model.train()
    losses = []
    total = 0
    preds = []
    trues = []
    for xb, yb in loader:
        xb = xb.to(device)
        yb = yb.to(device)
        optimizer.zero_grad(set_to_none=True)
        logits = model(xb)
        loss = criterion(logits, yb)
        loss.backward()
        if grad_clip > 0:
            torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
        optimizer.step()
        losses.append(float(loss.item()) * len(xb))
        total += len(xb)
        pred = logits.detach().argmax(dim=1)
        preds.append(pred.cpu().numpy())
        trues.append(yb.cpu().numpy())
    return sum(losses) / max(1, total), np.concatenate(trues), np.concatenate(preds)


def save_history(path_json: Path, path_csv: Path, history: list[dict]) -> None:
    path_json.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    if history:
        with path_csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(history[0].keys()))
            writer.writeheader()
            writer.writerows(history)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SIMUL 50Hz 12채널 2초 윈도우로 1D-CNN / CNN-LSTM 학습")
    parser.add_argument("--model", choices=MODEL_NAMES, default="cnn1d")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--patience", type=int, default=7)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--dropout", type=float, default=0.2)
    parser.add_argument("--grad-clip", type=float, default=1.0)
    parser.add_argument("--device", choices=("auto", "cpu", "mps", "cuda"), default="auto")
    parser.add_argument("--resume", default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--model-dir", default=str(DEFAULT_MODEL_DIR))
    parser.add_argument("--eval-dir", default=str(DEFAULT_EVAL_DIR))
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir).resolve()
    model_dir = Path(args.model_dir).resolve()
    eval_dir = Path(args.eval_dir).resolve()
    model_dir.mkdir(parents=True, exist_ok=True)
    eval_dir.mkdir(parents=True, exist_ok=True)
    set_seed(args.seed)
    device = select_device(args.device)
    metadata = json.loads((data_dir / "dl_dataset_metadata.json").read_text(encoding="utf-8"))
    normalization = metadata["normalization"]
    x_train, y_train = load_split(data_dir, "train")
    x_val, y_val = load_split(data_dir, "validation")
    train_ds = TensorDataset(x_train, y_train)
    val_ds = TensorDataset(x_val, y_val)
    generator = torch.Generator()
    generator.manual_seed(args.seed)
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, generator=generator, num_workers=0, pin_memory=device.type == "cuda")
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, num_workers=0, pin_memory=device.type == "cuda")

    model = build_model(args.model, normalization, dropout=args.dropout).to(device)
    class_counts = np.bincount(y_train.numpy(), minlength=2).astype(np.float64)
    class_weights = len(y_train) / (2.0 * np.maximum(class_counts, 1.0))
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(class_weights, dtype=torch.float32, device=device))
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="max", factor=0.5, patience=2, min_lr=1e-6)

    start_epoch = 1
    history: list[dict] = []
    best_val_macro_f1 = -1.0
    best_val_loss = float("inf")
    best_epoch = 0
    best_val_metrics = None
    resumed_from = None
    if args.resume:
        resume_path = Path(args.resume)
        checkpoint = torch.load(resume_path, map_location=device, weights_only=False)
        if checkpoint.get("model_name") != args.model:
            raise RuntimeError(f"체크포인트 모델({checkpoint.get('model_name')})과 요청 모델({args.model})이 다릅니다.")
        model.load_state_dict(checkpoint["state_dict"])
        optimizer.load_state_dict(checkpoint["optimizer_state"])
        scheduler.load_state_dict(checkpoint["scheduler_state"])
        start_epoch = int(checkpoint["epoch"]) + 1
        history = list(checkpoint.get("history", []))
        best_val_macro_f1 = float(checkpoint.get("best_val_macro_f1", -1.0))
        best_val_loss = float(checkpoint.get("best_val_loss", float("inf")))
        best_epoch = int(checkpoint.get("best_epoch", 0))
        best_val_metrics = checkpoint.get("best_val_metrics")
        resumed_from = str(resume_path)

    history_json = eval_dir / f"{args.model}_history.json"
    history_csv = eval_dir / f"{args.model}_history.csv"
    print(json.dumps({"event": "start", "model": args.model, "device": device.type, "parameters": count_parameters(model), "train_windows": len(x_train), "val_windows": len(x_val), "class_weights": class_weights.tolist(), "resumed_from": resumed_from, "start_epoch": start_epoch}, ensure_ascii=False))

    stopped_early = False
    last_completed_epoch = start_epoch - 1
    for epoch in range(start_epoch, args.epochs + 1):
        epoch_started = time.time()
        lr_used = float(optimizer.param_groups[0]["lr"])
        train_loss, train_true, train_pred = train_one_epoch(model, train_loader, criterion, optimizer, device, grad_clip=args.grad_clip)
        val_loss, val_true, val_pred = evaluate_epoch(model, val_loader, criterion, device)
        train_metrics = metrics_from_predictions(train_true, train_pred)
        val_metrics = metrics_from_predictions(val_true, val_pred)
        scheduler.step(val_metrics["macro_f1"])
        next_lr = float(optimizer.param_groups[0]["lr"])
        improved = (val_metrics["macro_f1"] > best_val_macro_f1 + 1e-12) or (abs(val_metrics["macro_f1"] - best_val_macro_f1) <= 1e-12 and val_loss < best_val_loss)
        if improved:
            best_val_macro_f1 = val_metrics["macro_f1"]
            best_val_loss = val_loss
            best_epoch = epoch
            best_val_metrics = val_metrics
        row = {
            "epoch": epoch,
            "train_loss": train_loss,
            "train_accuracy": train_metrics["accuracy"],
            "train_macro_f1": train_metrics["macro_f1"],
            "val_loss": val_loss,
            "val_accuracy": val_metrics["accuracy"],
            "val_balanced_accuracy": val_metrics["balanced_accuracy"],
            "val_macro_f1": val_metrics["macro_f1"],
            "lr": lr_used,
            "next_lr": next_lr,
            "elapsed_sec": round(time.time() - epoch_started, 3),
        }
        history.append(row)
        last_completed_epoch = epoch
        checkpoint = {
            "model_name": args.model,
            "model_config": {"name": args.model, "dropout": args.dropout, "input_channels": 12, "input_length": 100},
            "normalization": normalization,
            "class_names": LABELS,
            "class_weights": class_weights.tolist(),
            "state_dict": model.state_dict(),
            "optimizer_state": optimizer.state_dict(),
            "scheduler_state": scheduler.state_dict(),
            "epoch": epoch,
            "best_epoch": best_epoch,
            "best_val_macro_f1": best_val_macro_f1,
            "best_val_loss": best_val_loss,
            "best_val_metrics": best_val_metrics,
            "history": history,
            "seed": args.seed,
            "lr": args.lr,
            "weight_decay": args.weight_decay,
            "batch_size": args.batch_size,
            "device_type": device.type,
        }
        torch.save(checkpoint, model_dir / f"{args.model}_last.pt")
        if improved:
            torch.save(checkpoint, model_dir / f"{args.model}_best.pt")
            torch.save(model.state_dict(), model_dir / f"{args.model}_best_state_dict.pt")
        save_history(history_json, history_csv, history)
        print(json.dumps({"event": "epoch", "model": args.model, "epoch": epoch, "train_loss": round(train_loss, 5), "val_loss": round(val_loss, 5), "val_accuracy": round(val_metrics["accuracy"], 5), "val_macro_f1": round(val_metrics["macro_f1"], 5), "lr": lr_used, "next_lr": next_lr, "improved": improved}, ensure_ascii=False))
        if epoch - best_epoch >= args.patience:
            stopped_early = True
            break

    summary = {
        "model": args.model,
        "device": device.type,
        "parameters": count_parameters(model),
        "epochs_requested": args.epochs,
        "epochs_completed": last_completed_epoch,
        "best_epoch": best_epoch,
        "best_val_macro_f1": best_val_macro_f1,
        "best_val_loss": best_val_loss,
        "best_val_metrics": best_val_metrics,
        "stopped_early": stopped_early,
        "resumed_from": resumed_from,
        "best_checkpoint": str((model_dir / f"{args.model}_best.pt").relative_to(ROOT)),
        "best_state_dict": str((model_dir / f"{args.model}_best_state_dict.pt").relative_to(ROOT)),
        "last_checkpoint": str((model_dir / f"{args.model}_last.pt").relative_to(ROOT)),
        "history_json": str(history_json.relative_to(ROOT)),
        "history_csv": str(history_csv.relative_to(ROOT)),
    }
    (eval_dir / f"{args.model}_train_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"event": "done", **summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.dl_models import MODEL_NAMES, build_model, count_parameters
from ml.training.metrics_utils import INT_TO_LABEL, LABELS, metrics_from_predictions

DEFAULT_DATA_DIR = ROOT / "ml" / "data" / "processed" / "dl"
DEFAULT_MODEL_DIR = ROOT / "ml" / "models" / "dl"
DEFAULT_EVAL_DIR = ROOT / "ml" / "evaluation" / "dl"


def predict_logits(model: torch.nn.Module, X: np.ndarray, batch_size: int = 256) -> np.ndarray:
    model.eval()
    outputs = []
    with torch.no_grad():
        for start in range(0, len(X), batch_size):
            batch = torch.from_numpy(X[start : start + batch_size].astype(np.float32))
            logits = model(batch)
            outputs.append(logits.cpu().numpy())
    return np.concatenate(outputs, axis=0)


def probabilities_from_logits(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=1, keepdims=True)


def measure_single_latency_ms(model: torch.nn.Module, sample: np.ndarray, repeats: int = 3) -> dict:
    model.eval()
    input_tensor = torch.from_numpy(sample.astype(np.float32))
    with torch.no_grad():
        for _ in range(10):
            model(input_tensor[:1])
        timings = []
        for _ in range(repeats):
            for idx in range(min(100, len(input_tensor))):
                single = input_tensor[idx : idx + 1]
                started = time.perf_counter()
                model(single)
                timings.append((time.perf_counter() - started) * 1000.0)
    arr = np.asarray(timings)
    return {
        "mean_ms": float(arr.mean()),
        "median_ms": float(np.median(arr)),
        "p95_ms": float(np.quantile(arr, 0.95)),
        "samples": int(len(arr)),
    }


def measure_batch_latency_ms(model: torch.nn.Module, X: np.ndarray, repeats: int = 3) -> float:
    model.eval()
    tensor = torch.from_numpy(X.astype(np.float32))
    with torch.no_grad():
        model(tensor[:256])
        started = time.perf_counter()
        for _ in range(repeats):
            for start in range(0, len(tensor), 256):
                model(tensor[start : start + 256])
        elapsed = time.perf_counter() - started
    return float(elapsed / (len(tensor) * repeats) * 1000.0)


def export_onnx_and_verify(model: torch.nn.Module, onnx_path: Path, X_test: np.ndarray, torch_logits: np.ndarray) -> dict:
    result = {
        "onnx_path": str(onnx_path.relative_to(ROOT)),
        "status": "not_attempted",
        "export_error": None,
        "label_match_all": None,
        "label_match_count": None,
        "test_windows": int(len(X_test)),
        "max_abs_logit_diff": None,
        "mean_abs_logit_diff": None,
        "opset": 17,
    }
    try:
        model.eval()
        dummy = torch.zeros((2, 12, 100), dtype=torch.float32)
        torch.onnx.export(
            model,
            dummy,
            str(onnx_path),
            input_names=["input"],
            output_names=["logits"],
            dynamic_axes={"input": {0: "batch"}, "logits": {0: "batch"}},
            opset_version=17,
            dynamo=False,
        )
        import onnx
        import onnxruntime as ort

        onnx_model = onnx.load(str(onnx_path))
        onnx.checker.check_model(onnx_model)
        session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        onnx_outputs = []
        for start in range(0, len(X_test), 256):
            batch = X_test[start : start + 256].astype(np.float32)
            onnx_outputs.append(session.run(None, {"input": batch})[0])
        onnx_logits = np.concatenate(onnx_outputs, axis=0)
        torch_labels = torch_logits.argmax(axis=1)
        onnx_labels = onnx_logits.argmax(axis=1)
        diff = np.abs(onnx_logits - torch_logits)
        result.update(
            {
                "status": "verified",
                "label_match_count": int(np.sum(torch_labels == onnx_labels)),
                "label_match_all": bool(np.array_equal(torch_labels, onnx_labels)),
                "max_abs_logit_diff": float(diff.max()),
                "mean_abs_logit_diff": float(diff.mean()),
                "onnx_size_bytes": int(onnx_path.stat().st_size),
            }
        )
        single_timings = []
        batch_input = X_test[:1].astype(np.float32)
        for _ in range(5):
            session.run(None, {"input": batch_input})
        for idx in range(min(100, len(X_test))):
            started = time.perf_counter()
            session.run(None, {"input": X_test[idx : idx + 1].astype(np.float32)})
            single_timings.append((time.perf_counter() - started) * 1000.0)
        arr = np.asarray(single_timings)
        started = time.perf_counter()
        for start in range(0, len(X_test), 256):
            session.run(None, {"input": X_test[start : start + 256].astype(np.float32)})
        batch_elapsed = time.perf_counter() - started
        result["onnx_cpu_single_window_ms_mean"] = float(arr.mean())
        result["onnx_cpu_single_window_ms_p95"] = float(np.quantile(arr, 0.95))
        result["onnx_cpu_batch_ms_per_window"] = float(batch_elapsed / len(X_test) * 1000.0)
    except Exception as exc:
        result["status"] = "failed"
        result["export_error"] = f"{type(exc).__name__}: {exc}"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DL 모델 테스트 평가·state_dict/ONNX 내보내기·로컬 CPU 추론 속도 측정")
    parser.add_argument("--models", nargs="+", choices=MODEL_NAMES, default=list(MODEL_NAMES))
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--model-dir", default=str(DEFAULT_MODEL_DIR))
    parser.add_argument("--eval-dir", default=str(DEFAULT_EVAL_DIR))
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).resolve()
    model_dir = Path(args.model_dir).resolve()
    eval_dir = Path(args.eval_dir).resolve()
    eval_dir.mkdir(parents=True, exist_ok=True)
    metadata = json.loads((data_dir / "dl_dataset_metadata.json").read_text(encoding="utf-8"))
    X_test = np.load(data_dir / "test_windows.npy")
    y_test = np.load(data_dir / "test_labels.npy")
    meta_test = pd.read_csv(data_dir / "test_meta.csv")
    rows = []
    onnx_results = {}
    for name in args.models:
        checkpoint_path = model_dir / f"{name}_best.pt"
        if not checkpoint_path.is_file():
            raise FileNotFoundError(f"학습된 체크포인트가 없습니다: {checkpoint_path}")
        checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
        model = build_model(name, checkpoint["normalization"], dropout=checkpoint["model_config"].get("dropout", 0.2))
        model.load_state_dict(checkpoint["state_dict"])
        model.eval()
        logits = predict_logits(model, X_test)
        probs = probabilities_from_logits(logits)
        pred = logits.argmax(axis=1)
        test_metrics = metrics_from_predictions(y_test, pred)
        per_participant = {}
        for pid, group in meta_test.groupby("participant_id"):
            idx = group.index.to_numpy()
            per_participant[str(int(pid))] = metrics_from_predictions(y_test[idx], pred[idx])
        state_dict_path = model_dir / f"{name}_state_dict.pt"
        torch.save(model.state_dict(), state_dict_path)
        onnx_path = model_dir / f"{name}.onnx"
        onnx_result = export_onnx_and_verify(model, onnx_path, X_test, logits)
        onnx_results[name] = onnx_result
        single_latency = measure_single_latency_ms(model, X_test, repeats=3)
        batch_latency = measure_batch_latency_ms(model, X_test, repeats=3)
        pred_df = meta_test[["participant_id", "file", "segment_index", "window_index", "label", "start_time_sec", "end_time_sec"]].copy()
        pred_df["true_label_name"] = pred_df["label"]
        pred_df["pred_label_name"] = [INT_TO_LABEL[int(v)] for v in pred]
        pred_df["prob_standing"] = probs[:, 0]
        pred_df["prob_walking"] = probs[:, 1]
        pred_df["correct"] = pred_df["true_label_name"] == pred_df["pred_label_name"]
        pred_df.to_csv(eval_dir / f"{name}_test_predictions.csv", index=False)
        metrics_payload = {
            "model": name,
            "validation": checkpoint.get("best_val_metrics"),
            "best_epoch": checkpoint.get("best_epoch"),
            "test": test_metrics,
            "per_participant_test": per_participant,
            "parameters": count_parameters(model),
            "best_checkpoint": str(checkpoint_path.relative_to(ROOT)),
            "state_dict_path": str(state_dict_path.relative_to(ROOT)),
            "state_dict_size_bytes": int(state_dict_path.stat().st_size),
            "best_checkpoint_size_bytes": int(checkpoint_path.stat().st_size),
            "cpu_single_window_latency": single_latency,
            "cpu_batch_ms_per_window": batch_latency,
            "onnx": onnx_result,
        }
        (eval_dir / f"{name}_metrics.json").write_text(json.dumps(metrics_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        cm = test_metrics["confusion_matrix"]
        rows.append(
            {
                "model": name,
                "family": "deep_learning",
                "parameters": count_parameters(model),
                "val_accuracy": checkpoint.get("best_val_metrics", {}).get("accuracy"),
                "val_balanced_accuracy": checkpoint.get("best_val_metrics", {}).get("balanced_accuracy"),
                "val_macro_f1": checkpoint.get("best_val_metrics", {}).get("macro_f1"),
                "test_accuracy": test_metrics["accuracy"],
                "test_balanced_accuracy": test_metrics["balanced_accuracy"],
                "test_macro_f1": test_metrics["macro_f1"],
                "test_walking_precision": test_metrics["walking_precision"],
                "test_walking_recall": test_metrics["walking_recall"],
                "test_walking_f1": test_metrics["walking_f1"],
                "test_standing_precision": test_metrics["standing_precision"],
                "test_standing_recall": test_metrics["standing_recall"],
                "test_standing_f1": test_metrics["standing_f1"],
                "test_cm_tn": cm["tn"],
                "test_cm_fp": cm["fp"],
                "test_cm_fn": cm["fn"],
                "test_cm_tp": cm["tp"],
                "cpu_single_window_ms_mean": single_latency["mean_ms"],
                "cpu_single_window_ms_p95": single_latency["p95_ms"],
                "cpu_batch_ms_per_window": batch_latency,
                "state_dict_size_bytes": int(state_dict_path.stat().st_size),
                "onnx_size_bytes": onnx_result.get("onnx_size_bytes"),
                "onnx_status": onnx_result["status"],
                "onnx_label_match_all": onnx_result["label_match_all"],
                "onnx_max_abs_logit_diff": onnx_result["max_abs_logit_diff"],
            }
        )
        print(json.dumps({"model": name, "test_macro_f1": test_metrics["macro_f1"], "test_balanced_accuracy": test_metrics["balanced_accuracy"], "test_accuracy": test_metrics["accuracy"], "cm": cm, "cpu_single_ms": single_latency["mean_ms"], "state_dict_bytes": int(state_dict_path.stat().st_size), "onnx": onnx_result}, ensure_ascii=False, indent=2))
    df = pd.DataFrame(rows)
    df.to_csv(eval_dir / "dl_model_comparison.csv", index=False)
    (eval_dir / "dl_model_comparison.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    (eval_dir / "dl_onnx_verification.json").write_text(json.dumps(onnx_results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from xgboost import XGBClassifier

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.ml_model import ModelRunner
from ml.training.metrics_utils import metrics_from_predictions

PROCESSED = ROOT / "ml" / "data" / "processed"
DL = PROCESSED / "dl"
EVAL = ROOT / "ml" / "evaluation"
OUT = ROOT / "ml" / "experiments" / "generalization"
MODELS = ("lr", "xgb", "cnn1d", "cnn_lstm")


def softmax(logits):
    shifted = logits - logits.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=1, keepdims=True)


def load_probs(split):
    meta = json.loads((PROCESSED / "dataset_metadata.json").read_text(encoding="utf-8"))
    feature_names = meta["feature_names"]
    frame = pd.read_csv(PROCESSED / f"{split}_features.csv")
    y = frame["label"].map({"standing": 0, "walking": 1}).to_numpy(dtype=int)
    runner = ModelRunner(str(ROOT / "ml" / "models" / "imu_walking_standing_v1.json"))
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    lr_probs = []
    for _, row in frame.iterrows():
        payload = {
            "contract_version": IMU_CONTRACT_VERSION,
            "valid": True,
            "values": {name: float(row[name]) for name in runner.imu_feature_names},
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "window_seconds": IMU_WINDOW_SECONDS,
            "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
        }
        res = runner.predict_imu(payload, context=context)
        lr_probs.append(res["probabilities"]["walking"] if res["probabilities"] else 0.5)
    lr_probs = np.array(lr_probs, dtype=float)
    X = frame[feature_names].to_numpy(dtype=np.float64)
    xgb = XGBClassifier()
    xgb.load_model(str(ROOT / "ml" / "models" / "xgb_imu_v1.json"))
    xgb_probs = xgb.predict_proba(X)[:, 1]
    windows = np.load(DL / f"{split}_windows.npy").astype(np.float32)
    import onnxruntime as ort
    onnx_probs = {}
    for name, fname in (("cnn1d", "cnn1d.onnx"), ("cnn_lstm", "cnn_lstm.onnx")):
        sess = ort.InferenceSession(str(ROOT / "ml" / "models" / "dl" / fname), providers=["CPUExecutionProvider"])
        outs = []
        for start in range(0, len(windows), 256):
            logits = sess.run(None, {"input": windows[start : start + 256]})[0]
            outs.append(softmax(logits)[:, 1])
        onnx_probs[name] = np.concatenate(outs)
    return y, {"lr": lr_probs, "xgb": xgb_probs, "cnn1d": onnx_probs["cnn1d"], "cnn_lstm": onnx_probs["cnn_lstm"]}


def eval_probs(y, p, threshold=0.70):
    conf = np.maximum(p, 1.0 - p)
    covered = conf >= threshold
    if covered.sum() == 0:
        return {"threshold": threshold, "coverage": 0.0, "hold_rate": 1.0, "accuracy": None, "balanced_accuracy": None, "macro_f1": None}
    yt = y[covered]
    yp = (p[covered] >= 0.5).astype(int)
    m = metrics_from_predictions(yt, yp) if len(np.unique(yt)) == 2 else None
    return {"threshold": threshold, "coverage": float(covered.mean()), "hold_rate": float(1 - covered.mean()), "accuracy": float(np.mean(yt == yp)), "balanced_accuracy": m["balanced_accuracy"] if m else None, "macro_f1": m["macro_f1"] if m else None, "errors_covered": int(np.sum(yt != yp))}


def main() -> None:
    y_val, p_val = load_probs("validation")
    y_test, p_test = load_probs("test")
    single = {}
    for model in MODELS:
        single[model] = {"validation_0_50": eval_probs(y_val, p_val[model], 0.50), "validation_0_70": eval_probs(y_val, p_val[model], 0.70), "test_0_50": eval_probs(y_test, p_test[model], 0.50), "test_0_70": eval_probs(y_test, p_test[model], 0.70)}
    candidates = []
    for weights in itertools.product(range(11), repeat=4):
        if sum(weights) != 10:
            continue
        if sum(1 for w in weights if w > 0) < 2:
            continue
        w = np.array(weights, dtype=float) / 10.0
        pv = sum(w[i] * p_val[m] for i, m in enumerate(MODELS))
        m70 = eval_probs(y_val, pv, 0.70)
        m50 = eval_probs(y_val, pv, 0.50)
        candidates.append({"weights": {m: float(w[i]) for i, m in enumerate(MODELS)}, "validation_0_70": m70, "validation_0_50": m50})
    best = max(candidates, key=lambda c: ((c["validation_0_70"]["macro_f1"] if c["validation_0_70"]["macro_f1"] is not None else -1), c["validation_0_70"]["coverage"], -(sum(1 for v in c["weights"].values() if v > 0))))
    w = best["weights"]
    pv_best = sum(w[m] * p_val[m] for m in MODELS)
    pt_best = sum(w[m] * p_test[m] for m in MODELS)
    best_eval = {"weights": w, "validation_0_70": eval_probs(y_val, pv_best, 0.70), "validation_0_50": eval_probs(y_val, pv_best, 0.50), "test_0_70": eval_probs(y_test, pt_best, 0.70), "test_0_50": eval_probs(y_test, pt_best, 0.50)}
    equal_all = {m: 0.25 for m in MODELS}
    pv_eq = sum(equal_all[m] * p_val[m] for m in MODELS)
    pt_eq = sum(equal_all[m] * p_test[m] for m in MODELS)
    equal_eval = {"weights": equal_all, "validation_0_70": eval_probs(y_val, pv_eq, 0.70), "test_0_70": eval_probs(y_test, pt_eq, 0.70)}
    payload = {
        "method": "검증 데이터(3,697윈도우)에서 4개 모델(LR, XGBoost, 1D-CNN, CNN-LSTM) 확률의 soft voting 가중치를 0.1 단위 grid로 탐색. 테스트는 선택 후 보고만 하며 튜닝에 미사용. 임계값은 0.70과 비교용 0.50만 확인.",
        "single_models": single,
        "best_validation_ensemble": best_eval,
        "equal_weight_all4": equal_eval,
        "note": "검증 Macro F1이 단일 최고(CNN-LSTM/LR 0.999594)와 동률이거나 개선이 미미하면 앙상블을 최종 적용하지 않음.",
    }
    (OUT / "ensemble_validation.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"single": {m: {"val70": single[m]["validation_0_70"], "test70": single[m]["test_0_70"]} for m in MODELS}, "best_ensemble": best_eval, "equal_all": equal_eval}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

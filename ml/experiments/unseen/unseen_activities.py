from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_ACCEL_INCLUDES_GRAVITY, IMU_ACCEL_UNIT, IMU_CONTRACT_VERSION, IMU_GYRO_UNIT, IMU_TARGET_FS_HZ, IMU_WINDOW_SAMPLES, IMU_WINDOW_SECONDS
from app.imu_features import extract_imu_features
from app.imu_preprocess import preprocess_imu_stream
from app.ml_model import ModelRunner

RAW_DATA = ROOT / "ml" / "data" / "raw" / "SIMUL-dataset-master" / "data" / "by-person"
PROCESSED = ROOT / "ml" / "data" / "processed"
OUT = ROOT / "ml" / "experiments" / "unseen"
MODEL = ROOT / "ml" / "models" / "imu_walking_standing_v1.json"
LABELS = {2: "stairs_up", 3: "stairs_down", 4: "elevator_up", 5: "elevator_down"}
USECOLS = [
    "Timestamp", "Activity",
    "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1",
    "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2",
]


def contiguous_runs(activity):
    runs = []
    start = 0
    for idx in range(1, len(activity) + 1):
        if idx == len(activity) or activity[idx] != activity[start]:
            runs.append((start, idx, int(activity[start])))
            start = idx
    return runs


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    split = json.loads((PROCESSED / "split.json").read_text(encoding="utf-8"))
    test_participants = set(split["test_participants"])
    runner = ModelRunner(str(MODEL))
    features = runner.imu_feature_names
    context = {"wear_state": "worn", "measurement_active": True, "connection_status": "connected", "both_feet_valid": True}
    rows = []
    for csv_path in sorted(RAW_DATA.glob("*/*.csv"), key=lambda p: (int(p.parent.name), p.name)):
        pid = int(csv_path.parent.name)
        df = pd.read_csv(csv_path, usecols=USECOLS, skipinitialspace=True)
        act = df["Activity"].to_numpy(dtype=int)
        cols = {
            "accel_left": ["AccelX_1", "AccelY_1", "AccelZ_1"],
            "gyro_left": ["GyroX_1", "GyroY_1", "GyroZ_1"],
            "accel_right": ["AccelX_2", "AccelY_2", "AccelZ_2"],
            "gyro_right": ["GyroX_2", "GyroY_2", "GyroZ_2"],
        }
        arrays = {k: df[v].to_numpy(dtype=float) for k, v in cols.items()}
        for s, e, code in contiguous_runs(act):
            if code not in LABELS:
                continue
            if e - s < 160:
                continue
            try:
                la, lg = preprocess_imu_stream(arrays["accel_left"][s:e], arrays["gyro_left"][s:e])
                ra, rg = preprocess_imu_stream(arrays["accel_right"][s:e], arrays["gyro_right"][s:e])
            except ValueError:
                continue
            for w_start in range(0, len(la) - 100 + 1, 50):
                extracted = extract_imu_features(la[w_start : w_start + 100], lg[w_start : w_start + 100], ra[w_start : w_start + 100], rg[w_start : w_start + 100])
                if not extracted["valid"]:
                    continue
                payload = {
                    "contract_version": IMU_CONTRACT_VERSION,
                    "valid": True,
                    "values": {name: float(extracted["values"][name]) for name in features},
                    "sample_rate_hz": IMU_TARGET_FS_HZ,
                    "window_samples": 100,
                    "window_seconds": 2.0,
                    "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
                }
                result = runner.predict_imu(payload, context=context)
                rows.append({"participant_id": pid, "is_test_participant": pid in test_participants, "file": csv_path.name, "activity": LABELS[code], "label_code": code, "prediction_status": result["prediction_status"], "hold_reason": result["hold_reason"], "predicted_label": result["label"], "prob_standing": None if result["probabilities"] is None else result["probabilities"]["standing"], "prob_walking": None if result["probabilities"] is None else result["probabilities"]["walking"], "confidence": None if result["probabilities"] is None else max(result["probabilities"].values())})
    df_out = pd.DataFrame(rows)
    df_out.to_csv(OUT / "unseen_activity_predictions.csv", index=False)
    def summarize_subset(subset: pd.DataFrame) -> dict:
        summary = {}
        for activity in LABELS.values():
            sub = subset[subset["activity"] == activity] if len(subset) else pd.DataFrame()
            if len(sub) == 0:
                summary[activity] = {"windows": 0, "participants": [], "note": "2초 이상 연속 구간이 없어 미확인"}
                continue
            probs = sub["prob_walking"].dropna()
            classified = sub[sub["predicted_label"].notna()]
            summary[activity] = {
                "windows": int(len(sub)),
                "participants": sorted(int(x) for x in sub["participant_id"].unique()),
                "held_count": int((sub["prediction_status"] == "hold").sum()),
                "hold_rate": float((sub["prediction_status"] == "hold").mean()),
                "predicted_walking_count": int((classified["predicted_label"] == "walking").sum()),
                "predicted_standing_count": int((classified["predicted_label"] == "standing").sum()),
                "predicted_walking_rate_among_classified": float((classified["predicted_label"] == "walking").mean()) if len(classified) else None,
                "mean_prob_walking": float(probs.mean()) if len(probs) else None,
                "median_prob_walking": float(probs.median()) if len(probs) else None,
                "p90_prob_walking": float(probs.quantile(0.9)) if len(probs) else None,
                "high_confidence_ge_0_9_rate": float((classified["confidence"] >= 0.9).mean()) if len(classified) else None,
                "high_confidence_ge_0_95_rate": float((classified["confidence"] >= 0.95).mean()) if len(classified) else None,
                "note": "미학습 행동이므로 걷기/서 있기 정답 라벨로 정확도를 계산하지 않음",
            }
        return summary
    summary = summarize_subset(df_out[df_out["is_test_participant"]])
    all_summary = summarize_subset(df_out)
    payload = {"method": "원본 SIMUL 테스트 참여자(5명)와 전체 32명의 계단·엘리베이터 구간을 동일 50Hz 2초 윈도우로 추론. 모델은 걷기/서 있기만 학습했고 신뢰도 0.70 미만은 보류. 엘리베이터는 테스트 참여자에 2초 이상 연속 구간이 없어 전체 참여자 보조 분석을 함께 기록.", "test_participants_summary": summary, "all_participants_summary": all_summary, "test_participant_windows": int(df_out["is_test_participant"].sum()), "all_participant_windows": int(len(df_out))}
    (OUT / "unseen_activity_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

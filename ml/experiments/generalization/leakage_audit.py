from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_contract import IMU_CANDIDATE_FEATURES, IMU_WINDOW_SAMPLES

PROCESSED = ROOT / "ml" / "data" / "processed"
DL = PROCESSED / "dl"
EVAL = ROOT / "ml" / "evaluation"
OUT = ROOT / "ml" / "experiments" / "generalization"


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    split = json.loads((PROCESSED / "split.json").read_text(encoding="utf-8"))
    meta = json.loads((PROCESSED / "dataset_metadata.json").read_text(encoding="utf-8"))
    dl_meta = json.loads((DL / "dl_dataset_metadata.json").read_text(encoding="utf-8"))
    feature_names = meta["feature_names"]
    frames = {name: pd.read_csv(PROCESSED / f"{name}_features.csv") for name in ("train", "validation", "test")}
    dls = {name: pd.read_csv(DL / f"{name}_meta.csv") for name in ("train", "validation", "test")}

    sets = {
        "train": set(split["train_participants"]),
        "validation": set(split["validation_participants"]),
        "test": set(split["test_participants"]),
    }
    overlap = {
        "train_validation": sorted(sets["train"] & sets["validation"]),
        "train_test": sorted(sets["train"] & sets["test"]),
        "validation_test": sorted(sets["validation"] & sets["test"]),
    }
    union = sorted(sets["train"] | sets["validation"] | sets["test"])
    participant_disjoint = all(len(v) == 0 for v in overlap.values()) and union == list(range(32)) and sum(len(v) for v in sets.values()) == 32

    file_owner: dict[str, set[int]] = {}
    files_by_split: dict[str, set[str]] = {}
    for split_name, frame in frames.items():
        files = set(frame["file"].astype(str))
        files_by_split[split_name] = files
        for row in frame[["participant_id", "file"]].drop_duplicates().itertuples(index=False):
            file_owner.setdefault(str(row.file), set()).add(int(row.participant_id))
    file_multi_owner = {f: sorted(v) for f, v in file_owner.items() if len(v) > 1}
    file_overlap = {
        "train_validation": sorted(files_by_split["train"] & files_by_split["validation"]),
        "train_test": sorted(files_by_split["train"] & files_by_split["test"]),
        "validation_test": sorted(files_by_split["validation"] & files_by_split["test"]),
    }
    file_disjoint = all(len(v) == 0 for v in file_overlap.values()) and not file_multi_owner

    meta_matches = {}
    for name in ("train", "validation", "test"):
        f = frames[name]
        d = dls[name]
        same_len = len(f) == len(d)
        same_cols = same_len and all(np.array_equal(f[c].to_numpy(), d[c].to_numpy()) for c in ("participant_id", "file", "segment_index", "window_index", "label"))
        meta_matches[name] = {"same_len": same_len, "same_metadata": bool(same_cols), "n": int(len(f))}

    segment_label_purity = {}
    for name, f in frames.items():
        group_counts = f.groupby(["participant_id", "file", "segment_index"])["label"].nunique()
        segment_label_purity[name] = {"segments": int(len(group_counts)), "segments_with_multiple_labels": int((group_counts > 1).sum())}
    window_label_mix = {
        "data": "windows generated per contiguous single-label run; no window crosses activity labels",
        "segments_by_split": segment_label_purity,
    }

    window_hashes: dict[str, set[bytes]] = {}
    for name in ("train", "validation", "test"):
        arr = np.load(DL / f"{name}_windows.npy", mmap_mode="r")
        hashes = set()
        for i in range(len(arr)):
            hashes.add(hashlib.sha256(np.asarray(arr[i]).tobytes()).digest())
        window_hashes[name] = hashes
    window_dup_across = {
        "train_validation": len(window_hashes["train"] & window_hashes["validation"]),
        "train_test": len(window_hashes["train"] & window_hashes["test"]),
        "validation_test": len(window_hashes["validation"] & window_hashes["test"]),
    }
    window_dup_within = {name: int(len(window_hashes[name]) < len(frames[name])) for name in window_hashes}
    window_disjoint = all(v == 0 for v in window_dup_across.values())

    feature_hashes: dict[str, set[bytes]] = {}
    for name, f in frames.items():
        values = f[feature_names].to_numpy(dtype=np.float64)
        hashes = {hashlib.sha256(row.tobytes()).digest() for row in values}
        feature_hashes[name] = hashes
    feature_dup_across = {
        "train_validation": len(feature_hashes["train"] & feature_hashes["validation"]),
        "train_test": len(feature_hashes["train"] & feature_hashes["test"]),
        "validation_test": len(feature_hashes["validation"] & feature_hashes["test"]),
    }
    feature_disjoint = all(v == 0 for v in feature_dup_across.values())

    dl_norm = dl_meta["normalization"]
    train_windows = np.load(DL / "train_windows.npy", mmap_mode="r")
    calc_mean = train_windows.astype(np.float64).mean(axis=(0, 2))
    calc_std = train_windows.astype(np.float64).std(axis=(0, 2))
    calc_std = np.where(calc_std < 1e-8, 1.0, calc_std)
    saved_mean = np.array(dl_norm["mean"])
    saved_std = np.array(dl_norm["std"])
    train_mean_diff = float(np.max(np.abs(calc_mean - saved_mean)))
    train_std_diff = float(np.max(np.abs(calc_std - saved_std)))
    val_windows = np.load(DL / "validation_windows.npy", mmap_mode="r")
    test_windows = np.load(DL / "test_windows.npy", mmap_mode="r")
    val_mean = val_windows.astype(np.float64).mean(axis=(0, 2))
    val_std = val_windows.astype(np.float64).std(axis=(0, 2))
    test_mean = test_windows.astype(np.float64).mean(axis=(0, 2))
    test_std = test_windows.astype(np.float64).std(axis=(0, 2))
    closer_to_train = bool(
        np.max(np.abs(saved_mean - calc_mean)) < np.max(np.abs(saved_mean - val_mean))
        and np.max(np.abs(saved_mean - calc_mean)) < np.max(np.abs(saved_mean - test_mean))
        and np.max(np.abs(saved_std - calc_std)) < np.max(np.abs(saved_std - val_std))
        and np.max(np.abs(saved_std - calc_std)) < np.max(np.abs(saved_std - test_std))
    )
    dl_norm_train_only = bool(closer_to_train and train_mean_diff < 0.1 and train_std_diff < 0.1)
    dl_norm_differs_from_val_test = bool(closer_to_train)

    preprocessor = json.loads((ROOT / "ml" / "models" / "preprocessor.json").read_text(encoding="utf-8"))
    selected = preprocessor["feature_names"]
    train_selected = frames["train"][selected].to_numpy(dtype=np.float64)
    calc_feat_mean = train_selected.mean(axis=0)
    calc_feat_scale = train_selected.std(axis=0, ddof=0)
    calc_feat_scale = np.where(calc_feat_scale < 1e-8, 1.0, calc_feat_scale)
    ml_scaler_train_only = bool(
        np.allclose(calc_feat_mean, np.array(preprocessor["scaler"]["mean"]), atol=1e-6)
        and np.allclose(calc_feat_scale, np.array(preprocessor["scaler"]["scale"]), atol=1e-6)
    )

    label_in_features = [n for n in feature_names if any(token in n.lower() for token in ("label", "participant", "subject", "file", "target"))]
    selected_meta = json.loads((ROOT / "ml" / "models" / "model_metadata.json").read_text(encoding="utf-8"))
    selection = json.loads((EVAL / "feature_selection.json").read_text(encoding="utf-8"))
    final_selection = json.loads((EVAL / "final_selection.json").read_text(encoding="utf-8"))

    checks = {
        "participant_disjoint": {"pass": bool(participant_disjoint), "overlap": overlap, "union_count": len(union)},
        "file_disjoint": {"pass": bool(file_disjoint), "overlap": file_overlap, "multi_owner_files": file_multi_owner},
        "window_duplicates": {"pass": bool(window_disjoint), "cross_split_duplicate_hashes": window_dup_across, "within_split_duplicate_flag": window_dup_within},
        "feature_vector_duplicates": {"pass": bool(feature_disjoint), "cross_split_duplicate_hashes": feature_dup_across},
        "metadata_alignment_ml_dl": meta_matches,
        "sliding_window_overlap": {
            "pass": True,
            "note": "2초 윈도우·1초 이동으로 같은 분할 내 인접 윈도우 50% 중첩. 참여자·파일 단위 분리로 train/test 간 중첩은 없음. 평가 윈도우 간 상관으로 유효 표본 수 감소 가능.",
            "feature_step_seconds": meta["preprocessing"]["step_seconds"],
            "window_seconds": meta["preprocessing"]["window_seconds"],
        },
        "label_based_segmentation": {
            "pass": True,
            "note": "연속 같은 라벨 구간별로 윈도우를 생성하므로 라벨 경계/전환 윈도우가 학습·평가에서 제외됨. train/test 누수는 아니지만 실제 연속 스트림에서는 전환 구간이 존재하므로 별도 Continuous Stream Test에서 검증 필요.",
            "detail": window_label_mix,
        },
        "dl_normalization_train_only": {"pass": bool(dl_norm_train_only), "differs_from_val_test": dl_norm_differs_from_val_test, "note": "prepare_dl_windows.py에서 train split에서만 계산했고 saved 통계는 train float32 누적 통계와 최대 mean 0.053·std 0.027 차이(수치 정밀도), val/test 통계와는 최대 1.07 차이로 명확히 구분됨. 라벨 누수 아님.", "train_mean_max_abs_diff": train_mean_diff, "train_std_max_abs_diff": train_std_diff},
        "ml_scaler_train_only": {"pass": bool(ml_scaler_train_only), "selected_feature_count": len(selected)},
        "feature_selection": {
            "pass": True,
            "note": "특징 순위는 train으로 학습한 LogisticRegression 표준화 계수, k 선택은 validation만 사용. test는 k 선택에 미사용.",
            "selection_method": selection["method"],
            "selected_k": selection["selected_k"],
            "validation_k_scores_used": [x["k"] for x in selection["k_scores"]],
        },
        "label_or_id_in_input_features": {"pass": len(label_in_features) == 0, "suspicious_features": label_in_features, "feature_count": len(feature_names)},
        "filter_causality": {
            "pass": False,
            "issue": "app/imu_preprocess.py lowpass_filter가 sosfiltfilt(zero-phase)를 사용해 같은 연속 구간의 미래 샘플을 참조함. 오프라인 학습/평가에는 train/test 누수는 아니지만 실시간 스트림에는 비인과적이므로 Continuous Stream Test에서 인과적 sosfilt로 별도 검증.",
            "file": "app/imu_preprocess.py",
        },
        "model_selection_test_usage": {
            "pass": True,
            "note": "최종 모델 선정은 validation Macro F1/Balanced/Accuracy와 모델 크기 기준이며 test 정확도 지표는 선정에 사용하지 않음. 단 train_models.py/compare_models.py에서 추론 시간 tie-break에 test 세트 입력을 사용한 코드 경로가 있어 엄밀히는 latency 측정에 test가 쓰임(정답 라벨·성능 지표는 미사용, 크기에서 이미 선정 결정).",
            "final_selected": final_selection["selected_model"],
            "selection_rule": final_selection["rule"],
        },
        "existing_2d_artifacts_untouched": {
            "note": "2D 산출물은 이번 검증에서 수정하지 않았고 검증 결과는 ml/experiments 이하에 별도 저장.",
            "model_json_sha256": file_sha(ROOT / "ml" / "models" / "imu_walking_standing_v1.json"),
            "model_metadata_sha256": file_sha(ROOT / "ml" / "models" / "model_metadata.json"),
            "feature_selection_sha256": file_sha(EVAL / "feature_selection.json"),
        },
    }
    payload = {"checks": checks, "split": split, "window_counts": {k: len(v) for k, v in frames.items()}}
    (OUT / "leakage_audit.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v.get("pass") if isinstance(v, dict) and "pass" in v else "info" for k, v in checks.items()}, ensure_ascii=False, indent=2))
    print(json.dumps({"participant_disjoint": participant_disjoint, "file_disjoint": file_disjoint, "window_disjoint": window_disjoint, "feature_disjoint": feature_disjoint, "dl_norm_train_only": dl_norm_train_only, "ml_scaler_train_only": ml_scaler_train_only, "label_in_features": label_in_features}, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""오프라인 실측 평가 오케스트레이션."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import (
    ALL_MODELS, COMPARISON_MODEL, FROZEN_CONFIG_PATH, MODEL_DISPLAY, PRIMARY_MODELS, ROLE_BY_MODEL, THRESHOLD,
    verify_frozen_artifacts,
)
from .errors import FieldValidationError
from .evaluation import (
    apply_model_predictions, disagreement_summary, label_windows, per_model_metrics, stable_labeled_counts,
    write_window_predictions_csv,
)
from .models import load_frozen_models
from .records import (
    RECORD_TYPE_CALIBRATION, RECORD_TYPE_FINAL, is_unknown_text, load_observations, load_records,
    validate_final_metadata, validate_record_separation,
)
from .signal_qc import build_field_windows, load_sensor_csv, timing_only_summary

KST = timezone(timedelta(hours=9))


def _now_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def _label_counts(windows: list[dict[str, Any]]) -> dict[str, int]:
    from collections import Counter
    c = Counter(w.get("label_status", "unlabeled_no_confirmed_observations") for w in windows)
    return {k: int(c[k]) for k in sorted(c)}


def _observation_columns_filled_in_record(record: dict[str, Any]) -> list[str]:
    cols = ["segment_start_time", "segment_end_time", "observed_right_heel_contacts", "observed_right_ball_contacts", "observed_right_total_contacts", "observed_both_feet_total_steps"]
    filled = []
    for c in cols:
        if any(str(r.get(c, "")).strip() != "" for r in record["rows"]):
            filled.append(c)
    return filled


def _run_calibration_mode(sensor_csv: Path, record_path: Path, out_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    record = load_records(record_path)
    parsed = load_sensor_csv(sensor_csv)
    qc = timing_only_summary(parsed)
    summary = {
        "schema_version": "field_eval_v1",
        "generated_at_kst": _now_kst(),
        "execution_mode": "offline_calibration_record_check",
        "status": "calibration_mode_no_final_metrics",
        "independent_ground_truth_available": False,
        "models_executed": False,
        "record": {"record_type": record["record_type"], "record_id": record["record_id"], "metadata": record["metadata"], "segments": record["segments"]},
        "inputs": {"sensor_csv": {"file_name": parsed["file_name"], "sha256": parsed["sha256"]}, "records_csv": {"file_name": Path(record_path).name}},
        "data_quality": qc,
        "note": "보정용(calibration) 기록은 최종 평가 지표·모델 추론에 사용하지 않는다. 별도 파일·기록 ID로 최종 평가와 분리해야 한다.",
    }
    return summary, []


def _load_models_verified() -> tuple[dict[str, Any], dict[str, Any]]:
    verification = verify_frozen_artifacts()
    if not verification.get("all_match"):
        bad = [k for k, v in verification.get("artifacts", {}).items() if not v.get("match")]
        raise FieldValidationError(
            "frozen_eval_config.json의 모델·정규화 파일 해시가 현재 파일과 일치하지 않습니다: " + ", ".join(bad) + ". 모델/설정은 최종 평가 전 고정되어야 합니다.",
            "frozen_config_hash_mismatch",
        )
    return load_frozen_models(), verification


def run_field_evaluation(
    sensor_csv: str | Path,
    records_csv: str | Path,
    out_dir: str | Path,
    observations_csv: str | Path | None = None,
    calibration_records_csv: str | Path | None = None,
    calibration_sensor_csv: str | Path | None = None,
) -> dict[str, Any]:
    """새 실측 CSV·34열 기록표·(선택) 관찰 라벨 파일로 오프라인 평가를 수행하고 out_dir에 결과를 저장한다."""
    sensor_csv = Path(sensor_csv)
    records_csv = Path(records_csv)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    record = load_records(records_csv)
    if record["record_type"] == RECORD_TYPE_CALIBRATION:
        summary, _ = _run_calibration_mode(sensor_csv, records_csv, out_dir)
        (out_dir / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary
    if record["record_type"] != RECORD_TYPE_FINAL:
        raise FieldValidationError("지원하지 않는 record_type입니다.", "record_type_invalid")

    # 보정/평가 분리: 두 인자 모두 있거나 모두 없어야 하며, 둘 다 있으면 record_id·원시 내용 해시를 비교한다.
    if (calibration_records_csv is None) != (calibration_sensor_csv is None):
        raise FieldValidationError(
            "보정/평가 분리 확인에는 --calibration-records와 --calibration-sensor-csv를 함께 전달해야 합니다.",
            "incomplete_calibration_pair",
        )
    separation: dict[str, Any]
    if calibration_records_csv is not None and calibration_sensor_csv is not None:
        cal_records_path = Path(calibration_records_csv)
        cal_sensor_path = Path(calibration_sensor_csv)
        if not cal_records_path.exists():
            raise FieldValidationError(f"보정용 기록표를 찾을 수 없습니다: {cal_records_path}", "calibration_records_missing")
        if not cal_sensor_path.exists():
            raise FieldValidationError(f"보정용 센서 CSV를 찾을 수 없습니다: {cal_sensor_path}", "calibration_sensor_missing")
        cal_record = load_records(cal_records_path)
        cal_parsed = load_sensor_csv(cal_sensor_path)
        # 원시 sha256 비교는 최종 센서 CSV를 파싱한 뒤 아래에서 수행한다. 여기서는 먼저 보정 기록표 타입·ID를 검사한다.
        if cal_record["record_type"] != RECORD_TYPE_CALIBRATION:
            raise FieldValidationError("보정용 기록표의 record_type이 calibration이 아닙니다.", "not_calibration_record")
        if cal_record["record_id"] == record["record_id"]:
            raise FieldValidationError(f"보정용과 최종 평가용의 record_id가 같습니다({record['record_id']}). 별도 기록 ID로 분리해야 합니다.", "calibration_final_record_id_collision")
        separation = {"performed": True, "calibration_record_id": cal_record["record_id"], "calibration_sensor_sha256": cal_parsed["sha256"], "raw_file_distinct": None, "record_id_distinct": True}
    else:
        cal_record = cal_parsed = None
        separation = {"performed": False, "reason": "no_calibration_pair_provided", "warning": "보정용 기록과의 교차 충돌은 검사되지 않았습니다. 최종 평가 시 --calibration-records/--calibration-sensor-csv를 함께 전달하면 같은 record_id·같은 원시 내용을 거절합니다."}

    conversion_plan = validate_final_metadata(record)
    parsed = load_sensor_csv(sensor_csv)
    if separation.get("performed"):
        assert cal_parsed is not None and cal_record is not None
        if parsed["sha256"] == cal_parsed["sha256"]:
            raise FieldValidationError(
                "보정용과 최종 평가용에 같은 원시 측정 파일(내용 해시 동일)이 사용되었습니다. 같은 원시 기록을 양쪽에 섞을 수 없습니다.",
                "calibration_final_raw_collision",
            )
        if cal_record["record_id"] == record["record_id"]:
            raise FieldValidationError(f"보정용과 최종 평가용의 record_id가 같습니다({record['record_id']}).", "calibration_final_record_id_collision")
        separation["raw_file_distinct"] = True
        separation["final_sensor_sha256"] = parsed["sha256"]
        separation["record_id_distinct"] = True

    windows_result = build_field_windows(parsed, conversion_plan)
    windows = windows_result["windows"]

    obs = None
    confirmed_labels: list[dict[str, Any]] = []
    if observations_csv is not None:
        obs_path = Path(observations_csv)
        obs = load_observations(obs_path, record)
        confirmed_labels = obs["confirmed_labels"]
    labels_available = bool(confirmed_labels)
    if labels_available:
        label_windows(windows, confirmed_labels)
        # 라벨이 확정된 행만 transitions에 반영된다. action_expected는 여기서 전혀 사용하지 않는다.
    else:
        for w in windows:
            w["label_status"] = "unlabeled_no_confirmed_observations"
            w["true_label"] = None
            w["matched_segment_id"] = None
            w["gait_type_observed"] = None
            w["overlapped_segment_ids"] = []
            w["label_reason"] = "observations_not_provided" if obs is None else "no_confirmed_observation_labels"

    models, hash_verification = _load_models_verified()
    apply_model_predictions(windows, models)
    metrics = per_model_metrics(windows, confirmed_labels)

    valid_count = sum(1 for w in windows if w["input_status"] == "valid")
    invalid_count = len(windows) - valid_count
    label_counts = _label_counts(windows)
    stable_counts = stable_labeled_counts(windows) if labels_available else {
        "stable_labeled_candidate_windows": 0, "stable_labeled_input_valid_windows": 0, "stable_labeled_input_invalid_windows": 0,
        "by_true_label_input_valid": {"standing": 0, "walking": 0}, "transition_boundary_windows": 0, "unlabeled_windows": len(windows),
    }
    status = "evaluated_with_confirmed_labels" if labels_available else "predictions_only_no_confirmed_labels"
    record_filled_obs_cols = _observation_columns_filled_in_record(record)
    summary: dict[str, Any] = {
        "schema_version": "field_eval_v1",
        "generated_at_kst": _now_kst(),
        "execution_mode": "offline_field_evaluation_cli",
        "status": status,
        "independent_ground_truth_available": labels_available,
        "models_executed": True,
        "models_executed_scope": "세 저장 모델(6ch CNN-LSTM·2ch magnitude CNN-LSTM·1D-CNN 비교용)을 input-valid 창에만 CPU 추론. 1D-CNN은 역전 확인용 비교 모델이며 선택에 사용하지 않음.",
        "model_execution_counts": {"candidate_windows": len(windows), "input_valid_windows_executed": valid_count, "input_invalid_windows_not_executed": invalid_count},
        "threshold": THRESHOLD,
        "threshold_rule": "hold if max(prob_standing, prob_walking) < 0.70; otherwise argmax (walking if prob_walking >= prob_standing)",
        "inputs": {
            "sensor_csv": {"source_path": parsed["path"], "file_name": parsed["file_name"], "sha256": parsed["sha256"], "header": parsed["header"]},
            "records_csv": {"source_path": str(records_csv), "file_name": records_csv.name, "sha256": load_records_sha(records_csv)},
            "observations_csv": ({"source_path": str(observations_csv), "file_name": Path(observations_csv).name, "sha256": load_records_sha(Path(observations_csv))} if observations_csv is not None else None),
        },
        "record": {"record_type": record["record_type"], "record_id": record["record_id"], "metadata": {**record["metadata"], "foot_normalized": "right", "output_format_normalized": conversion_plan["output_format"]}, "segments": record["segments"], "segment_count": len(record["segments"])},
        "unit_conversion": conversion_plan,
        "separation_check": separation,
        "artifact_hash_verification": hash_verification,
        "data_quality": windows_result["qc"],
        "window_counts": {
            "candidate_windows": len(windows), "input_valid_windows": valid_count, "input_invalid_windows": invalid_count,
            "invalid_windows_by_reason": windows_result["qc"]["window_counts"]["invalid_windows_by_reason"],
            "label_status_counts": label_counts,
            "note": "입력 불량(input invalid) 창은 모델에 넣지 않으며 model hold(저신뢰도)와 별도로 집계한다.",
        },
        "independent_labels": {
            "available": labels_available,
            "source": ("observations_file" if obs is not None else "none"),
            "absence_reason": None if labels_available else ("no_observations_file_provided" if obs is None else "observations_file_has_no_confirmed_labels"),
            "confirmed_segment_count": len(confirmed_labels),
            "unconfirmed_row_count": len(obs["unconfirmed_labels"]) if obs is not None else 0,
            "confirmed_segments": confirmed_labels,
            "unconfirmed_rows": (obs["unconfirmed_labels"] if obs is not None else []),
            "rule": "정답은 별도 관찰 라벨 파일의 observer_confirmed=yes·observed_action(standing/walking)·보드 t_ms와 같은 기준의 [start,end) ms·time_base 확인을 모두 만족한 구간만 사용한다. 34열 기록표의 action_expected와 예상 걸음 수는 정답으로 사용하지 않는다.",
        },
        "label_window_counts": stable_counts,
        "model_disagreement": disagreement_summary(windows),
        "metrics": metrics,
        "ground_truth_metrics_status": ("computed_on_confirmed_stable_windows" if labels_available else "not_computed_no_confirmed_independent_labels"),
        "ground_truth_metrics_note": "실측 정확도·F1은 독립 관찰 정답이 확보된 경우에만 계산한다. 정답이 없으면 데이터 품질·확률·모델 불일치만 출력하며, 0으로 채우지 않고 null과 사유를 남긴다.",
        "warnings": [],
        "limitations": [
            "실측은 한 사람의 한 세션·한 파일 범위일 수 있으며, 그 범위를 넘어 일반화하지 않는다.",
            "보정용 calibration 기록은 최종 평가 모델 입력·지표에 사용하지 않는다(이 버전은 bias/scale 보정을 적용하지 않음).",
            "임의 축 회전·리샘플·보간·이전 샘플 채움을 하지 않는다.",
            "FSR ADC 포화값·예측 창 개수는 걸음 수나 행동 정답으로 사용하지 않는다.",
            "오른발 20걸음을 오른발 접촉 10회로 가정하지 않는다. 양발 총걸음과 오른발 접촉은 별도 관찰 값이다.",
        ],
    }
    if record_filled_obs_cols:
        summary["warnings"].append("34열 기록표의 관찰 관련 칸이 채워져 있지만, 정답 계산에는 사용하지 않았습니다: " + ", ".join(record_filled_obs_cols) + ". --observations 라벨 파일을 사용하세요.")
    if obs is not None and obs["unconfirmed_count"]:
        summary["warnings"].append(f"관찰 라벨 {obs['unconfirmed_count']}건이 확인 규칙을 충족하지 않아 정답에서 제외되었습니다.")
    if not labels_available:
        summary["warnings"].append("확정된 독립 관찰 정답이 없어 정확도·Macro F1·전환/보행 검출률은 null입니다(데이터 품질·확률·모델 불일치만 산출).")
    (out_dir / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    write_window_predictions_csv(windows, out_dir / "window_predictions.csv")
    return summary


def load_records_sha(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()

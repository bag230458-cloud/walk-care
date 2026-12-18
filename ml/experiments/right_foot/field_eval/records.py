"""34열 실측 기록표·관찰 라벨 양식의 스키마, 생성, 검증."""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

from .errors import FieldValidationError

# 기존 analysis/field_validation_template.csv의 헤더 34열을 순서까지 그대로 사용한다.
RECORD_COLUMNS: list[str] = [
    "record_type", "record_id", "date", "start_datetime", "observer", "participant_id", "foot", "device_id",
    "firmware_version", "mpu_accel_range_g", "mpu_gyro_range_dps", "output_format", "source_fs_hz", "sampling_hz",
    "packet_period_sec", "firmware_filter", "firmware_calibration", "mount_axis_mapping", "mount_notes",
    "clock_sync_method", "fsr_heel_gpio", "fsr_ball_gpio", "segment_id", "segment_label", "action_expected",
    "segment_start_time", "segment_end_time", "observed_right_heel_contacts", "observed_right_ball_contacts",
    "observed_right_total_contacts", "observed_both_feet_total_steps", "contact_definition", "video_ref", "notes",
]

# 34열 기록표와 별도로 관찰자가 실제 관찰 결과를 확정하는 라벨 파일.
OBSERVATION_COLUMNS: list[str] = [
    "record_id", "segment_id", "observed_action", "gait_type_observed", "segment_start_ms", "segment_end_ms",
    "time_base", "clock_sync_evidence", "observer", "observer_confirmed", "observed_right_heel_contacts",
    "observed_right_ball_contacts", "observed_right_total_contacts", "observed_both_feet_total_steps",
    "contact_definition", "video_ref", "notes",
]

RECORD_TYPE_CALIBRATION = "calibration"
RECORD_TYPE_FINAL = "final_evaluation"
ALLOWED_RECORD_TYPES = (RECORD_TYPE_CALIBRATION, RECORD_TYPE_FINAL)
ALLOWED_OBSERVED_ACTIONS = ("standing", "walking", "unknown")
ALLOWED_GAIT_TYPES = ("normal_walk", "slow_walk", "not_applicable", "unknown")
ALLOWED_TIME_BASES = ("board_t_ms", "synced_to_board_t_ms")

CALIBRATION_SEGMENTS = [
    {"segment_id": "CAL-01", "segment_label": "무부하 평평한 상태 10초", "action_expected": "rest_estimate"},
    {"segment_id": "CAL-02", "segment_label": "착용 정지 10초", "action_expected": "rest_estimate"},
    {"segment_id": "CAL-03", "segment_label": "천천히 축 방향 확인 동작(가능 시)", "action_expected": "axis_check"},
]
FINAL_SEGMENTS = [
    {"segment_id": "EV-01", "segment_label": "정지 10초", "action_expected": "standing"},
    {"segment_id": "EV-02", "segment_label": "보통 20걸음", "action_expected": "walking"},
    {"segment_id": "EV-03", "segment_label": "정지 10초", "action_expected": "standing"},
    {"segment_id": "EV-04", "segment_label": "느린 20걸음", "action_expected": "walking"},
    {"segment_id": "EV-05", "segment_label": "정지 10초", "action_expected": "standing"},
]

META_CONSISTENCY_FIELDS = [
    "record_type", "record_id", "date", "start_datetime", "observer", "participant_id", "foot", "device_id",
    "firmware_version", "mpu_accel_range_g", "mpu_gyro_range_dps", "output_format", "source_fs_hz", "sampling_hz",
    "packet_period_sec", "firmware_filter", "firmware_calibration", "mount_axis_mapping", "mount_notes",
    "clock_sync_method", "fsr_heel_gpio", "fsr_ball_gpio",
]


def _blank_record() -> dict[str, str]:
    return {c: "" for c in RECORD_COLUMNS}


def write_records_template(path: Path, record_type: str) -> None:
    """34열 헤더를 그대로 쓰고, 각 행을 정확히 34열로 기록한다. 관찰 횟수는 빈칸이다."""
    if record_type not in ALLOWED_RECORD_TYPES:
        raise ValueError(record_type)
    rows = CALIBRATION_SEGMENTS if record_type == RECORD_TYPE_CALIBRATION else FINAL_SEGMENTS
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RECORD_COLUMNS, lineterminator="\n", extrasaction="raise")
        w.writeheader()
        for seg in rows:
            row = _blank_record()
            row["record_type"] = record_type
            row["segment_id"] = seg["segment_id"]
            row["segment_label"] = seg["segment_label"]
            row["action_expected"] = seg["action_expected"]
            # record_id·메타데이터·시각·관찰 횟수·비고는 모두 빈칸으로 둔다.
            w.writerow(row)


def write_observation_template(path: Path, segment_ids: list[str] | None = None) -> None:
    ids = segment_ids or [s["segment_id"] for s in FINAL_SEGMENTS]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OBSERVATION_COLUMNS, lineterminator="\n", extrasaction="raise")
        w.writeheader()
        for sid in ids:
            row = {c: "" for c in OBSERVATION_COLUMNS}
            row["segment_id"] = sid
            w.writerow(row)


def _read_exact_csv(path: Path, expected_header: list[str]) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            raise FieldValidationError(f"CSV가 비어 있습니다: {path}", "empty_csv")
        if header != expected_header:
            missing = [c for c in expected_header if c not in header]
            extra = [c for c in header if c not in expected_header]
            raise FieldValidationError(
                f"헤더가 예상과 다릅니다({path.name}): 기대 {len(expected_header)}열, 실제 {len(header)}열; 누락={missing}; 추가={extra}; 순서가 같아야 합니다.",
                "header_mismatch",
            )
        rows: list[dict[str, str]] = []
        for line_no, raw in enumerate(reader, start=2):
            if len(raw) == 0 or all(v == "" for v in raw):
                continue  # 완전 빈 줄은 무시
            if len(raw) != len(expected_header):
                raise FieldValidationError(
                    f"{path.name}:{line_no} 행의 열 수가 {len(raw)}개입니다. 헤더와 같이 {len(expected_header)}열이어야 합니다.",
                    "wrong_column_count",
                )
            rows.append({k: v.strip() for k, v in zip(expected_header, raw)})
        if not rows:
            raise FieldValidationError(f"데이터 행이 없습니다: {path}", "no_rows")
        return rows


def normalize_foot(value: str) -> str | None:
    v = value.strip().lower()
    if v in ("right", "r", "right_foot", "오른발", "오른발 오른쪽"):
        return "right"
    if v in ("left", "l", "left_foot", "왼발"):
        return "left"
    return None


def normalize_output_format(value: str) -> str | None:
    v = value.strip().lower().replace("-", "_").replace(" ", "_")
    if v in ("register_lsb", "mpu6050_lsb", "lsb", "raw_register_lsb"):
        return "register_lsb"
    if v in ("physical_si", "m_s2_rad_s", "si", "common"):
        return "physical_si"
    return None


def parse_confirmed_number(value: str, expected: float, label: str) -> float:
    """'8', '±8g', '+8 g' 등에서 숫자를 읽어 기대값과 정확히 같은지 확인한다. unknown/빈칸은 예외."""
    v = value.strip().lower()
    if not v or v in ("unknown", "unconfirmed", "미확인", "none", "n/a", "na", "-", "?"):
        raise FieldValidationError(f"{label} 설정이 미확인입니다. 실제 펌웨어/설정 기록으로 확인한 값을 입력해야 합니다.", "metadata_unconfirmed")
    m = re.search(r"[-+]?\d+(?:\.\d+)?", v)
    if not m:
        raise FieldValidationError(f"{label} 값을 해석할 수 없습니다: {value!r}", "metadata_invalid")
    num = float(m.group(0))
    if abs(num - expected) > 1e-9:
        raise FieldValidationError(f"{label} 확인값이 {num:g}입니다. 이 변환 경로는 {expected:g}로 확인된 경우만 허용합니다.", "metadata_unconfirmed")
    return num


def is_unknown_text(value: str) -> bool:
    v = value.strip().lower()
    return (not v) or v in ("unknown", "unconfirmed", "미확인", "none", "n/a", "na", "-", "?")


def parse_sampling_hz_if_present(value: str, label: str = "sampling_hz") -> float | None:
    if is_unknown_text(value):
        return None
    m = re.search(r"\d+(?:\.\d+)?", value)
    if not m:
        raise FieldValidationError(f"{label} 값을 해석할 수 없습니다: {value!r}", "metadata_invalid")
    v = float(m.group(0))
    if abs(v - 50.0) > 0.05:
        raise FieldValidationError(f"{label}={v:g}Hz는 이 평가의 50Hz 모델 입력 기준과 다릅니다.", "sampling_rate_mismatch")
    return v


def load_records(path: Path) -> dict[str, Any]:
    """34열 기록표를 읽고 record_type·record_id·세그먼트·메타데이터 일관성을 검증한다."""
    raw_rows = _read_exact_csv(path, RECORD_COLUMNS)
    # 열 위치 자체도 재확인(헤더가 같다면 DictReader 키는 고정)
    record_types = sorted({r["record_type"] for r in raw_rows if r["record_type"]})
    if len(record_types) != 1 or record_types[0] not in ALLOWED_RECORD_TYPES:
        raise FieldValidationError(
            f"record_type은 한 파일에서 하나의 값({'/'.join(ALLOWED_RECORD_TYPES)})이어야 합니다. 발견: {record_types}. 보정용과 최종 평가용은 파일·기록 ID를 분리하세요.",
            "record_type_mixed_or_invalid",
        )
    record_type = record_types[0]
    ids = sorted({r["record_id"] for r in raw_rows if r["record_id"]})
    if len(ids) != 1:
        raise FieldValidationError(
            f"record_id는 모든 행에서 하나의 비어 있지 않은 값이어야 합니다. 발견: {ids or '없음'}",
            "record_id_missing_or_mixed",
        )
    record_id = ids[0]
    seen_segments: set[str] = set()
    for i, r in enumerate(raw_rows, start=2):
        if not r["segment_id"]:
            raise FieldValidationError(f"기록표 {i}번째 데이터 행에 segment_id가 비어 있습니다.", "segment_id_missing")
        if r["segment_id"] in seen_segments:
            raise FieldValidationError(f"segment_id가 중복됩니다: {r['segment_id']}", "segment_id_duplicate")
        seen_segments.add(r["segment_id"])
        if not r["segment_label"]:
            raise FieldValidationError(f"{r['segment_id']} 행에 segment_label이 비어 있습니다.", "segment_label_missing")
    # 메타데이터는 행마다 비어 있지 않은 값이 서로 다르면 거절한다.
    meta: dict[str, str] = {}
    for field in META_CONSISTENCY_FIELDS:
        vals = [r[field] for r in raw_rows if r[field].strip()]
        distinct = sorted(set(vals))
        if len(distinct) > 1:
            raise FieldValidationError(f"메타데이터 '{field}' 값이 행마다 다릅니다: {distinct}", "metadata_inconsistent")
        meta[field] = distinct[0] if distinct else ""
    meta["record_type"] = record_type
    meta["record_id"] = record_id
    segments = [
        {k: r[k] for k in ("segment_id", "segment_label", "action_expected", "segment_start_time", "segment_end_time", "observed_right_heel_contacts", "observed_right_ball_contacts", "observed_right_total_contacts", "observed_both_feet_total_steps", "contact_definition", "video_ref", "notes")}
        for r in raw_rows
    ]
    return {
        "path": str(path),
        "record_type": record_type,
        "record_id": record_id,
        "metadata": meta,
        "segments": segments,
        "segment_ids": [s["segment_id"] for s in segments],
        "row_count": len(raw_rows),
        "rows": raw_rows,
    }


def validate_final_metadata(record: dict[str, Any]) -> dict[str, Any]:
    """최종 평가 기록의 신원·단위 변환 확인 상태를 검사한다.

    - 오른발만 허용.
    - register_lsb는 ±8g·±500°/s로 확인된 경우에만 1회 변환.
    - 확인되지 않은 설정은 임의로 채우지 않고 거절한다(파일명으로 추정하지 않음).
    """
    m = record["metadata"]
    if record["record_type"] != RECORD_TYPE_FINAL:
        raise FieldValidationError(
            f"최종 평가에는 record_type={RECORD_TYPE_FINAL} 기록표가 필요합니다. 현재 {record['record_type']}입니다.",
            "not_final_evaluation_record",
        )
    foot = normalize_foot(m.get("foot", ""))
    if foot is None:
        raise FieldValidationError("foot(발) 값이 없거나 해석할 수 없습니다. 'right'로 확인해 주세요.", "foot_unconfirmed")
    if foot != "right":
        raise FieldValidationError("이 평가는 오른발 전용 모델만 지원합니다. foot=right 기록만 허용합니다.", "foot_not_right")
    fmt = normalize_output_format(m.get("output_format", ""))
    if fmt is None:
        raise FieldValidationError(
            "output_format(출력 단위/형식)이 확인되지 않았습니다. 'register_lsb'(±8g·±500°/s 확인 시) 또는 'physical_si'를 기록해야 하며, 파일명만으로 추정하지 않습니다.",
            "output_format_unconfirmed",
        )
    plan: dict[str, Any] = {"output_format": fmt, "unconfirmed_fields": [], "warnings": []}
    if fmt == "register_lsb":
        accel = parse_confirmed_number(m.get("mpu_accel_range_g", ""), 8.0, "mpu_accel_range_g(가속도 풀스케일)")
        gyro = parse_confirmed_number(m.get("mpu_gyro_range_dps", ""), 500.0, "mpu_gyro_range_dps(자이로 풀스케일)")
        plan.update({
            "conversion": "register_lsb_8g_500dps_to_si_once",
            "accel_range_g": accel, "gyro_range_dps": gyro,
            "accel_formula": "raw / 4096.0 * 9.80665  (m/s^2, gravity included)",
            "gyro_formula": "raw / 65.5 * pi / 180.0  (rad/s)",
            "applied_conversion_count": 1,
            "bias_correction": "none", "filter": "none", "axis_rotation": "none",
        })
    else:
        plan.update({
            "conversion": "physical_si_no_conversion",
            "accel_formula": "input already m/s^2 (gravity included); no conversion",
            "gyro_formula": "input already rad/s; no conversion",
            "applied_conversion_count": 0,
            "bias_correction": "none", "filter": "none", "axis_rotation": "none",
        })
        # physical_si도 확인된 설정으로만 허용한다. 범위 값이 적혀 있으면 기록만 하고 변환하지 않는다.
        plan["accel_range_recorded"] = m.get("mpu_accel_range_g", "")
        plan["gyro_range_recorded"] = m.get("mpu_gyro_range_dps", "")
    parse_sampling_hz_if_present(m.get("sampling_hz", ""), "sampling_hz")
    parse_sampling_hz_if_present(m.get("source_fs_hz", ""), "source_fs_hz")
    for f in ("firmware_filter", "firmware_calibration", "mount_axis_mapping", "clock_sync_method"):
        if is_unknown_text(m.get(f, "")):
            plan["unconfirmed_fields"].append(f)
    if plan["unconfirmed_fields"]:
        plan["warnings"].append("미확인 설정이 있습니다(변환에는 사용하지 않았고 결과 해석 제한): " + ", ".join(plan["unconfirmed_fields"]))
    return plan


def validate_record_separation(final_record: dict[str, Any], final_raw_sha256: str, calibration_record: dict[str, Any], calibration_raw_sha256: str) -> dict[str, Any]:
    """보정용과 최종 평가용이 별도 기록 ID·별도 원시 파일인지 확인한다."""
    if final_record["record_type"] != RECORD_TYPE_FINAL:
        raise FieldValidationError("최종 평가 기록표의 record_type이 final_evaluation이 아닙니다.", "not_final_evaluation_record")
    if calibration_record["record_type"] != RECORD_TYPE_CALIBRATION:
        raise FieldValidationError("보정용 기록표의 record_type이 calibration이 아닙니다.", "not_calibration_record")
    if final_record["record_id"] == calibration_record["record_id"]:
        raise FieldValidationError(
            f"보정용과 최종 평가용의 record_id가 같습니다({final_record['record_id']}). 별도 기록 ID로 분리해야 합니다.",
            "calibration_final_record_id_collision",
        )
    if final_raw_sha256 == calibration_raw_sha256:
        raise FieldValidationError(
            "보정용과 최종 평가용에 같은 원시 측정 파일(내용 해시 동일)이 사용되었습니다. 같은 원시 기록을 양쪽에 섞을 수 없습니다.",
            "calibration_final_raw_collision",
        )
    return {"final_record_id": final_record["record_id"], "calibration_record_id": calibration_record["record_id"], "raw_sha256_distinct": True, "record_id_distinct": True}


def parse_optional_count(value: str, field: str) -> int | None:
    if value is None or value.strip() == "":
        return None
    v = value.strip()
    if not re.fullmatch(r"[-+]?\d+(?:\.0+)?", v):
        raise FieldValidationError(f"{field} 값은 음이 아닌 정수 또는 빈칸이어야 합니다: {value!r}", "invalid_observation_count")
    if v.startswith("-"):
        raise FieldValidationError(f"{field} 값은 음수일 수 없습니다: {value!r}", "invalid_observation_count")
    return int(float(v))


def parse_confirm(value: str) -> bool | None:
    v = (value or "").strip().lower()
    if v in ("yes", "y", "true", "1", "confirmed", "확인", "예"):
        return True
    if v in ("no", "n", "false", "0", "unconfirmed", "아니오", "아니요", ""):
        return False
    raise FieldValidationError(f"observer_confirmed 값을 해석할 수 없습니다: {value!r} (yes/no)", "invalid_observer_confirmed")


def normalize_observed_action(value: str) -> str:
    v = (value or "").strip().lower()
    if v in ("", "unknown", "미확인"):
        return "unknown"
    if v in ("standing", "서기", "서있기", "정지"):
        return "standing"
    if v in ("walking", "걷기", "보행"):
        return "walking"
    raise FieldValidationError(f"observed_action은 standing/walking/unknown 중 하나여야 합니다: {value!r}", "invalid_observed_action")


def normalize_gait_type(value: str) -> str:
    v = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if v in ("", "unknown", "미확인"):
        return "unknown"
    if v in ("normal_walk", "normal", "보통", "보통_걸음", "보통걸음"):
        return "normal_walk"
    if v in ("slow_walk", "slow", "느린", "느린_걸음", "느린걸음"):
        return "slow_walk"
    if v in ("not_applicable", "n/a", "na", "해당없음", "해당_없음"):
        return "not_applicable"
    raise FieldValidationError(f"gait_type_observed 값이 올바르지 않습니다: {value!r}", "invalid_gait_type")


def load_observations(path: Path, record: dict[str, Any]) -> dict[str, Any]:
    """관찰 라벨 파일을 읽어 확정/미확정 라벨을 구분한다. action_expected는 정답으로 쓰지 않는다."""
    rows = _read_exact_csv(path, OBSERVATION_COLUMNS)
    known_segments = set(record["segment_ids"])
    labels: list[dict[str, Any]] = []
    unconfirmed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, r in enumerate(rows, start=2):
        sid = r["segment_id"]
        if sid in seen:
            raise FieldValidationError(f"관찰 라벨에 segment_id가 중복됩니다: {sid}", "observation_segment_duplicate")
        seen.add(sid)
        if r["record_id"] != record["record_id"]:
            raise FieldValidationError(
                f"관찰 라벨의 record_id({r['record_id']!r})가 기록표의 record_id({record['record_id']!r})와 다릅니다 ({sid}).",
                "observation_record_id_mismatch",
            )
        if sid not in known_segments:
            raise FieldValidationError(f"관찰 라벨의 segment_id({sid})가 기록표에 없습니다.", "observation_segment_unknown")
        action = normalize_observed_action(r["observed_action"])
        gait = normalize_gait_type(r["gait_type_observed"])
        confirmed_flag = parse_confirm(r["observer_confirmed"])
        # 관찰 횟수는 별도로 검증하되, 행동 라벨을 자동으로 유도하는 데 사용하지 않는다.
        counts = {
            "observed_right_heel_contacts": parse_optional_count(r["observed_right_heel_contacts"], "observed_right_heel_contacts"),
            "observed_right_ball_contacts": parse_optional_count(r["observed_right_ball_contacts"], "observed_right_ball_contacts"),
            "observed_right_total_contacts": parse_optional_count(r["observed_right_total_contacts"], "observed_right_total_contacts"),
            "observed_both_feet_total_steps": parse_optional_count(r["observed_both_feet_total_steps"], "observed_both_feet_total_steps"),
        }
        base = {
            "segment_id": sid, "record_id": r["record_id"], "observed_action": action, "gait_type_observed": gait,
            "observer": r["observer"], "observer_confirmed": bool(confirmed_flag),
            "time_base": r["time_base"].strip(), "clock_sync_evidence": r["clock_sync_evidence"].strip(),
            "contact_definition": r["contact_definition"], "video_ref": r["video_ref"], "notes": r["notes"],
            **counts,
        }
        reasons: list[str] = []
        start_ms: float | None = None
        end_ms: float | None = None
        if confirmed_flag is not True:
            reasons.append("observer_not_confirmed")
        if action not in ("standing", "walking"):
            reasons.append("observed_action_not_confirmed")
        # 시간 파싱(숫자만; 단위는 ms로 약속)
        for key, target in (("segment_start_ms", "start"), ("segment_end_ms", "end")):
            raw = r[key].strip()
            if raw == "":
                reasons.append(f"{key}_missing")
                continue
            try:
                val = float(raw)
            except ValueError:
                reasons.append(f"{key}_not_numeric_ms")
                continue
            if val != val or val in (float("inf"), float("-inf")):
                reasons.append(f"{key}_not_finite")
                continue
            if target == "start":
                start_ms = val
            else:
                end_ms = val
        if start_ms is not None and end_ms is not None and end_ms <= start_ms:
            reasons.append("segment_end_not_after_start")
        tb = base["time_base"]
        if tb not in ALLOWED_TIME_BASES:
            reasons.append("time_base_not_board_or_synced_ms" if tb else "time_base_missing")
        elif tb == "synced_to_board_t_ms" and not base["clock_sync_evidence"]:
            reasons.append("clock_sync_evidence_missing_for_synced_time")
        base["segment_start_ms"] = start_ms
        base["segment_end_ms"] = end_ms
        base["is_confirmed"] = not reasons
        base["unconfirmed_reasons"] = reasons
        if base["is_confirmed"]:
            labels.append(base)
        else:
            unconfirmed.append(base)
    # 확정 라벨끼리 겹치면 어느 쪽이 정답인지 모호하므로 거절한다.
    ordered = sorted(labels, key=lambda x: x["segment_start_ms"])
    for a, b in zip(ordered, ordered[1:]):
        if b["segment_start_ms"] < a["segment_end_ms"]:
            raise FieldValidationError(
                f"확정 관찰 라벨 구간이 겹칩니다: {a['segment_id']} [{a['segment_start_ms']}, {a['segment_end_ms']}) 와 {b['segment_id']} [{b['segment_start_ms']}, {b['segment_end_ms']})",
                "observation_segments_overlap",
            )
    return {"path": str(path), "rows": rows, "confirmed_labels": ordered, "unconfirmed_labels": unconfirmed, "confirmed_count": len(ordered), "unconfirmed_count": len(unconfirmed)}

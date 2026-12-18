"""실측 원시 CSV 파싱·단위 변환 확인·시간/결측 품질 검사·2초 창 구성."""
from __future__ import annotations

import csv
import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np

from .config import (
    ACCEL_LSB_PER_G, GYRO_LSB_PER_DPS, GRAVITY_M_S2, JITTER_TOLERANCE_MS, RADIANS_PER_DEGREE,
    SAMPLE_INTERVAL_MS, TARGET_FS_HZ, WINDOW_COVERAGE_MS, WINDOW_SAMPLES, WINDOW_SPAN_MS, WINDOW_STEP_MS,
)
from .errors import FieldValidationError

REQUIRED_SENSOR_COLUMNS = ["t_ms", "ax", "ay", "az", "gx", "gy", "gz", "fsr_heel", "fsr_ball"]
IMU_COLUMNS = ["ax", "ay", "az", "gx", "gy", "gz"]
FSR_COLUMNS = ["fsr_heel", "fsr_ball"]
EPS = 1e-9


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _to_float(s: str) -> float | None:
    t = (s or "").strip()
    if t == "":
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def load_sensor_csv(path: Path) -> dict[str, Any]:
    """원시 센서 CSV를 읽는다. 헤더·열 수는 엄격히 검증하고, 값 결측은 품질 플래그로 보존한다."""
    path = Path(path)
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header: list[str] | None = None
        line_no = 0
        for raw in reader:
            line_no += 1
            if not raw or all(v.strip() == "" for v in raw):
                continue
            if raw[0].lstrip().startswith("#"):
                continue
            header = [v.strip() for v in raw]
            break
        if header is None:
            raise FieldValidationError(f"센서 CSV가 비어 있습니다: {path}", "empty_sensor_csv")
        if header != REQUIRED_SENSOR_COLUMNS:
            raise FieldValidationError(
                f"센서 CSV 헤더가 예상과 다릅니다({path.name}): 기대 {REQUIRED_SENSOR_COLUMNS}, 실제 {header}",
                "sensor_header_mismatch",
            )
        ncols = len(header)
        data_rows: list[dict[str, Any]] = []
        invalid_timestamp_rows = 0
        imu_missing_rows = 0
        fsr_missing_rows = 0
        imu_non_numeric_or_missing_cells = 0
        fsr_non_numeric_or_missing_cells = 0
        for raw in reader:
            line_no += 1
            if not raw or all(v.strip() == "" for v in raw):
                continue
            if raw[0].lstrip().startswith("#"):
                continue
            if len(raw) != ncols:
                raise FieldValidationError(
                    f"{path.name}:{line_no} 행의 열 수가 {len(raw)}개입니다. 헤더와 같이 {ncols}열이어야 합니다.",
                    "sensor_wrong_column_count",
                )
            cells = {k: v.strip() for k, v in zip(header, raw)}
            t = _to_float(cells["t_ms"])
            if t is None:
                invalid_timestamp_rows += 1
                continue
            imu_vals: list[float] = []
            row_imu_missing = False
            for c in IMU_COLUMNS:
                v = _to_float(cells[c])
                if v is None:
                    imu_non_numeric_or_missing_cells += 1
                    row_imu_missing = True
                    imu_vals.append(float("nan"))
                else:
                    imu_vals.append(v)
            fsr_vals: list[float] = []
            row_fsr_missing = False
            for c in FSR_COLUMNS:
                v = _to_float(cells[c])
                if v is None:
                    fsr_non_numeric_or_missing_cells += 1
                    row_fsr_missing = True
                    fsr_vals.append(float("nan"))
                else:
                    fsr_vals.append(v)
            if row_imu_missing:
                imu_missing_rows += 1
            if row_fsr_missing:
                fsr_missing_rows += 1
            data_rows.append({
                "line_no": line_no, "t_ms": float(t), "imu_values": imu_vals, "fsr_values": fsr_vals,
                "imu_ok": not row_imu_missing, "fsr_ok": not row_fsr_missing,
            })
        if invalid_timestamp_rows and not data_rows:
            raise FieldValidationError(f"유효한 t_ms를 가진 센서 행이 없습니다: {path}", "no_valid_sensor_rows")
        if not data_rows:
            raise FieldValidationError(f"센서 데이터 행이 없습니다: {path}", "empty_sensor_csv")
    t = np.asarray([r["t_ms"] for r in data_rows], dtype=np.float64)
    imu = np.asarray([r["imu_values"] for r in data_rows], dtype=np.float64)
    fsr = np.asarray([r["fsr_values"] for r in data_rows], dtype=np.float64)
    return {
        "path": str(path), "sha256": sha256_file(path), "file_name": path.name, "header": header,
        "rows": data_rows, "t_ms": t, "imu_raw": imu, "fsr_raw": fsr,
        "imu_ok": np.asarray([bool(r["imu_ok"]) for r in data_rows], dtype=bool),
        "fsr_ok": np.asarray([bool(r["fsr_ok"]) for r in data_rows], dtype=bool),
        "parse_qc": {
            "data_rows_with_valid_timestamp": int(len(data_rows)),
            "invalid_timestamp_rows": int(invalid_timestamp_rows),
            "imu_missing_rows": int(imu_missing_rows),
            "fsr_missing_rows": int(fsr_missing_rows),
            "imu_non_numeric_or_missing_cells": int(imu_non_numeric_or_missing_cells),
            "fsr_non_numeric_or_missing_cells": int(fsr_non_numeric_or_missing_cells),
        },
    }


def convert_imu_once(imu_raw: np.ndarray, conversion_plan: dict[str, Any]) -> np.ndarray:
    """확인된 변환 계획에 따라 IMU를 물리 단위로 정확히 1회 변환한다. 결측(NaN)은 채우지 않는다."""
    raw = np.asarray(imu_raw, dtype=np.float64)
    if raw.ndim != 2 or raw.shape[1] != 6:
        raise ValueError(f"IMU 입력 shape는 (N,6)이어야 합니다: {raw.shape}")
    mode = conversion_plan.get("conversion")
    if mode == "register_lsb_8g_500dps_to_si_once":
        if abs(float(conversion_plan.get("accel_range_g", 0)) - 8.0) > 1e-9 or abs(float(conversion_plan.get("gyro_range_dps", 0)) - 500.0) > 1e-9:
            raise FieldValidationError("register_lsb 변환은 ±8g·±500°/s 확인값에서만 허용합니다.", "metadata_unconfirmed")
        accel = raw[:, 0:3] / ACCEL_LSB_PER_G * GRAVITY_M_S2
        gyro = raw[:, 3:6] / GYRO_LSB_PER_DPS * RADIANS_PER_DEGREE
        return np.concatenate([accel, gyro], axis=1)
    if mode == "physical_si_no_conversion":
        return raw.copy()
    raise FieldValidationError(f"확인되지 않았거나 지원하지 않는 단위 변환 계획입니다: {mode!r}", "conversion_unconfirmed")


def analyze_timing(parsed: dict[str, Any]) -> dict[str, Any]:
    """t_ms 순서·재부팅·중복·역순·간격·지터·epoch를 분석한다(정렬·보간·복구 없음)."""
    t = np.asarray(parsed["t_ms"], dtype=np.float64)
    n = len(t)
    duplicate_time_rows = 0
    reverse_order_rows = 0
    reboot_suspected_rows = 0
    non_monotonic = 0
    gap_events = 0
    irregular_intervals = 0
    deltas: list[float] = []
    epoch_ranges: list[tuple[int, int]] = []
    epoch_start = 0
    for i in range(1, n):
        d = float(t[i] - t[i - 1])
        if d == 0.0:
            duplicate_time_rows += 1
        elif d < 0.0:
            non_monotonic += 1
            epoch_start_t = float(t[epoch_start])
            elapsed = float(t[i - 1] - epoch_start_t)
            if t[i] <= epoch_start_t + 1000.0 and elapsed >= 2000.0:
                reboot_suspected_rows += 1
            else:
                reverse_order_rows += 1
            epoch_ranges.append((epoch_start, i - 1))
            epoch_start = i
        else:
            deltas.append(d)
            if d > 28.0:
                gap_events += 1
            if abs(d - SAMPLE_INTERVAL_MS) > JITTER_TOLERANCE_MS + EPS:
                irregular_intervals += 1
    epoch_ranges.append((epoch_start, n - 1))
    epochs = []
    for ei, (a, b) in enumerate(epoch_ranges):
        idx = list(range(a, b + 1))
        anchor = float(t[a])
        out_of_tol = 0
        max_jitter = 0.0
        for j in idx:
            off = float(t[j] - anchor)
            nearest = round(off / SAMPLE_INTERVAL_MS)
            nominal = nearest * SAMPLE_INTERVAL_MS
            dev = abs(off - nominal)
            if dev > JITTER_TOLERANCE_MS + EPS:
                out_of_tol += 1
            max_jitter = max(max_jitter, dev)
        epochs.append({
            "epoch_index": ei, "row_start": int(a), "row_end": int(b), "row_count": int(b - a + 1),
            "anchor_t_ms": anchor, "first_t_ms": float(t[a]), "last_t_ms": float(t[b]),
            "duration_ms": float(t[b] - t[a]), "out_of_tolerance_samples": int(out_of_tol),
            "max_abs_sample_deviation_from_20ms_grid_ms": float(max_jitter),
            "boundary_reason": None if ei == 0 else "time_reset_or_reverse_boundary",
        })
    # epoch 경계 이유를 간단히 표시(진단용)
    first_epoch = epochs[0] if epochs else None
    qc = {
        "data_rows_with_valid_timestamp": int(n),
        "t_ms_first": float(t[0]) if n else None,
        "t_ms_last": float(t[-1]) if n else None,
        "duration_ms": float(t[-1] - t[0]) if n else None,
        "duration_sec": float((t[-1] - t[0]) / 1000.0) if n else None,
        "expected_interval_ms": SAMPLE_INTERVAL_MS,
        "median_positive_interval_ms": float(np.median(deltas)) if deltas else None,
        "min_positive_interval_ms": float(min(deltas)) if deltas else None,
        "max_positive_interval_ms": float(max(deltas)) if deltas else None,
        "interval_counts_ms": {str(float(v)): int(sum(1 for d in deltas if d == v)) for v in sorted(set(deltas))},
        "gap_events_gt_28ms": int(gap_events),
        "irregular_intervals_abs_dev_gt_8ms": int(irregular_intervals),
        "duplicate_time_rows": int(duplicate_time_rows),
        "reverse_order_rows": int(reverse_order_rows),
        "reboot_suspected_rows": int(reboot_suspected_rows),
        "non_monotonic_boundary_count": int(non_monotonic),
        "monotonic_increasing": bool(non_monotonic == 0),
        "epoch_count": len(epochs),
        "epochs": epochs,
        "out_of_tolerance_samples": int(sum(e["out_of_tolerance_samples"] for e in epochs)),
        "grid_tolerance_ms": JITTER_TOLERANCE_MS,
        "reboot_rule": "t_ms 감소 시 직전 epoch 시작 +1000ms 이내로 돌아가고 경과가 2000ms 이상이면 reboot_suspected, 그 외 감소는 reverse_order_rows로 분류하며 두 경우 모두 새 epoch로 분리(정렬·복구 없음)",
        "fill_policy": "이전 샘플 복제·0 채움·보간·리샘플 없음. 슬롯에 정확히 한 유효 샘플이 없으면 해당 창을 input invalid로 기록",
    }
    return {"qc": qc, "epochs": epochs}


def build_field_windows(parsed: dict[str, Any], conversion_plan: dict[str, Any]) -> dict[str, Any]:
    """50Hz·2초 100시점·1초 이동·±8ms 기준 후보 창을 모두 만들고 입력 불량 창을 별도로 표시한다."""
    timing = analyze_timing(parsed)
    qc = timing["qc"]
    epochs = timing["epochs"]
    t = np.asarray(parsed["t_ms"], dtype=np.float64)
    imu_ok = np.asarray(parsed["imu_ok"], dtype=bool)
    imu_physical = convert_imu_once(parsed["imu_raw"], conversion_plan)
    tol = JITTER_TOLERANCE_MS
    windows: list[dict[str, Any]] = []
    win_index = 0
    slot_totals = {"missing_sample_slots": 0, "duplicate_or_ambiguous_slots": 0, "imu_missing_slots": 0}
    invalid_by_reason: dict[str, int] = {}
    for ep in epochs:
        a, b = ep["row_start"], ep["row_end"]
        anchor = ep["anchor_t_ms"]
        last_t = ep["last_t_ms"]
        if last_t - anchor < WINDOW_SPAN_MS - EPS:
            continue
        max_k = int(math.floor(((last_t - anchor) - WINDOW_SPAN_MS) / WINDOW_STEP_MS + 1e-9))
        for k in range(max_k + 1):
            grid_start = float(anchor + k * WINDOW_STEP_MS)
            expected = grid_start + np.arange(WINDOW_SAMPLES, dtype=np.float64) * SAMPLE_INTERVAL_MS
            reasons: list[str] = []
            missing_slots = ambiguous_slots = imu_missing_slots = 0
            selected: list[int] = []
            actual_t: list[float] = []
            epoch_indices = range(a, b + 1)
            for slot_idx, exp_t in enumerate(expected):
                cand = [j for j in epoch_indices if abs(float(t[j]) - float(exp_t)) <= tol + EPS]
                if len(cand) == 0:
                    missing_slots += 1
                    continue
                if len(cand) > 1:
                    ambiguous_slots += 1
                    continue
                j = cand[0]
                if not imu_ok[j]:
                    imu_missing_slots += 1
                    continue
                selected.append(j)
                actual_t.append(float(t[j]))
            if missing_slots:
                reasons.append("missing_sample_slot")
            if ambiguous_slots:
                reasons.append("duplicate_or_ambiguous_slot")
            if imu_missing_slots:
                reasons.append("imu_missing_slot")
            valid = not reasons and len(selected) == WINDOW_SAMPLES
            slot_totals["missing_sample_slots"] += missing_slots
            slot_totals["duplicate_or_ambiguous_slots"] += ambiguous_slots
            slot_totals["imu_missing_slots"] += imu_missing_slots
            win: dict[str, Any] = {
                "window_index": win_index, "epoch_index": int(ep["epoch_index"]),
                "grid_start_ms": float(grid_start), "grid_end_sample_ms": float(grid_start + WINDOW_SPAN_MS),
                "window_end_ms": float(grid_start + WINDOW_COVERAGE_MS),
                "start_rel_sec": float((grid_start - t[0]) / 1000.0),
                "end_rel_sec": float((grid_start + WINDOW_COVERAGE_MS - t[0]) / 1000.0),
                "input_status": "valid" if valid else "invalid",
                "input_qc_reasons": reasons,
                "slot_issues": {"missing_sample_slots": missing_slots, "duplicate_or_ambiguous_slots": ambiguous_slots, "imu_missing_slots": imu_missing_slots},
                "actual_first_ms": None, "actual_last_ms": None, "max_abs_jitter_ms": None,
                "window6": None,
            }
            if valid:
                arr = np.asarray(actual_t, dtype=np.float64)
                win["actual_first_ms"] = float(arr[0])
                win["actual_last_ms"] = float(arr[-1])
                win["max_abs_jitter_ms"] = float(np.max(np.abs(arr - expected)))
                win["window6"] = imu_physical[np.asarray(selected, dtype=int)].T.astype(np.float32)
            else:
                for r in reasons:
                    invalid_by_reason[r] = invalid_by_reason.get(r, 0) + 1
            windows.append(win)
            win_index += 1
    valid_windows = [w for w in windows if w["input_status"] == "valid"]
    qc2 = {
        "parse_qc": parsed["parse_qc"],
        "timing_qc": qc,
        "window_counts": {
            "candidate_windows": len(windows),
            "input_valid_windows": len(valid_windows),
            "input_invalid_windows": len(windows) - len(valid_windows),
            "invalid_windows_by_reason": invalid_by_reason,
            "slot_issue_totals_over_candidates": slot_totals,
            "policy": "입력 불량 창은 모델에 넣지 않으며 model hold(저신뢰도)와 별도로 집계한다. 후보 창을 누락하지 않고 invalid 사유와 함께 기록한다.",
        },
        "conversion_plan": conversion_plan,
        "fsr_note": "FSR ADC는 모델 입력·행동 정답·걸음 수 어디에도 사용하지 않는다(원시 QC의 결측 여부만 기록).",
    }
    return {"windows": windows, "qc": qc2, "imu_physical": imu_physical}


def timing_only_summary(parsed: dict[str, Any]) -> dict[str, Any]:
    timing = analyze_timing(parsed)
    return {"parse_qc": parsed["parse_qc"], "timing_qc": timing["qc"]}

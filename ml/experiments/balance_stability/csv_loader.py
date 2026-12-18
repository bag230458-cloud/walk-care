"""좌/우 발 센서 CSV 적재, 품질 점검, 타임스탬프 그리드 동기화.

- CSV는 왼발/오른발 각각 한 파일을 입력한다(현재 펌웨어 CSV 형식 포함).
- 중복 timestamp는 동일 값이면 1개로 합치고, 값이 다르면 임의 선택하지 않고
  해당 시점 센서값을 결측(NaN)으로 두고 충돌로 기록한다.
- 두 발은 행 번호가 아니라 timestamp와 명시적 offset으로 정렬한다.
- 보간·0 채움·이전 샘플 복제 없이, 공통 그리드에 ±tolerance 안의 실제 샘플이
  있을 때만 배치하고 없으면 NaN으로 남긴다.
"""
from __future__ import annotations

import csv
import hashlib
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from balance_features import BalanceConfig, DEFAULT_CONFIG

GYRO_LSB_PER_DPS = 65.5
DEG_TO_RAD = math.pi / 180.0

TIME_ALIASES = ("t_ms", "time_ms", "timestamp_ms")
HEEL_ALIASES = ("fsr_heel", "fsr_heel_adc", "heel", "heel_adc")
BALL_ALIASES = ("fsr_ball", "fsr_ball_adc", "ball", "ball_adc")
GYRO_ALIASES = {
    "gx": ("gx", "gyro_x", "gx_lsb", "gyro_x_lsb", "gx_rad_s", "gyro_x_rad_s"),
    "gy": ("gy", "gyro_y", "gy_lsb", "gyro_y_lsb", "gy_rad_s", "gyro_y_rad_s"),
    "gz": ("gz", "gyro_z", "gz_lsb", "gyro_z_lsb", "gz_rad_s", "gyro_z_rad_s"),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_header(value: str) -> str:
    return re.sub(r"\s+", "_", value.strip().lstrip("\ufeff").lower())


def _to_float(value: str) -> tuple[float | None, bool]:
    text = (value or "").strip()
    if text == "":
        return None, False
    try:
        val = float(text)
    except ValueError:
        return None, True
    if not math.isfinite(val):
        return None, True
    return val, False


def _load_raw_rows(path: Path) -> tuple[list[str], list[list[str]], dict[str, int]]:
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header: list[str] | None = None
        rows: list[list[str]] = []
        comment_lines = 0
        blank_lines = 0
        for line_no, raw in enumerate(reader, start=1):
            if not raw or all(v.strip() == "" for v in raw):
                blank_lines += 1
                continue
            if raw[0].lstrip().startswith("#"):
                comment_lines += 1
                continue
            if header is None:
                header = [v.strip() for v in raw]
                continue
            if len(raw) != len(header):
                raise ValueError(f"{path.name}:{line_no} 열 수 {len(raw)}가 헤더 열 수 {len(header)}와 다릅니다.")
            rows.append(raw)
    if header is None:
        raise ValueError(f"CSV가 비어 있습니다: {path}")
    return header, rows, {"comment_lines": comment_lines, "blank_lines": blank_lines}


def _map_columns(header: list[str]) -> tuple[dict[str, int], list[str]]:
    normalized = [_normalize_header(h) for h in header]
    mapping: dict[str, int] = {}
    for canonical, aliases in (("t_ms", TIME_ALIASES), ("heel", HEEL_ALIASES), ("ball", BALL_ALIASES)):
        found = [i for i, name in enumerate(normalized) if name in aliases]
        if len(found) > 1:
            raise ValueError(f"시간/압력 컬럼이 중복 매핑됩니다: {[header[i] for i in found]}")
        if len(found) == 1:
            mapping[canonical] = found[0]
    for axis, aliases in GYRO_ALIASES.items():
        found = [i for i, name in enumerate(normalized) if name in aliases]
        if len(found) > 1:
            raise ValueError(f"자이로 {axis} 컬럼이 중복 매핑됩니다: {[header[i] for i in found]}")
        if len(found) == 1:
            mapping[axis] = found[0]
    for required in ("t_ms", "heel", "ball"):
        if required not in mapping:
            raise ValueError(f"필수 컬럼이 없습니다: {required} (헤더: {header})")
    if any(axis in mapping for axis in ("gx", "gy", "gz")) and not all(axis in mapping for axis in ("gx", "gy", "gz")):
        raise ValueError("자이로 컬럼은 gx/gy/gz 세 축이 모두 있거나 모두 없어야 합니다.")
    used = set(mapping.values())
    ignored = [header[i] for i in range(len(header)) if i not in used]
    return mapping, ignored


def _resolve_gyro_units(header: list[str], mapping: dict[str, int], requested: str) -> tuple[str, str]:
    if "gx" not in mapping:
        return "not_present", "no_gyro_columns"
    names = [_normalize_header(header[mapping[a]]) for a in ("gx", "gy", "gz")]
    if requested == "rad_s":
        return "rad_s", "explicit_rad_s"
    if requested == "raw_lsb_8g_500dps":
        return "raw_lsb_8g_500dps", "explicit_raw_lsb_8g_500dps"
    if all("rad_s" in n for n in names):
        return "rad_s", "inferred_from_header_suffix_rad_s"
    if all(("lsb" in n) or ("raw" in n) or ("dps" in n) for n in names):
        return "raw_lsb_8g_500dps", "inferred_from_header_suffix_lsb_raw_dps"
    return "raw_lsb_8g_500dps", "assumed_current_firmware_raw_mpu6050_lsb_8g_500dps_for_plain_gx_gy_gz"


def _values_equal(a: list[float], b: list[float]) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        x_nan = math.isnan(x)
        y_nan = math.isnan(y)
        if x_nan and y_nan:
            continue
        if x_nan or y_nan or x != y:
            return False
    return True


def load_foot_csv(
    path: str | Path,
    side: str,
    *,
    cfg: BalanceConfig = DEFAULT_CONFIG,
    gyro_units: str = "auto",
) -> dict[str, Any]:
    if side not in ("left", "right"):
        raise ValueError("side는 left 또는 right여야 합니다.")
    path = Path(path)
    header, rows, line_counts = _load_raw_rows(path)
    mapping, ignored = _map_columns(header)
    units, units_basis = _resolve_gyro_units(header, mapping, gyro_units)
    has_gyro = "gx" in mapping

    parsed_rows: list[dict[str, Any]] = []
    invalid_timestamp_rows = 0
    missing_pressure_cells = 0
    missing_gyro_cells = 0
    nonnumeric_pressure_cells = 0
    nonnumeric_gyro_cells = 0
    for original_index, raw in enumerate(rows):
        t_val, t_bad = _to_float(raw[mapping["t_ms"]])
        if t_val is None:
            invalid_timestamp_rows += 1
            continue
        heel_val, heel_bad = _to_float(raw[mapping["heel"]])
        ball_val, ball_bad = _to_float(raw[mapping["ball"]])
        if heel_val is None:
            missing_pressure_cells += 1
            nonnumeric_pressure_cells += int(heel_bad)
            heel_val = float("nan")
        if ball_val is None:
            missing_pressure_cells += 1
            nonnumeric_pressure_cells += int(ball_bad)
            ball_val = float("nan")
        gyro_vals = [float("nan"), float("nan"), float("nan")]
        if has_gyro:
            for ai, axis in enumerate(("gx", "gy", "gz")):
                val, bad = _to_float(raw[mapping[axis]])
                if val is None:
                    missing_gyro_cells += 1
                    nonnumeric_gyro_cells += int(bad)
                    val = float("nan")
                gyro_vals[ai] = val
        parsed_rows.append({
            "t_ms": float(t_val), "heel": float(heel_val), "ball": float(ball_val),
            "gyro": gyro_vals, "original_index": original_index,
        })

    if not parsed_rows:
        raise ValueError(f"유효한 t_ms 행이 없습니다: {path}")

    out_of_order_rows = 0
    for prev, cur in zip(parsed_rows, parsed_rows[1:]):
        if cur["t_ms"] < prev["t_ms"]:
            out_of_order_rows += 1

    parsed_rows.sort(key=lambda r: (r["t_ms"], r["original_index"]))
    duplicate_row_count = 0
    duplicate_identical_count = 0
    conflicting_duplicate_count = 0
    conflicting_times: list[float] = []
    unique_times: list[float] = []
    heel_values: list[float] = []
    ball_values: list[float] = []
    gyro_values: list[list[float]] = []
    i = 0
    while i < len(parsed_rows):
        group = [parsed_rows[i]]
        j = i + 1
        while j < len(parsed_rows) and parsed_rows[j]["t_ms"] == parsed_rows[i]["t_ms"]:
            group.append(parsed_rows[j])
            j += 1
        first = group[0]
        is_conflict = False
        if len(group) > 1:
            duplicate_row_count += len(group) - 1
            first_signature = [first["heel"], first["ball"], *first["gyro"]]
            all_equal = all(
                _values_equal(first_signature, [g["heel"], g["ball"], *g["gyro"]]) for g in group[1:]
            )
            if all_equal:
                duplicate_identical_count += len(group) - 1
            else:
                is_conflict = True
                conflicting_duplicate_count += 1
                conflicting_times.append(float(first["t_ms"]))
        unique_times.append(float(first["t_ms"]))
        if is_conflict:
            heel_values.append(float("nan"))
            ball_values.append(float("nan"))
            gyro_values.append([float("nan")] * 3)
        else:
            heel_values.append(float(first["heel"]))
            ball_values.append(float(first["ball"]))
            gyro_values.append([float(v) for v in first["gyro"]])
        i = j

    t_ms = np.asarray(unique_times, dtype=np.float64)
    heel = np.asarray(heel_values, dtype=np.float64)
    ball = np.asarray(ball_values, dtype=np.float64)
    gyro_raw = np.asarray(gyro_values, dtype=np.float64) if has_gyro else None
    if gyro_raw is not None:
        if units == "raw_lsb_8g_500dps":
            gyro_rad_s = gyro_raw / GYRO_LSB_PER_DPS * DEG_TO_RAD
        else:
            gyro_rad_s = gyro_raw.copy()
    else:
        gyro_rad_s = None

    finite_pressure = np.isfinite(heel) & np.isfinite(ball)
    out_of_range = int(np.sum(np.isfinite(heel) & ((heel < 0) | (heel > cfg.adc_max)))
                       + np.sum(np.isfinite(ball) & ((ball < 0) | (ball > cfg.adc_max))))
    pressure_quality_issues: list[str] = []
    if invalid_timestamp_rows:
        pressure_quality_issues.append(f"invalid_timestamp_rows_{invalid_timestamp_rows}")
    if out_of_order_rows:
        pressure_quality_issues.append(f"out_of_order_rows_{out_of_order_rows}")
    if duplicate_row_count:
        pressure_quality_issues.append(f"duplicate_timestamp_rows_{duplicate_row_count}")
    if conflicting_duplicate_count:
        pressure_quality_issues.append(f"conflicting_duplicate_timestamps_{conflicting_duplicate_count}")
    if missing_pressure_cells:
        pressure_quality_issues.append(f"pressure_missing_cells_{missing_pressure_cells}")
    if out_of_range:
        pressure_quality_issues.append(f"pressure_adc_out_of_range_{out_of_range}")
    gyro_quality_issues: list[str] = []
    if missing_gyro_cells:
        gyro_quality_issues.append(f"gyro_missing_cells_{missing_gyro_cells}")
    if invalid_timestamp_rows:
        gyro_quality_issues.append(f"invalid_timestamp_rows_{invalid_timestamp_rows}")
    if out_of_order_rows:
        gyro_quality_issues.append(f"out_of_order_rows_{out_of_order_rows}")
    if duplicate_row_count:
        gyro_quality_issues.append(f"duplicate_timestamp_rows_{duplicate_row_count}")
    if conflicting_duplicate_count:
        gyro_quality_issues.append(f"conflicting_duplicate_timestamps_{conflicting_duplicate_count}")

    finite_t = len(t_ms)
    finite_heel_count = int(np.isfinite(heel).sum())
    finite_ball_count = int(np.isfinite(ball).sum())
    qc = {
        "side": side,
        "path": str(path),
        "file_name": path.name,
        "sha256": sha256_file(path),
        "header_original": header,
        "mapped_columns": {k: header[v] for k, v in mapping.items()},
        "ignored_columns": ignored,
        "comment_lines_skipped": line_counts["comment_lines"],
        "blank_lines_skipped": line_counts["blank_lines"],
        "data_row_count": len(rows),
        "valid_timestamp_row_count": len(parsed_rows),
        "unique_timestamp_count": finite_t,
        "invalid_timestamp_row_count": invalid_timestamp_rows,
        "out_of_order_row_count": out_of_order_rows,
        "duplicate_row_count": duplicate_row_count,
        "duplicate_identical_count": duplicate_identical_count,
        "conflicting_duplicate_count": conflicting_duplicate_count,
        "conflicting_duplicate_times_ms": conflicting_times[:20],
        "missing_pressure_cell_count": missing_pressure_cells,
        "nonnumeric_pressure_cell_count": nonnumeric_pressure_cells,
        "pressure_out_of_range_cell_count": out_of_range,
        "missing_gyro_cell_count": missing_gyro_cells,
        "nonnumeric_gyro_cell_count": nonnumeric_gyro_cells,
        "has_gyro_columns": has_gyro,
        "gyro_units_input": units,
        "gyro_units_basis": units_basis,
        "gyro_conversion": "raw_lsb_div_65.5_times_pi_over_180" if units == "raw_lsb_8g_500dps" else ("none" if units == "rad_s" else "not_present"),
        "t_ms_first": float(t_ms[0]),
        "t_ms_last": float(t_ms[-1]),
        "duration_ms": float(t_ms[-1] - t_ms[0]),
        "median_dt_ms": float(np.median(np.diff(t_ms))) if len(t_ms) > 1 else None,
        "t_ms_strictly_increasing": bool(len(t_ms) > 1 and np.all(np.diff(t_ms) > 0)),
        "heel_finite_count": finite_heel_count,
        "ball_finite_count": finite_ball_count,
        "heel_saturation_ratio": float(np.mean(heel[np.isfinite(heel)] >= cfg.saturation_adc)) if finite_heel_count else None,
        "ball_saturation_ratio": float(np.mean(ball[np.isfinite(ball)] >= cfg.saturation_adc)) if finite_ball_count else None,
        "quality_issues": pressure_quality_issues + [x for x in gyro_quality_issues if x not in pressure_quality_issues],
        "pressure_quality_issues": pressure_quality_issues,
        "gyro_quality_issues": gyro_quality_issues,
    }
    return {
        "side": side,
        "t_ms": t_ms,
        "heel": heel,
        "ball": ball,
        "gyro": gyro_rad_s,
        "gyro_raw_or_input": gyro_raw,
        "qc": qc,
        "quality_issues": qc["quality_issues"],
        "pressure_quality_issues": pressure_quality_issues,
        "gyro_quality_issues": gyro_quality_issues,
    }


def _missing_segments(matched: np.ndarray, t_ms: np.ndarray) -> tuple[int, float]:
    missing = ~matched
    if not missing.any():
        return 0, 0.0
    segments = 0
    max_len = 0
    i = 0
    while i < len(missing):
        if not missing[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(missing) and missing[j + 1]:
            j += 1
        segments += 1
        duration = float(t_ms[j] - t_ms[i]) if j > i else 0.0
        max_len = max(max_len, duration)
        i = j + 1
    return segments, max_len


def _align_parsed_side(parsed: dict[str, Any], t_adj: np.ndarray, grid: np.ndarray, tolerance_ms: float) -> dict[str, Any]:
    source_t = t_adj
    n = len(source_t)
    right_pos = np.clip(np.searchsorted(source_t, grid, side="left"), 0, n - 1)
    left_pos = np.clip(right_pos - 1, 0, n - 1)
    d_right = np.abs(source_t[right_pos] - grid)
    d_left = np.abs(source_t[left_pos] - grid)
    use_left = d_left < d_right
    pos = np.where(use_left, left_pos, right_pos)
    dist = np.where(use_left, d_left, d_right)
    matched = dist <= tolerance_ms + 1e-9
    heel = np.full(len(grid), np.nan, dtype=np.float64)
    ball = np.full(len(grid), np.nan, dtype=np.float64)
    gyro = np.full((len(grid), 3), np.nan, dtype=np.float64) if parsed.get("gyro") is not None else None
    heel[matched] = parsed["heel"][pos[matched]]
    ball[matched] = parsed["ball"][pos[matched]]
    if gyro is not None:
        gyro[matched] = parsed["gyro"][pos[matched]]
    missing_count = int((~matched).sum())
    segments, max_segment_ms = _missing_segments(matched, grid)
    matched_dist = dist[matched]
    return {
        "heel": heel, "ball": ball, "gyro": gyro,
        "matched_sample_count": int(matched.sum()),
        "missing_sample_count": missing_count,
        "missing_sample_ratio": float(missing_count / len(grid)) if len(grid) else None,
        "missing_segment_count": int(segments),
        "max_missing_segment_ms": float(max_segment_ms),
        "nearest_offset_abs_ms": {
            "median": float(np.median(matched_dist)) if len(matched_dist) else None,
            "max": float(np.max(matched_dist)) if len(matched_dist) else None,
        },
        "missing_grid_times_ms": [float(v) for v in grid[~matched][:20]],
    }


def synchronize_feet(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    left_offset_ms: float = 0.0,
    right_offset_ms: float = 0.0,
    tolerance_ms: float | None = None,
    cfg: BalanceConfig = DEFAULT_CONFIG,
) -> dict[str, Any]:
    if not (math.isfinite(left_offset_ms) and math.isfinite(right_offset_ms)):
        raise ValueError("시간 offset은 유한값이어야 합니다.")
    left_t = left["t_ms"].astype(np.float64) + float(left_offset_ms)
    right_t = right["t_ms"].astype(np.float64) + float(right_offset_ms)
    left_first, left_last = float(left_t[0]), float(left_t[-1])
    right_first, right_last = float(right_t[0]), float(right_t[-1])
    overlap_start = max(left_first, right_first)
    overlap_end = min(left_last, right_last)
    overlap_ms = max(0.0, overlap_end - overlap_start)
    left_dt = np.diff(left_t)
    right_dt = np.diff(right_t)
    all_dt = np.concatenate([left_dt[left_dt > 0], right_dt[right_dt > 0]])
    grid_step = float(np.median(all_dt)) if len(all_dt) else float(1000.0 / cfg.fs_hz)
    if not math.isfinite(grid_step) or grid_step <= 0:
        grid_step = float(1000.0 / cfg.fs_hz)
    if tolerance_ms is None:
        tolerance_ms = max(0.1, 0.4 * grid_step)
    if tolerance_ms <= 0:
        raise ValueError("sync tolerance는 0보다 커야 합니다.")
    left_med_dt = float(np.median(left_dt)) if len(left_dt) else None
    right_med_dt = float(np.median(right_dt)) if len(right_dt) else None
    dt_mismatch_ratio = None
    if left_med_dt and right_med_dt and min(left_med_dt, right_med_dt) > 0:
        dt_mismatch_ratio = max(left_med_dt, right_med_dt) / min(left_med_dt, right_med_dt)
    time_sync: dict[str, Any] = {
        "clock_assumption": "timestamp 값을 공통 시간축으로 간주하고 명시적 offset을 적용한다. 데이터 내용 기반 clock 추정은 하지 않는다.",
        "left_offset_applied_ms": float(left_offset_ms),
        "right_offset_applied_ms": float(right_offset_ms),
        "left_t_first_ms": left_first, "left_t_last_ms": left_last,
        "right_t_first_ms": right_first, "right_t_last_ms": right_last,
        "overlap_start_ms": overlap_start if overlap_ms > 0 else None,
        "overlap_end_ms": overlap_end if overlap_ms > 0 else None,
        "overlap_ms": overlap_ms,
        "grid_step_ms": grid_step,
        "sync_tolerance_ms": float(tolerance_ms),
        "left_median_dt_ms": left_med_dt, "right_median_dt_ms": right_med_dt,
        "median_dt_mismatch_ratio": dt_mismatch_ratio,
        "grid_sample_count": 0,
    }
    if overlap_ms <= 0:
        time_sync.update({"status": "no_overlap", "reason": "left_and_right_time_ranges_do_not_overlap"})
        return {
            "status": "no_overlap", "time_sync": time_sync, "t_ms": None,
            "left": None, "right": None, "side_quality_issues": {"left": list(left["quality_issues"]), "right": list(right["quality_issues"])},
        }
    n_grid = int(math.floor(overlap_ms / grid_step + 1e-9)) + 1
    if n_grid < 2:
        time_sync.update({"status": "too_short", "reason": "common_overlap_has_fewer_than_two_grid_samples"})
        return {
            "status": "too_short", "time_sync": time_sync, "t_ms": None,
            "left": None, "right": None, "side_quality_issues": {"left": list(left["quality_issues"]), "right": list(right["quality_issues"])},
        }
    grid = overlap_start + np.arange(n_grid, dtype=np.float64) * grid_step
    la = _align_parsed_side(left, left_t, grid, float(tolerance_ms))
    ra = _align_parsed_side(right, right_t, grid, float(tolerance_ms))
    time_sync.update({
        "grid_sample_count": int(n_grid),
        "left": {k: v for k, v in la.items() if k not in ("heel", "ball", "gyro")},
        "right": {k: v for k, v in ra.items() if k not in ("heel", "ball", "gyro")},
    })
    side_issues: dict[str, list[str]] = {
        "left": list(left["quality_issues"]),
        "right": list(right["quality_issues"]),
    }
    if la["missing_sample_count"]:
        side_issues["left"].append(f"time_sync_left_missing_grid_samples_{la['missing_sample_count']}")
    if ra["missing_sample_count"]:
        side_issues["right"].append(f"time_sync_right_missing_grid_samples_{ra['missing_sample_count']}")
    sync_reasons: list[str] = []
    if la["missing_sample_count"] or ra["missing_sample_count"]:
        sync_reasons.append("grid_samples_missing_without_interpolation")
    if dt_mismatch_ratio is not None and dt_mismatch_ratio > 1.20:
        mismatch_reason = f"time_sync_median_dt_mismatch_ratio_{dt_mismatch_ratio:.3f}"
        sync_reasons.append(mismatch_reason)
        side_issues["left"].append(mismatch_reason)
        side_issues["right"].append(mismatch_reason)
    if la["missing_sample_count"] == 0 and ra["missing_sample_count"] == 0 and not sync_reasons:
        status = "aligned_timestamp_grid"
    else:
        status = "aligned_with_missing_or_dt_mismatch"
    time_sync.update({
        "status": status,
        "rag_gate_reasons": _dedupe_local([*sync_reasons, *[x for x in side_issues["left"] if x.startswith("time_sync_")], *[x for x in side_issues["right"] if x.startswith("time_sync_")]]),
    })
    return {
        "status": status,
        "time_sync": time_sync,
        "t_ms": grid,
        "left": {
            "heel": la["heel"], "ball": la["ball"],
            **({"gyro": la["gyro"]} if la["gyro"] is not None else {}),
        },
        "right": {
            "heel": ra["heel"], "ball": ra["ball"],
            **({"gyro": ra["gyro"]} if ra["gyro"] is not None else {}),
        },
        "side_quality_issues": {side: _dedupe_local(vals) for side, vals in side_issues.items()},
    }


def _dedupe_local(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def parsed_to_foot(parsed: dict[str, Any]) -> dict[str, Any]:
    foot: dict[str, Any] = {"heel": parsed["heel"], "ball": parsed["ball"]}
    if parsed.get("gyro") is not None:
        foot["gyro"] = parsed["gyro"]
    return foot

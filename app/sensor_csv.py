"""팀원 CSV 형식(IMU/FSR 분리) → 기존 슬리퍼 v1 형식 변환·오프라인 dry-run용 모듈.

- CSV/9칸 samples는 팀원 문서의 형식이고, 서버 v1 rows는 11칸이다. 두 형식을 명시적으로 분리한다.
- t_ms는 기록 시작 후 경과 ms다. 공통 절대 시작 시각(t0_ms)은 절대 임의 생성하지 않는다.
- 이 모듈은 서버 라우트/인증/발표 DB/모델을 건드리지 않는다. 파일 읽기·검증·변환만 수행한다.
"""
from __future__ import annotations

import csv
import io
import math
from pathlib import Path
from typing import Any

from .imu_preprocess import mpu6050_to_common
from .slipper import ROW_WIDTH, validate_row

IMU_COLUMNS = ("t_ms", "ax", "ay", "az", "gx", "gy", "gz")
FSR_COLUMNS = ("t_ms", "fsr_heel", "fsr_ball")
SAMPLE9_COLUMNS = ("t_ms", "ax", "ay", "az", "gx", "gy", "gz", "fsr_heel", "fsr_ball")
V1_COLUMNS = ("rel_ms", "heel", "ball", "reserved1", "reserved2", "ax", "ay", "az", "gx", "gy", "gz")

# 팀원 사양(합성 예시 기준): 50Hz, MPU-6050 ±8g(4096 LSB/g), ±500°/s(65.5 LSB/(°/s)), FSR ADC 0~4095
SAMPLE_RATE_HZ = 50
SAMPLE_INTERVAL_MS = 20
ACCEL_LSB_PER_G = 4096.0
GYRO_LSB_PER_DPS = 65.5
FSR_ADC_MIN = 0.0
FSR_ADC_MAX = 4095.0
PACKET_METADATA = {
    "imu_units": "mpu6050_lsb",
    "mpu6050_accel_range_g": 8,
    "mpu6050_gyro_range_dps": 500,
    "pressure_mode": "adc",
}
GAP_WARNING = "기존 서버 규칙은 접촉 중에만 각속도를 확인하므로, 발을 뗀 뒤 발생한 회전은 걸음 검출에서 누락될 가능성이 있다. 실제 센서 기록을 받기 전에는 이 예시에 맞춰 문턱값이나 판정 규칙을 변경하지 않는다."


def _parse_cell(value: str) -> tuple[Any, bool]:
    text = value.strip()
    if text == "":
        return None, True
    try:
        if any(ch in text for ch in (".", "e", "E")):
            number: int | float = float(text)
        else:
            number = int(text)
    except ValueError:
        raise ValueError(f"숫자가 아닌 값: {value!r}")
    if isinstance(number, float) and not math.isfinite(number):
        raise ValueError(f"유한하지 않은 값: {value!r}")
    return number, False


def parse_sensor_csv(path: str | Path, kind: str) -> dict[str, Any]:
    """IMU 또는 FSR CSV를 UTF-8 BOM/# 주석/빈칸 규칙에 따라 읽는다.

    반환: 원시행 순서, 고유 t_ms별 첫 행, 중복/역순/파싱 오류 보고.
    """
    if kind not in ("imu", "fsr"):
        raise ValueError("kind는 imu 또는 fsr이어야 함")
    expected = IMU_COLUMNS if kind == "imu" else FSR_COLUMNS
    file_path = Path(path)
    raw = file_path.read_bytes()
    had_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    comments_skipped = 0
    blank_lines = 0
    content_lines: list[str] = []
    for line in text.splitlines():
        if line.strip() == "":
            blank_lines += 1
            continue
        if line.lstrip().startswith("#"):
            comments_skipped += 1
            continue
        content_lines.append(line)
    if not content_lines:
        raise ValueError(f"CSV에 헤더/데이터가 없음: {file_path}")
    reader = csv.reader(io.StringIO("\n".join(content_lines)))
    raw_header = next(reader)
    header = [cell.strip() for cell in raw_header]
    if tuple(header) != tuple(expected):
        raise ValueError(f"CSV 헤더가 예상과 다름: {header} (예상 {list(expected)})")
    rows: list[dict[str, Any]] = []
    parse_errors: list[dict[str, Any]] = []
    for line_no, cells in enumerate(reader, start=len(content_lines) - len(content_lines) + 2):
        # 실제 파일 행 번호와 무관하게 content 기준 행 번호를 근사화하기보다는 데이터 행 순번을 함께 남긴다.
        if len(cells) != len(expected):
            parse_errors.append({"row": line_no, "error": f"열 수 불일치: {len(cells)} != {len(expected)}", "raw": cells})
            continue
        try:
            values: dict[str, Any] = {}
            blank_cells: list[str] = []
            zero_cells: list[str] = []
            for name, cell in zip(expected, cells):
                parsed, is_blank = _parse_cell(cell)
                values[name] = parsed
                if is_blank:
                    blank_cells.append(name)
                elif parsed == 0:
                    zero_cells.append(name)
            t_ms = values["t_ms"]
            if t_ms is None:
                parse_errors.append({"row": line_no, "error": "t_ms가 빈칸", "raw": cells})
                continue
            if float(t_ms) < 0:
                parse_errors.append({"row": line_no, "error": "t_ms가 음수", "raw": cells})
                continue
            rows.append({"t_ms": t_ms, "values": values, "blank_cells": blank_cells, "zero_cells": zero_cells, "input_index": len(rows)})
        except ValueError as exc:
            parse_errors.append({"row": line_no, "error": str(exc), "raw": cells})

    # 중복·역순 보고 (처리용으로는 고유 t_ms 첫 행만 사용; 임의 보간/0 채움 없음)
    unique_rows: list[dict[str, Any]] = []
    by_time: dict[float, dict[str, Any]] = {}
    duplicates: list[dict[str, Any]] = []
    for row in rows:
        key = float(row["t_ms"])
        if key in by_time:
            kept = by_time[key]
            duplicates.append(
                {
                    "t_ms": row["t_ms"],
                    "kept_input_index": kept["input_index"],
                    "dropped_input_index": row["input_index"],
                    "same_values": kept["values"] == row["values"],
                }
            )
            continue
        by_time[key] = row
        unique_rows.append(row)
    out_of_order: list[dict[str, Any]] = []
    for prev_row, row in zip(unique_rows, unique_rows[1:]):
        if float(row["t_ms"]) < float(prev_row["t_ms"]):
            out_of_order.append({"previous_t_ms": prev_row["t_ms"], "t_ms": row["t_ms"]})
    sorted_rows = sorted(unique_rows, key=lambda r: float(r["t_ms"]))
    return {
        "path": str(file_path),
        "kind": kind,
        "encoding": "utf-8-sig" if had_bom else "utf-8",
        "had_bom": had_bom,
        "comments_skipped": comments_skipped,
        "blank_lines_skipped": blank_lines,
        "header": header,
        "data_row_count": len(rows),
        "unique_row_count": len(unique_rows),
        "rows": sorted_rows,
        "input_order_rows": unique_rows,
        "duplicates": duplicates,
        "duplicate_count": len(duplicates),
        "out_of_order": out_of_order,
        "out_of_order_detected": bool(out_of_order),
        "parse_errors": parse_errors,
        "zero_cell_count": sum(len(r["zero_cells"]) for r in rows),
        "blank_cell_count": sum(len(r["blank_cells"]) for r in rows),
    }


def merge_imu_fsr(imu_report: dict[str, Any], fsr_report: dict[str, Any]) -> dict[str, Any]:
    """IMU와 FSR를 행 번호가 아니라 같은 t_ms로 대응시킨다. 빈칸은 None, 0은 0으로 보존한다."""
    imu_by_time = {float(r["t_ms"]): r for r in imu_report["rows"]}
    fsr_by_time = {float(r["t_ms"]): r for r in fsr_report["rows"]}
    imu_times = set(imu_by_time)
    fsr_times = set(fsr_by_time)
    all_times = sorted(imu_times | fsr_times)
    imu_only = sorted(imu_times - fsr_times)
    fsr_only = sorted(fsr_times - imu_times)
    timeline: list[dict[str, Any]] = []
    missing_imu_fields: list[dict[str, Any]] = []
    missing_fsr_fields: list[dict[str, Any]] = []
    for key in all_times:
        imu_row = imu_by_time.get(key)
        fsr_row = fsr_by_time.get(key)
        imu_values = imu_row["values"] if imu_row else None
        fsr_values = fsr_row["values"] if fsr_row else None
        t_ms = imu_values["t_ms"] if imu_values is not None else fsr_values["t_ms"]
        imu_fields = {name: (imu_values[name] if imu_values else None) for name in IMU_COLUMNS[1:]}
        if fsr_values is not None:
            heel, ball = fsr_values["fsr_heel"], fsr_values["fsr_ball"]
        else:
            heel, ball = None, None
        missing_imu = [name for name, value in imu_fields.items() if value is None]
        missing_fsr = []
        if heel is None:
            missing_fsr.append("fsr_heel")
        if ball is None:
            missing_fsr.append("fsr_ball")
        if imu_row is not None and missing_imu:
            missing_imu_fields.append({"t_ms": t_ms, "missing_fields": missing_imu, "source": "imu_file"})
        if fsr_row is not None and missing_fsr:
            missing_fsr_fields.append({"t_ms": t_ms, "missing_fields": missing_fsr, "source": "fsr_file"})
        if imu_row is None and fsr_row is not None:
            # FSR만 있는 시각: IMU 결측으로 별도 보고하고 0을 넣지 않는다.
            missing_imu_fields.append({"t_ms": t_ms, "missing_fields": list(IMU_COLUMNS[1:]), "source": "no_imu_at_time"})
        if fsr_row is None and imu_row is not None:
            missing_fsr_fields.append({"t_ms": t_ms, "missing_fields": ["fsr_heel", "fsr_ball"], "source": "no_fsr_at_time"})
        sample9 = [
            t_ms,
            imu_fields["ax"], imu_fields["ay"], imu_fields["az"],
            imu_fields["gx"], imu_fields["gy"], imu_fields["gz"],
            heel, ball,
        ]
        timeline.append(
            {
                "t_ms": t_ms,
                "imu": imu_fields if imu_row is not None else None,
                "fsr_heel": heel,
                "fsr_ball": ball,
                "sample_9": sample9,
                "imu_complete": imu_row is not None and not missing_imu,
                "fsr_complete": fsr_row is not None and not missing_fsr,
                "missing_imu_fields": missing_imu,
                "missing_fsr_fields": missing_fsr,
                "has_imu_file_row": imu_row is not None,
                "has_fsr_file_row": fsr_row is not None,
            }
        )
    return {
        "timeline": timeline,
        "imu_only_times": imu_only,
        "fsr_only_times": fsr_only,
        "missing_imu_fields": missing_imu_fields,
        "missing_fsr_fields": missing_fsr_fields,
        "duplicates": {"imu": imu_report["duplicates"], "fsr": fsr_report["duplicates"]},
        "out_of_order": {"imu": imu_report["out_of_order"], "fsr": fsr_report["out_of_order"]},
        "notes": {
            "blank_vs_zero": "빈칸은 None/결측으로, 실제 0은 0으로 보존한다.",
            "merge_key": "행 번호가 아니라 같은 발·같은 기록의 t_ms로 대응한다.",
        },
    }


def sample9_to_v1_row(sample: list[Any] | tuple[Any, ...]) -> list[Any]:
    """명시적 9칸 samples [t, ax,ay,az,gx,gy,gz,fsr_heel,fsr_ball] → v1 11칸 행 변환.

    t_ms는 경과 시간이므로 1초 묶음의 시작(floor(t/1000)*1000)을 빼 rel_ms로 바꾼다.
    IMU/FSR 결측이나 ADC 범위 밖 값은 0/보간 없이 변환 불가 예외로 남긴다.
    """
    if not isinstance(sample, (list, tuple)) or len(sample) != 9:
        raise ValueError("9칸 sample 배열이어야 함")
    t_ms, ax, ay, az, gx, gy, gz, heel, ball = sample
    if t_ms is None or isinstance(t_ms, bool) or not isinstance(t_ms, (int, float)) or not math.isfinite(float(t_ms)) or float(t_ms) < 0:
        raise ValueError("t_ms_invalid")
    for name, value in (("ax", ax), ("ay", ay), ("az", az), ("gx", gx), ("gy", gy), ("gz", gz)):
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError(f"imu_missing:{name}")
    for name, value in (("fsr_heel", heel), ("fsr_ball", ball)):
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError(f"fsr_missing:{name}")
        if not (FSR_ADC_MIN <= float(value) <= FSR_ADC_MAX):
            raise ValueError(f"pressure_adc_out_of_range:{name}")
    second_start = math.floor(float(t_ms) / 1000.0) * 1000
    rel_ms = t_ms - second_start
    if isinstance(t_ms, float) and float(rel_ms).is_integer():
        rel_ms = int(rel_ms)
    row = [rel_ms, heel, ball, None, None, ax, ay, az, gx, gy, gz]
    errors = validate_row(row)
    if errors:
        raise ValueError("v1_row_invalid: " + "; ".join(errors))
    return row


def v1_row_to_sample9(row: list[Any] | tuple[Any, ...], *, second_start_ms: int = 0) -> list[Any]:
    """v1 11칸 행 → 9칸 sample 역변환(형식 차이를 명시적으로 유지하기 위한 보조 함수)."""
    if not isinstance(row, (list, tuple)) or len(row) != ROW_WIDTH:
        raise ValueError("v1 11칸 행이어야 함")
    return [second_start_ms + row[0], row[5], row[6], row[7], row[8], row[9], row[10], row[1], row[2]]


def convert_to_bundles(timeline: list[dict[str, Any]], side: str) -> list[dict[str, Any]]:
    """t_ms 경과 시간을 1초 묶음으로 나누고, 변환 불가능 행은 별도 보존한다."""
    if side not in ("left", "right"):
        raise ValueError("side는 left 또는 right여야 함")
    groups: dict[int, list[dict[str, Any]]] = {}
    for entry in timeline:
        second_index = int(math.floor(float(entry["t_ms"]) / 1000.0))
        groups.setdefault(second_index, []).append(entry)
    bundles: list[dict[str, Any]] = []
    expected_rel = list(range(0, 1000, SAMPLE_INTERVAL_MS))
    for second_index in sorted(groups):
        second_start_ms = second_index * 1000
        entries = sorted(groups[second_index], key=lambda e: float(e["t_ms"]))
        rows: list[list[Any]] = []
        invalid_rows: list[dict[str, Any]] = []
        samples_9: list[list[Any]] = []
        present_rel: set[int] = set()
        for entry in entries:
            sample9 = entry["sample_9"]
            samples_9.append(sample9)
            rel = entry["t_ms"] - second_start_ms
            if isinstance(rel, float) and float(rel).is_integer():
                rel = int(rel)
            present_rel.add(int(round(float(rel)))) if abs(float(rel) - round(float(rel))) < 1e-9 else None
            try:
                row = sample9_to_v1_row(sample9)
                rows.append(row)
            except ValueError as exc:
                invalid_rows.append(
                    {
                        "t_ms": entry["t_ms"],
                        "rel_ms": rel,
                        "sample_9": sample9,
                        "reason": str(exc),
                        "imu": entry.get("imu"),
                        "fsr_heel": entry.get("fsr_heel"),
                        "fsr_ball": entry.get("fsr_ball"),
                        "missing_imu_fields": entry.get("missing_imu_fields") or [],
                        "missing_fsr_fields": entry.get("missing_fsr_fields") or [],
                    }
                )
        missing_rel = [rel for rel in expected_rel if rel not in present_rel]
        irregular_rel = sorted(rel for rel in present_rel if rel not in expected_rel)
        complete = len(rows) == len(expected_rel) and not invalid_rows and not missing_rel and not irregular_rel
        bundles.append(
            {
                "bundle_index": second_index,
                "second_start_ms": second_start_ms,
                "side": side,
                "expected_row_count": len(expected_rel),
                "valid_row_count": len(rows),
                "invalid_row_count": len(invalid_rows),
                "complete": complete,
                "missing_rel_ms": missing_rel,
                "irregular_rel_ms": irregular_rel,
                "rows": rows,
                "invalid_rows": invalid_rows,
                "samples_9": samples_9,
                "t_ms_min": entries[0]["t_ms"] if entries else None,
                "t_ms_max": entries[-1]["t_ms"] if entries else None,
            }
        )
    return bundles


def check_dual_foot_windows(
    left_bundles: list[dict[str, Any]], right_bundles: list[dict[str, Any]], *, window_seconds: int = 2
) -> dict[str, Any]:
    """양발 공통 2초(또는 지정 초) 구간에서 시각별 유효 12채널 IMU 샘플이 모두 있는지 구조적으로 확인."""
    window_samples = window_seconds * SAMPLE_RATE_HZ
    window_ms = window_seconds * 1000

    def valid_times(bundles: list[dict[str, Any]]) -> set[int]:
        times: set[int] = set()
        for bundle in bundles:
            start = int(bundle["second_start_ms"])
            for rel in range(0, 1000, SAMPLE_INTERVAL_MS):
                # rows에 해당 rel이 있고 IMU 6축이 모두 유효한 경우만 12채널 후보
                if any(int(row[0]) == rel for row in bundle["rows"]):
                    times.add(start + rel)
        return times

    left_times = valid_times(left_bundles)
    right_times = valid_times(right_bundles)
    common = sorted(left_times & right_times)
    windows: list[dict[str, Any]] = []
    if common:
        last_start = common[-1] - (window_samples - 1) * SAMPLE_INTERVAL_MS
        # 서버의 1초 묶음 경계(1000ms)에 맞춘 2초 창만 확인한다.
        first_start = int(math.ceil(float(common[0]) / 1000.0) * 1000)
        for start in range(first_start, last_start + 1, 1000):
            needed = [start + i * SAMPLE_INTERVAL_MS for i in range(window_samples)]
            if all(t in left_times and t in right_times for t in needed):
                windows.append(
                    {
                        "start_ms": start,
                        "end_ms": start + window_ms - SAMPLE_INTERVAL_MS,
                        "samples_per_foot": window_samples,
                        "valid_12ch_samples": window_samples,
                    }
                )
    return {
        "window_seconds": window_seconds,
        "required_samples_per_foot": window_samples,
        "left_valid_times": len(left_times),
        "right_valid_times": len(right_times),
        "common_window_count": len(windows),
        "windows": windows,
        "ready": bool(windows),
        "note": "양발 각각 50Hz·요청 창 길이의 모든 시각에 유효한 6축 IMU가 있어야 12채널(양발 12채널) 공통 창으로 판단한다. 이 확인은 구조 검증이며 모델 추론은 dry-run에서 실행하지 않는다.",
    }


def _gyro_magnitude_rad_s(gx: Any, gy: Any, gz: Any) -> float:
    vals = [float(v) / GYRO_LSB_PER_DPS for v in (gx, gy, gz)]
    rad = [v * math.pi / 180.0 for v in vals]
    return math.sqrt(sum(v * v for v in rad))


def diagnose_step_compatibility(imu_report: dict[str, Any], fsr_report: dict[str, Any]) -> dict[str, Any]:
    """첫 각속도 >0.5rad/s 시각과 발볼 압력 하강 시각을 진단만 한다(규칙 변경 금지)."""
    fsr_by_time = {float(r["t_ms"]): r for r in fsr_report["rows"]}
    imu_by_time = {float(r["t_ms"]): r for r in imu_report["rows"]}
    ball_drop_time = None
    ball_high_seen = False
    for row in sorted(fsr_report["rows"], key=lambda r: float(r["t_ms"])):
        ball = row["values"]["fsr_ball"]
        if ball is None:
            continue
        if float(ball) >= 500.0:
            ball_high_seen = True
        elif ball_high_seen and float(ball) <= 100.0:
            ball_drop_time = row["t_ms"]
            break
    gyro_first = None
    gyro_mag = None
    for row in sorted(imu_report["rows"], key=lambda r: float(r["t_ms"])):
        vals = row["values"]
        if any(vals[name] is None for name in ("gx", "gy", "gz")):
            continue
        mag = _gyro_magnitude_rad_s(vals["gx"], vals["gy"], vals["gz"])
        if mag > 0.5:
            gyro_first = row["t_ms"]
            gyro_mag = mag
            break
    drop_val = fsr_by_time[float(ball_drop_time)]["values"]["fsr_ball"] if ball_drop_time is not None and float(ball_drop_time) in fsr_by_time else None
    gap = (float(gyro_first) - float(ball_drop_time)) if (gyro_first is not None and ball_drop_time is not None) else None
    near_vals = {}
    for t_ms in (680, 700, 720):
        row = fsr_by_time.get(float(t_ms))
        if row is not None:
            near_vals[str(t_ms)] = row["values"]["fsr_ball"]
    gyro_at_700 = None
    if 700.0 in imu_by_time:
        v = imu_by_time[700.0]["values"]
        if all(v[name] is not None for name in ("gx", "gy", "gz")):
            gyro_at_700 = _gyro_magnitude_rad_s(v["gx"], v["gy"], v["gz"])
    return {
        "diagnostic_only": True,
        "threshold_0_5_rad_s": 0.5,
        "fsr_ball_high_threshold_adc": 500.0,
        "fsr_ball_drop_near_zero_threshold_adc": 100.0,
        "fsr_ball_drop_time_ms": ball_drop_time,
        "fsr_ball_drop_adc": drop_val,
        "fsr_ball_values_around": near_vals,
        "gyro_magnitude_at_700ms_rad_s": gyro_at_700,
        "gyro_magnitude_at_first_above_0_5_rad_s": gyro_mag,
        "gyro_first_above_0_5_rad_s_ms": gyro_first,
        "gap_ms": gap,
        "within_contact_under_literal_rule": (gap is not None and gap <= 0),
        "warning": GAP_WARNING,
        "note": "진단용 수치이며 서버의 접촉·각속도 문턱값이나 걸음 판정 규칙을 변경하지 않았다. FSR 원시 ADC에는 현장 보정이 없으므로 압력 문턱값을 이 예시 값으로 확정하지 않는다.",
    }


def unit_preview(timeline: list[dict[str, Any]]) -> dict[str, Any]:
    first = next((e for e in timeline if e["imu_complete"]), None)
    if first is None:
        return {"performed": False, "reason": "valid_imu_row_not_found"}
    imu = first["imu"]
    accel_g = [[float(imu["ax"]) / ACCEL_LSB_PER_G, float(imu["ay"]) / ACCEL_LSB_PER_G, float(imu["az"]) / ACCEL_LSB_PER_G]]
    gyro_dps = [[float(imu["gx"]) / GYRO_LSB_PER_DPS, float(imu["gy"]) / GYRO_LSB_PER_DPS, float(imu["gz"]) / GYRO_LSB_PER_DPS]]
    accel_common, gyro_common = mpu6050_to_common(accel_g, gyro_dps)
    return {
        "performed": True,
        "t_ms": first["t_ms"],
        "raw_accel_lsb": [imu["ax"], imu["ay"], imu["az"]],
        "raw_gyro_lsb": [imu["gx"], imu["gy"], imu["gz"]],
        "accelerometer_lsb_per_g": ACCEL_LSB_PER_G,
        "gyro_lsb_per_dps": GYRO_LSB_PER_DPS,
        "accel_mps2": [float(v) for v in accel_common[0]],
        "gyro_rad_s": [float(v) for v in gyro_common[0]],
        "formula": "ax,ay,az / 4096 × 9.80665 (m/s², 중력 포함), gx,gy,gz / 65.5 × π/180 (rad/s), 서버에서 1회만 변환",
        "metadata_for_packet": dict(PACKET_METADATA),
        "firmware_calibration": "unknown",
        "calibration_note": "펌웨어 보정 여부는 예시 파일에 없으므로 imu_calibrated=true로 단정하지 않는다. 실제 펌웨어 담당자 확인 후 결정한다.",
    }


def analyze_record(
    imu_path: str | Path,
    fsr_path: str | Path,
    *,
    side: str = "left",
    right_imu_path: str | Path | None = None,
    right_fsr_path: str | Path | None = None,
    include_rows: bool = True,
) -> dict[str, Any]:
    """CSV 두 파일을 읽어 v1 변환·결측·품질·호환성 dry-run 보고서를 만든다(네트워크/DB/모델 미실행)."""
    if side not in ("left", "right"):
        raise ValueError("side는 left 또는 right여야 함")
    imu_report = parse_sensor_csv(imu_path, "imu")
    fsr_report = parse_sensor_csv(fsr_path, "fsr")
    merged = merge_imu_fsr(imu_report, fsr_report)
    bundles = convert_to_bundles(merged["timeline"], side)
    valid_total = sum(b["valid_row_count"] for b in bundles)
    invalid_total = sum(b["invalid_row_count"] for b in bundles)
    times = [float(e["t_ms"]) for e in merged["timeline"]]
    intervals = [round(b - a, 6) for a, b in zip(times, times[1:])]
    interval_issues = [
        {"from_t_ms": times[i], "to_t_ms": times[i + 1], "interval_ms": intervals[i]}
        for i in range(len(intervals))
        if abs(intervals[i] - SAMPLE_INTERVAL_MS) > 1e-6
    ]
    stride = {str(b["bundle_index"]): b["valid_row_count"] for b in bundles}
    full_valid = valid_total
    first_row = None
    for bundle in bundles:
        if bundle["rows"]:
            first_row = bundle["rows"][0]
            break
    duration_ms = (times[-1] - times[0]) if times else 0.0
    metadata = dict(PACKET_METADATA)
    result: dict[str, Any] = {
        "mode": "dry_run_offline_only",
        "network_requests_sent": 0,
        "presentation_db_written": False,
        "model_inference_performed": False,
        "side": side,
        "input_files": {"imu": str(imu_path), "fsr": str(fsr_path)},
        "synthetic_or_unverified_note": "입력 CSV는 형식 검증용 예시일 수 있으며 실측 데이터 등록·학습·성능 평가·일별 기준선에 사용하지 않는다.",
        "file_reports": {
            "imu": {k: imu_report[k] for k in ("encoding", "had_bom", "comments_skipped", "data_row_count", "unique_row_count", "duplicate_count", "duplicates", "out_of_order_detected", "out_of_order", "parse_errors", "zero_cell_count", "blank_cell_count")},
            "fsr": {k: fsr_report[k] for k in ("encoding", "had_bom", "comments_skipped", "data_row_count", "unique_row_count", "duplicate_count", "duplicates", "out_of_order_detected", "out_of_order", "parse_errors", "zero_cell_count", "blank_cell_count")},
        },
        "time_quality": {
            "start_ms": times[0] if times else None,
            "end_ms": times[-1] if times else None,
            "duration_ms": duration_ms,
            "sample_interval_ms": SAMPLE_INTERVAL_MS,
            "sample_rate_hz": SAMPLE_RATE_HZ,
            "interval_issue_count": len(interval_issues),
            "interval_issues": interval_issues,
        },
        "merge": {
            "both_file_times_count": sum(1 for e in merged["timeline"] if e["has_imu_file_row"] and e["has_fsr_file_row"]),
            "imu_only_times": merged["imu_only_times"],
            "fsr_only_times": merged["fsr_only_times"],
            "missing_imu_fields": merged["missing_imu_fields"],
            "missing_fsr_fields": merged["missing_fsr_fields"],
            "duplicates": merged["duplicates"],
            "out_of_order": merged["out_of_order"],
            "zero_cell_count": imu_report["zero_cell_count"] + fsr_report["zero_cell_count"],
            "blank_cell_count": imu_report["blank_cell_count"] + fsr_report["blank_cell_count"],
            "notes": merged["notes"],
        },
        "sample9_format": {"columns": list(SAMPLE9_COLUMNS), "row_width": 9},
        "v1_format": {"columns": list(V1_COLUMNS), "row_width": ROW_WIDTH, "reserved_indices": [3, 4]},
        "packet_metadata": metadata,
        "packet_metadata_note": "실제 Wi-Fi 요청 전체 본문 규격은 아직 확인되지 않아 이번 단계에서는 변환 모듈의 제안 메타데이터로만 둔다. imu_calibrated는 펌웨어 확인 전 확정하지 않는다.",
        "bundle_valid_row_counts": stride,
        "valid_row_count": valid_total,
        "invalid_row_count": invalid_total,
        "first_converted_row": first_row,
        "unit_preview": unit_preview(merged["timeline"]),
        "step_compatibility": diagnose_step_compatibility(imu_report, fsr_report),
        "server_packet_roadmap": {
            "t0_ms": None,
            "t0_ms_generated": False,
            "ready_for_live_packet": False,
            "note": "t_ms는 기록 시작 이후 경과 시간이다. 공통 절대 시작 시각(t0_ms)이 없으면 Unix 기준 t0_ms를 임의로 만들지 않는다. 보드별 부팅 후 경과 시간이 같다는 것만으로 좌우 시간 동기화가 확인됐다고 판단하지 않는다.",
        },
        "warnings": [
            "이 파일들은 형식 설명용 합성 예시일 수 있으므로 실측 등록·학습·성능 평가·일별 기준선에 사용하지 않는다.",
            "IMU 결측 행(예: t_ms=740)은 v1 필수 칸 null 금지 때문에 변환 불가 행으로 보존하며 0/보간/시간 이동으로 채우지 않는다.",
            "좌우 공통 절대 시각이 없으므로 이 변환 결과만으로 실제 서버 t0_ms를 만들지 않는다.",
            "압력값을 kgf/체중으로 환산하지 않는다.",
            GAP_WARNING,
        ],
    }
    if include_rows:
        result["bundles"] = bundles
    else:
        result["bundles"] = [
            {
                "bundle_index": b["bundle_index"],
                "second_start_ms": b["second_start_ms"],
                "complete": b["complete"],
                "valid_row_count": b["valid_row_count"],
                "invalid_row_count": b["invalid_row_count"],
                "missing_rel_ms": b["missing_rel_ms"],
                "invalid_rows": b["invalid_rows"],
            }
            for b in bundles
        ]

    # 양발 공통 2초/12채널 구조 확인 (오른발 파일이 함께 제공된 경우에만)
    if right_imu_path and right_fsr_path:
        right_imu = parse_sensor_csv(right_imu_path, "imu")
        right_fsr = parse_sensor_csv(right_fsr_path, "fsr")
        right_merged = merge_imu_fsr(right_imu, right_fsr)
        right_bundles = convert_to_bundles(right_merged["timeline"], "right")
        dual = check_dual_foot_windows(bundles, right_bundles, window_seconds=2)
        result["two_foot"] = {
            "feet_present": sorted({side, "right" if side == "left" else "left"}),
            "two_foot_ready": dual["ready"],
            "window_check": dual,
            "cnn_lstm_dual_foot_inference": {"performed": False, "reason": "dry_run_only_not_executed"},
            "left_right_asymmetry": {"performed": False, "reason": "dry_run_only_not_executed"},
        }
    else:
        missing = "right" if side == "left" else "left"
        result["two_foot"] = {
            "feet_present": [side],
            "two_foot_ready": False,
            "window_check": {"ready": False, "reason": f"missing_{missing}_foot_files"},
            "cnn_lstm_dual_foot_inference": {"performed": False, "reason": f"missing_{missing}_foot_files"},
            "left_right_asymmetry": {"performed": False, "reason": f"missing_{missing}_foot_files"},
        }
    result["thirty_second_analysis"] = {
        "performed": False,
        "reason": "recording_shorter_than_30s" if duration_ms < 30_000 else "not_run_dry_run_only_separate_30s_pipeline",
        "note": "30초 특징 요약, CNN-LSTM 2초 추론, 28일 개인별 기준선은 각각 별도 목적이며 이 dry-run은 기존 계산 주기를 덮어쓰지 않는다.",
    }
    result["safety_notes"] = [
        "기울기만으로 실제 낙상을 판정하거나 모의 알림을 자동 실행하지 않는다.",
        "이번 단계는 CSV와 9칸 배열 변환·검증 모듈과 dry-run뿐이며 신규 외부 경로·인증 우회 경로를 추가하지 않는다.",
    ]
    return result

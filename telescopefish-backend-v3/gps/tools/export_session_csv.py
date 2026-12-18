#!/usr/bin/env python3
"""8014 시험 서버 DB에서 좌우 슬리퍼 수집 CSV와 세션 메타데이터를 내보낸다.

- 실측 데이터가 없으면 빈 CSV와 0건 메타데이터만 만든다. 값을 지어내지 않는다.
- 실제 보드 시험인지 합성 시험인지는 `--origin`으로 사람이 명시한다.
- 원시 MPU 값(±8g 4096 LSB/g, ±500°/s 65.5 LSB/(°/s))과 환산값을 함께 쓰고,
  보정 여부는 `uncalibrated_raw`(펌웨어 1.0.0 원시값, 실기기 설정 미검증)로 표시한다.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

ACCEL_LSB_PER_G = 4096.0
GYRO_LSB_PER_DPS = 65.5
G0 = 9.80665
BASE_COLS = [
    "side", "device_id", "boot", "seq", "clock", "time_basis", "t0_ms", "received_at_ms", "t_ms", "epoch_ms_est",
    "phase", "ax_raw", "ay_raw", "az_raw", "gx_raw", "gy_raw", "gz_raw", "fsr_heel", "fsr_ball",
    "ax_mps2", "ay_mps2", "az_mps2", "gx_dps", "gy_dps", "gz_dps", "imu_valid", "heel_saturated", "ball_saturated",
]


def load_phases(path: str | None) -> list[dict]:
    if not path:
        return []
    phases = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            try:
                start = int(float(row["start_epoch_ms"]))
                end = int(float(row["end_epoch_ms"]))
            except (KeyError, TypeError, ValueError):
                continue
            if not row.get("phase") or end <= start:
                continue
            phases.append({
                "phase": row["phase"].strip(), "start_epoch_ms": start, "end_epoch_ms": end,
                "action_expected": (row.get("action_expected") or "").strip(),
                "right_total_contacts": (row.get("right_total_contacts") or "").strip(),
                "total_steps_both_feet": (row.get("total_steps_both_feet") or "").strip(),
                "ball_max_without_load": (row.get("ball_max_without_load") or "").strip(),
            })
    return sorted(phases, key=lambda x: x["start_epoch_ms"])


def phase_at(phases: list[dict], epoch_ms: int) -> str:
    for ph in phases:
        if ph["start_epoch_ms"] <= epoch_ms < ph["end_epoch_ms"]:
            return ph["phase"]
    return ""


def export_db(db_path: Path, out_dir: Path, origin: str, observer_csv: str | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    phases = load_phases(observer_csv)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT device_id, elder_id, side, boot, seq, t0_ms, clock, received_at_ms, sample_count, last_t_ms, "
        "time_basis, samples_json, alert_type, minute_json, rate_ok FROM batches ORDER BY side, received_at_ms, id"
    ).fetchall()
    con.close()

    side_files: dict[str, list[dict]] = {"L": [], "R": []}
    stats: dict[str, dict] = {
        "L": {"batches": 0, "samples": 0, "imu_missing_rows": 0, "heel_saturated": 0, "ball_saturated": 0, "complete_imu": 0},
        "R": {"batches": 0, "samples": 0, "imu_missing_rows": 0, "heel_saturated": 0, "ball_saturated": 0, "complete_imu": 0},
    }
    phase_stats: dict[str, dict] = defaultdict(lambda: {"samples": 0, "imu_missing_rows": 0, "heel_saturated": 0, "ball_saturated": 0, "ball_all_max": True, "has_ball": False})
    time_bases: dict[str, set] = {"L": set(), "R": set()}
    first_last: dict[str, list] = {"L": [], "R": []}

    for b in rows:
        side = b["side"]
        if side not in side_files:
            continue
        samples = json.loads(b["samples_json"])
        last_t = int(b["last_t_ms"])
        t0 = int(b["t0_ms"])
        basis = b["time_basis"]
        time_bases[side].add(basis)
        stats[side]["batches"] += 1
        for s in samples:
            t = int(s[0]); imu = s[1:7]; heel = int(s[7]); ball = int(s[8])
            valid = all(v is not None for v in imu)
            if basis == "ntp":
                epoch_ms = t0 + t
            else:
                # uptime/수신 시각 근사: 마지막 행이 수신 시각이 되도록 상대 시각을 뒤로 배치한다.
                epoch_ms = int(b["received_at_ms"]) - (last_t - t)
            phase = phase_at(phases, epoch_ms)
            stats[side]["samples"] += 1
            if valid:
                ax, ay, az, gx, gy, gz = [int(v) for v in imu]
                stats[side]["complete_imu"] += 1
                conv = [ax / ACCEL_LSB_PER_G * G0, ay / ACCEL_LSB_PER_G * G0, az / ACCEL_LSB_PER_G * G0,
                        gx / GYRO_LSB_PER_DPS, gy / GYRO_LSB_PER_DPS, gz / GYRO_LSB_PER_DPS]
            else:
                ax = ay = az = gx = gy = gz = None
                conv = [None] * 6
                stats[side]["imu_missing_rows"] += 1
            heel_sat = heel >= 4095
            ball_sat = ball >= 4095
            if heel_sat: stats[side]["heel_saturated"] += 1
            if ball_sat: stats[side]["ball_saturated"] += 1
            first_last[side].append(epoch_ms)
            if phase:
                ps = phase_stats[phase]
                ps["samples"] += 1
                if not valid: ps["imu_missing_rows"] += 1
                if heel_sat: ps["heel_saturated"] += 1
                if ball_sat: ps["ball_saturated"] += 1
                ps["has_ball"] = True
                if ball != 4095:
                    ps["ball_all_max"] = False
            side_files[side].append({
                "side": side, "device_id": b["device_id"], "boot": b["boot"], "seq": b["seq"], "clock": b["clock"],
                "time_basis": basis, "t0_ms": t0, "received_at_ms": b["received_at_ms"], "t_ms": t, "epoch_ms_est": epoch_ms,
                "phase": phase,
                "ax_raw": ax, "ay_raw": ay, "az_raw": az, "gx_raw": gx, "gy_raw": gy, "gz_raw": gz,
                "fsr_heel": heel, "fsr_ball": ball,
                "ax_mps2": conv[0], "ay_mps2": conv[1], "az_mps2": conv[2],
                "gx_dps": conv[3], "gy_dps": conv[4], "gz_dps": conv[5],
                "imu_valid": 1 if valid else 0, "heel_saturated": 1 if heel_sat else 0, "ball_saturated": 1 if ball_sat else 0,
            })

    for side, fname in (("L", "slipper_left.csv"), ("R", "slipper_right.csv")):
        with open(out_dir / fname, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=BASE_COLS)
            writer.writeheader()
            for r in side_files[side]:
                writer.writerow(r)

    phases_out = []
    for ph in phases:
        p = dict(ph)
        ps = phase_stats.get(ph["phase"])
        if ps is None:
            p.update({"samples": 0, "imu_missing_rows": 0, "heel_saturated": 0, "ball_saturated": 0, "no_load_ball_always_max": None})
        else:
            p.update({
                "samples": ps["samples"], "imu_missing_rows": ps["imu_missing_rows"],
                "heel_saturated": ps["heel_saturated"], "ball_saturated": ps["ball_saturated"],
                "heel_saturation_pct": round(100.0 * ps["heel_saturated"] / ps["samples"], 2) if ps["samples"] else None,
                "ball_saturation_pct": round(100.0 * ps["ball_saturated"] / ps["samples"], 2) if ps["samples"] else None,
                "no_load_ball_always_max": bool(ps["ball_all_max"]) if ph["phase"].lower().startswith("no_load") and ps["samples"] else None,
            })
        phases_out.append(p)

    summary = {
        "origin": origin,
        "note": "실제 보드 실측은 origin=real_device, 테스트 주입은 synthetic_test, 비어 있으면 수신 0건입니다. 값이 없으면 임의로 채우지 않습니다.",
        "calibration": "uncalibrated_raw: MPU-6050 ±8g/±500°/s 원시 정수. 실제 펌웨어 설정·축·offset은 실기기에서 확인 필요",
        "units": {"accel_raw": "LSB (4096 LSB/g)", "gyro_raw": "LSB (65.5 LSB/(deg/s))", "accel_converted": "m/s^2 (raw/4096*9.80665)", "gyro_converted": "deg/s (raw/65.5)", "fsr": "ADC 0..4095 (12-bit, saturation>=4095)", "time": "epoch ms (ntp=t0+t, receive_time_est=received_at-(last_t-t))"},
        "db_path": str(db_path),
        "observer_csv": observer_csv,
        "sides": {},
        "phases": phases_out,
        "no_load_ball_max_note": "phase 이름이 no_load로 시작하고 샘플이 있을 때만 no_load_ball_always_max를 계산합니다. 무부하에서 발볼이 계속 4095면 true로 표시됩니다.",
    }
    for side in ("L", "R"):
        st = stats[side]
        s = st["samples"]
        summary["sides"][side] = {
            "batches": st["batches"], "samples": s,
            "imu_missing_rows": st["imu_missing_rows"], "imu_missing_pct": round(100.0 * st["imu_missing_rows"] / s, 2) if s else None,
            "heel_saturation_pct": round(100.0 * st["heel_saturated"] / s, 2) if s else None,
            "ball_saturation_pct": round(100.0 * st["ball_saturated"] / s, 2) if s else None,
            "time_bases": sorted(time_bases[side]),
            "first_epoch_ms_est": min(first_last[side]) if first_last[side] else None,
            "last_epoch_ms_est": max(first_last[side]) if first_last[side] else None,
        }
    (out_dir / "session_meta.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="8014 시험 DB에서 좌우 슬리퍼 CSV·세션 메타 내보내기")
    ap.add_argument("--db", default=str(Path(__file__).resolve().parents[1] / "var" / "gps_test.db"))
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--origin", choices=["real_device", "synthetic_test", "unspecified"], default="unspecified")
    ap.add_argument("--observer-csv", default=None)
    args = ap.parse_args()
    summary = export_db(Path(args.db), Path(args.out_dir), args.origin, args.observer_csv)
    print(json.dumps({"origin": summary["origin"], "sides": summary["sides"], "out_dir": str(Path(args.out_dir).resolve())}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

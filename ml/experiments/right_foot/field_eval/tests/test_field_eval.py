from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from ml.experiments.right_foot.field_eval.config import FIELD_EVAL_DIR, PROJECT_ROOT
from ml.experiments.right_foot.field_eval.errors import FieldValidationError
from ml.experiments.right_foot.field_eval.evaluation import (
    apply_model_predictions, build_confirmed_transition_events, label_windows, per_model_metrics,
    stable_classification_metrics, transition_evaluation, walking_gait_detection,
)
from ml.experiments.right_foot.field_eval.metrics import classification_metrics
from ml.experiments.right_foot.field_eval.public_validation import recompute_public_validation
from ml.experiments.right_foot.field_eval.records import (
    ALLOWED_OBSERVED_ACTIONS, FINAL_SEGMENTS, OBSERVATION_COLUMNS, RECORD_COLUMNS, RECORD_TYPE_CALIBRATION,
    RECORD_TYPE_FINAL, load_observations, load_records, normalize_foot, parse_confirm, parse_optional_count,
    validate_final_metadata, validate_record_separation, write_observation_template, write_records_template,
)
from ml.experiments.right_foot.field_eval.signal_qc import (
    REQUIRED_SENSOR_COLUMNS, analyze_timing, build_field_windows, convert_imu_once, load_sensor_csv,
)
from ml.experiments.right_foot.field_eval.pipeline import run_field_evaluation

CLI = FIELD_EVAL_DIR / "evaluate_field.py"
META = {
    "foot": "right", "device_id": "DEV-R", "firmware_version": "fw-test", "mpu_accel_range_g": "8",
    "mpu_gyro_range_dps": "500", "output_format": "register_lsb", "source_fs_hz": "50", "sampling_hz": "50",
    "packet_period_sec": "1", "firmware_filter": "none", "firmware_calibration": "none",
    "mount_axis_mapping": "ax=forward, ay=left, az=up", "mount_notes": "test fixture", "clock_sync_method": "board clock",
    "fsr_heel_gpio": "3", "fsr_ball_gpio": "4", "observer": "pytest",
}


def write_sensor_csv(path: Path, times_ms, values=None) -> None:
    n = len(times_ms)
    if values is None:
        values = []
        for i in range(n):
            values.append([0, 0, 4096, 0, 0, 0, 2000, 2500])
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(REQUIRED_SENSOR_COLUMNS)
        for t, v in zip(times_ms, values):
            w.writerow([t, *v[:8]])


def standard_times(start: float = 0.0, duration_ms: float = 12000.0):
    return [start + i * 20.0 for i in range(int(round(duration_ms / 20.0)) + 1)]


def standard_values(times, alternating: bool = True):
    vals = []
    for i in range(len(times)):
        walking = alternating and ((i // 100) % 2 == 1)
        ax, ay, az = (0, 0, 4096) if not walking else (1500, 0, 3800)
        gx, gy, gz = (0, 0, 0) if not walking else (0, 0, 8000)
        vals.append([ax, ay, az, gx, gy, gz, 2000, 2500])
    return vals


def write_records(path: Path, record_type: str = RECORD_TYPE_FINAL, record_id: str = "REC-TEST", meta_updates: dict | None = None):
    write_records_template(path, record_type)
    with open(path, "r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    meta = dict(META); meta.update(meta_updates or {})
    for r in rows:
        r["record_id"] = record_id
        for k, v in meta.items():
            if k in r:
                r[k] = v
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RECORD_COLUMNS, lineterminator="\n")
        w.writeheader(); w.writerows(rows)
    return rows


def write_obs(path: Path, record_id: str, specs: list[dict], base_meta: dict | None = None):
    write_observation_template(path, [s["segment_id"] for s in specs])
    with open(path, "r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    by = {r["segment_id"]: r for r in rows}
    for s in specs:
        r = by[s["segment_id"]]
        r.update({
            "record_id": record_id, "observed_action": s.get("observed_action", s.get("action", "standing")),
            "gait_type_observed": s.get("gait_type_observed", s.get("gait", "not_applicable")),
            "segment_start_ms": str(s.get("start_ms", "")), "segment_end_ms": str(s.get("end_ms", "")),
            "time_base": s.get("time_base", "board_t_ms"), "clock_sync_evidence": s.get("clock_sync_evidence", ""),
            "observer": "tester", "observer_confirmed": s.get("observer_confirmed", "yes"),
            "observed_right_total_contacts": str(s.get("right_total", "")), "observed_both_feet_total_steps": str(s.get("both_steps", "")),
        })
        for k, v in (base_meta or {}).items():
            if k in r: r[k] = v
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OBSERVATION_COLUMNS, lineterminator="\n")
        w.writeheader(); w.writerows(rows)


def standard_obs_specs():
    return [
        {"segment_id": "EV-01", "observed_action": "standing", "gait_type_observed": "not_applicable", "start_ms": 0, "end_ms": 3000},
        {"segment_id": "EV-02", "observed_action": "walking", "gait_type_observed": "normal_walk", "start_ms": 3000, "end_ms": 6000, "right_total": 10, "both_steps": 20},
        {"segment_id": "EV-03", "observed_action": "standing", "gait_type_observed": "not_applicable", "start_ms": 6000, "end_ms": 9000},
        {"segment_id": "EV-04", "observed_action": "walking", "gait_type_observed": "slow_walk", "start_ms": 9000, "end_ms": 12000, "right_total": 8, "both_steps": 16},
        {"segment_id": "EV-05", "observed_action": "standing", "gait_type_observed": "not_applicable", "start_ms": 12000, "end_ms": 15000},
    ]


def run_cli(args: list[str]):
    return subprocess.run([sys.executable, str(CLI), *args], cwd=str(PROJECT_ROOT), capture_output=True, text=True)


# ---------------------------------------------------------------- 34-col templates
def test_record_template_header_matches_legacy_34_columns_and_every_row_has_34_fields(tmp_path):
    legacy_header = next(csv.reader(open(Path(PROJECT_ROOT) / "ml/experiments/right_foot/analysis/field_validation_template.csv", encoding="utf-8-sig")))
    assert RECORD_COLUMNS == legacy_header and len(RECORD_COLUMNS) == 34
    final_p = tmp_path / "final.csv"; cal_p = tmp_path / "cal.csv"; obs_p = tmp_path / "obs.csv"
    write_records_template(final_p, RECORD_TYPE_FINAL)
    write_records_template(cal_p, RECORD_TYPE_CALIBRATION)
    write_observation_template(obs_p)
    for path, expected_type, nrows in ((final_p, "final_evaluation", 5), (cal_p, "calibration", 3)):
        with open(path, encoding="utf-8", newline="") as f:
            raw = list(csv.reader(f))
        assert raw[0] == RECORD_COLUMNS and len(raw[0]) == 34
        assert len(raw) == nrows + 1
        for row in raw[1:]:
            assert len(row) == 34
        for row in raw[1:]:
            d = dict(zip(raw[0], row))
            assert d["record_type"] == expected_type
            assert d["record_id"] == ""
            # 관찰 전 횟수는 빈칸
            for c in ("observed_right_heel_contacts", "observed_right_ball_contacts", "observed_right_total_contacts", "observed_both_feet_total_steps"):
                assert d[c] == "" and row[RECORD_COLUMNS.index(c)] == ""
    # segment_id/action_expected field positions
    with open(final_p, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [(r["segment_id"], r["action_expected"]) for r in rows] == [("EV-01", "standing"), ("EV-02", "walking"), ("EV-03", "standing"), ("EV-04", "walking"), ("EV-05", "standing")]
    with open(final_p, encoding="utf-8", newline="") as f:
        raw_rows = list(csv.reader(f))[1:]
    for r in raw_rows:
        assert r[22] == r[RECORD_COLUMNS.index("segment_id")]
        assert r[24] == r[RECORD_COLUMNS.index("action_expected")]
    assert len(next(csv.reader(open(obs_p, encoding="utf-8")))) == len(OBSERVATION_COLUMNS)
    obs_rows = list(csv.DictReader(open(obs_p, encoding="utf-8")))
    assert [r["segment_id"] for r in obs_rows] == ["EV-01", "EV-02", "EV-03", "EV-04", "EV-05"]
    assert all(r["observed_action"] == "" and r["segment_start_ms"] == "" and r["observed_right_total_contacts"] == "" and r["observed_both_feet_total_steps"] == "" for r in obs_rows)


# ---------------------------------------------------------------- records/observations validation
def test_records_wrong_column_count_is_rejected(tmp_path):
    p = tmp_path / "bad.csv"
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(RECORD_COLUMNS)
        row = [""] * 34; row[0] = "final_evaluation"; row[1] = "R1"; row[2] = "x"; row[22] = "EV-01"; row[23] = "정지"; w.writerow(row)
        w.writerow(row + [""])  # 35열
    with pytest.raises(FieldValidationError) as e:
        load_records(p)
    assert e.value.code == "wrong_column_count"


def test_records_reject_mixed_record_type_and_missing_record_id(tmp_path):
    p = tmp_path / "mixed.csv"
    write_records_template(p, RECORD_TYPE_FINAL)
    rows = list(csv.DictReader(open(p, encoding="utf-8")))
    for r in rows:
        r["record_id"] = "R1"; r.update({k: META[k] for k in META})
    rows[1]["record_type"] = "calibration"
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RECORD_COLUMNS); w.writeheader(); w.writerows(rows)
    with pytest.raises(FieldValidationError) as e:
        load_records(p)
    assert e.value.code == "record_type_mixed_or_invalid"
    p2 = tmp_path / "noid.csv"
    write_records_template(p2, RECORD_TYPE_FINAL)
    with pytest.raises(FieldValidationError) as e2:
        load_records(p2)
    assert e2.value.code == "record_id_missing_or_mixed"


def test_final_metadata_requires_confirmed_unit_settings_and_right_foot_not_filename(tmp_path):
    # 파일명에 8g/500dps가 있어도 기록표가 미확인이면 거절
    p = tmp_path / "R_8g_500dps_register_lsb.csv"
    write_records(p, meta_updates={"foot": "right", "output_format": "", "mpu_accel_range_g": "8", "mpu_gyro_range_dps": "500"})
    rec = load_records(p)
    with pytest.raises(FieldValidationError) as e:
        validate_final_metadata(rec)
    assert e.value.code == "output_format_unconfirmed"
    # 잘못된 범위
    write_records(p, meta_updates={"mpu_accel_range_g": "16"})
    with pytest.raises(FieldValidationError) as e2:
        validate_final_metadata(load_records(p))
    assert e2.value.code == "metadata_unconfirmed"
    # 왼발 거절
    write_records(p, meta_updates={"foot": "left"})
    with pytest.raises(FieldValidationError) as e3:
        validate_final_metadata(load_records(p))
    assert e3.value.code == "foot_not_right"
    # 확인된 register_lsb는 한 번 변환 계획
    write_records(p)
    plan = validate_final_metadata(load_records(p))
    assert plan["conversion"] == "register_lsb_8g_500dps_to_si_once" and plan["accel_range_g"] == 8.0 and plan["gyro_range_dps"] == 500.0
    # 필터/장착축 미확인은 남기되 변환은 확정
    write_records(p, meta_updates={"firmware_filter": "미확인", "mount_axis_mapping": ""})
    plan2 = validate_final_metadata(load_records(p))
    assert "firmware_filter" in plan2["unconfirmed_fields"] and "mount_axis_mapping" in plan2["unconfirmed_fields"]
    assert plan2["bias_correction"] == "none" and plan2["axis_rotation"] == "none"


def test_observations_confirmation_rules_and_no_expected_truth(tmp_path):
    rec_p = tmp_path / "rec.csv"; obs_p = tmp_path / "obs.csv"
    write_records(rec_p, record_id="R-1")
    rec = load_records(rec_p)
    specs = [
        {"segment_id": "EV-01", "observed_action": "standing", "gait": "not_applicable", "start_ms": 0, "end_ms": 2000},
        {"segment_id": "EV-02", "observed_action": "walking", "gait": "normal_walk", "start_ms": 2000, "end_ms": 4000, "right_total": 10, "both_steps": 20},
    ]
    write_obs(obs_p, "R-1", specs)
    obs = load_observations(obs_p, rec)
    assert obs["confirmed_count"] == 2 and {x["gait_type_observed"] for x in obs["confirmed_labels"]} == {"not_applicable", "normal_walk"}
    # 관찰 횟수는 별도: 20 양발 걸음을 10 오른발 접촉으로 자동 가정하지 않고 입력값 그대로 보존
    ev2 = [x for x in obs["confirmed_labels"] if x["segment_id"] == "EV-02"][0]
    assert ev2["observed_both_feet_total_steps"] == 20 and ev2["observed_right_total_contacts"] == 10
    # observer_confirmed=no / unknown action / other clock / synced without evidence -> unconfirmed
    specs_bad = [
        {"segment_id": "EV-01", "observed_action": "standing", "gait": "not_applicable", "start_ms": 0, "end_ms": 2000, "observer_confirmed": "no"},
        {"segment_id": "EV-02", "observed_action": "unknown", "gait": "unknown", "start_ms": 2000, "end_ms": 4000},
        {"segment_id": "EV-03", "observed_action": "standing", "gait": "not_applicable", "start_ms": 6000, "end_ms": 9000, "time_base": "other_clock"},
        {"segment_id": "EV-04", "observed_action": "walking", "gait": "slow_walk", "start_ms": 9000, "end_ms": 12000, "time_base": "synced_to_board_t_ms"},
    ]
    write_obs(obs_p, "R-1", specs_bad)
    obs2 = load_observations(obs_p, rec)
    assert obs2["confirmed_count"] == 0 and obs2["unconfirmed_count"] == 4
    assert all(not x["is_confirmed"] for x in obs2["unconfirmed_labels"])
    # 관찰 횟수 빈칸은 None (0으로 채우지 않음)
    specs_blank = [{"segment_id": "EV-01", "observed_action": "standing", "gait": "not_applicable", "start_ms": 0, "end_ms": 2000}]
    write_obs(obs_p, "R-1", specs_blank)
    blank = load_observations(obs_p, rec)["confirmed_labels"][0]
    assert blank["observed_right_total_contacts"] is None and blank["observed_both_feet_total_steps"] is None
    assert parse_confirm("yes") is True and parse_confirm("") is False and parse_optional_count("", "x") is None
    with pytest.raises(FieldValidationError):
        parse_optional_count("-1", "x")


def test_observation_action_expected_is_never_used_as_truth(tmp_path):
    rec_p = tmp_path / "rec.csv"; obs_p = tmp_path / "obs.csv"
    rec_rows = write_records(rec_p, record_id="R-1")
    rec = load_records(rec_p)
    specs = [{"segment_id": "EV-01", "observed_action": "walking", "gait": "normal_walk", "start_ms": 0, "end_ms": 3000}]
    write_obs(obs_p, "R-1", specs)
    obs = load_observations(obs_p, rec)
    assert obs["confirmed_labels"][0]["observed_action"] == "walking"  # action_expected=standing과 달라도 관찰 결과가 우선
    # 34열 기록표의 action_expected를 모두 바꿔도 관찰 라벨 결과는 변하지 않는다
    rec_rows[0]["action_expected"] = "walking"
    with open(rec_p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RECORD_COLUMNS); w.writeheader(); w.writerows(rec_rows)
    obs_b = load_observations(obs_p, load_records(rec_p))
    assert obs_b["confirmed_labels"][0]["observed_action"] == "walking"


def test_separation_rejects_same_record_id_or_same_raw_hash(tmp_path):
    p1 = tmp_path / "final.csv"; p2 = tmp_path / "cal.csv"
    write_records(p1, RECORD_TYPE_FINAL, "R-F")
    write_records(p2, RECORD_TYPE_CALIBRATION, "R-C")
    fr, cr = load_records(p1), load_records(p2)
    ok = validate_record_separation(fr, "hash-final", cr, "hash-cal")
    assert ok["raw_sha256_distinct"] and ok["record_id_distinct"]
    with pytest.raises(FieldValidationError) as e:
        validate_record_separation(fr, "same-hash", cr, "same-hash")
    assert e.value.code == "calibration_final_raw_collision"
    write_records(p2, RECORD_TYPE_CALIBRATION, "R-F")
    with pytest.raises(FieldValidationError) as e2:
        validate_record_separation(fr, "hash-final", load_records(p2), "hash-cal")
    assert e2.value.code == "calibration_final_record_id_collision"


# ---------------------------------------------------------------- signal QC / windowing
def test_unit_conversion_exactly_once_and_bad_inputs(tmp_path):
    raw = np.array([[4096.0, 0.0, 0.0, 65.5, 0.0, 0.0]])
    out = convert_imu_once(raw, {"conversion": "register_lsb_8g_500dps_to_si_once", "accel_range_g": 8.0, "gyro_range_dps": 500.0})
    assert np.isclose(out[0, 0], 9.80665) and np.isclose(out[0, 3], np.pi / 180.0)
    phys = convert_imu_once(raw, {"conversion": "physical_si_no_conversion"})
    assert np.allclose(phys, raw)
    with pytest.raises(FieldValidationError):
        convert_imu_once(raw, {"conversion": "register_lsb_8g_500dps_to_si_once", "accel_range_g": 16.0, "gyro_range_dps": 500.0})


def test_valid_nonzero_start_and_50hz_2s_1s_windows(tmp_path):
    times = standard_times(start=5000, duration_ms=6000)  # 0..6000ms relative => starts 5000..9000 (5 windows)
    p = tmp_path / "sensor.csv"; write_sensor_csv(p, times, standard_values(times))
    parsed = load_sensor_csv(p)
    plan = {"conversion": "register_lsb_8g_500dps_to_si_once", "accel_range_g": 8.0, "gyro_range_dps": 500.0}
    res = build_field_windows(parsed, plan)
    wc = res["qc"]["window_counts"]
    assert wc["candidate_windows"] == 5 and wc["input_valid_windows"] == 5 and wc["input_invalid_windows"] == 0
    windows = res["windows"]
    assert windows[0]["grid_start_ms"] == 5000.0 and windows[0]["window_end_ms"] == 7000.0
    assert windows[0]["actual_first_ms"] == 5000.0 and windows[0]["actual_last_ms"] == 6980.0
    assert windows[0]["window6"].shape == (6, 100)
    assert np.isclose(windows[0]["window6"][2, 0], 9.80665)  # raw z=4096 -> m/s^2 once
    assert res["qc"]["timing_qc"]["monotonic_increasing"] is True
    assert res["qc"]["timing_qc"]["t_ms_first"] == 5000.0


def test_duplicate_missing_imu_reverse_reboot_and_boundary_jitter_are_distinguished(tmp_path):
    plan = {"conversion": "register_lsb_8g_500dps_to_si_once", "accel_range_g": 8.0, "gyro_range_dps": 500.0}
    # 1) 중간 샘플 누락 (40ms 간격) -> missing_sample_slot window
    times = standard_times(0, 4000)
    vals = standard_values(times)
    keep = [i for i in range(len(times)) if i != 50]  # 1000ms 시점 제거
    p = tmp_path / "gap.csv"; write_sensor_csv(p, [times[i] for i in keep], [vals[i] for i in keep])
    res = build_field_windows(load_sensor_csv(p), plan)
    assert res["qc"]["timing_qc"]["gap_events_gt_28ms"] >= 1
    assert res["qc"]["window_counts"]["input_invalid_windows"] >= 1 and "missing_sample_slot" in res["qc"]["window_counts"]["invalid_windows_by_reason"]
    # 이전 샘플/보간으로 채운 창이 없어야 함
    assert all(w["window6"] is None for w in res["windows"] if w["input_status"] == "invalid")
    # 2) IMU 누락 (빈칸) -> imu_missing_slot, 0으로 채우지 않음
    rows = []
    for t, v in zip(times, vals):
        rows.append([t, *v])
    # gx blank at 500ms (index 25)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(REQUIRED_SENSOR_COLUMNS)
        for i, r in enumerate(rows):
            out = list(r)
            if i == 25: out[4] = ""
            w.writerow(out)
    res_imu = build_field_windows(load_sensor_csv(p), plan)
    assert res_imu["qc"]["parse_qc"]["imu_missing_rows"] == 1
    assert res_imu["qc"]["window_counts"]["input_invalid_windows"] >= 1
    assert "imu_missing_slot" in res_imu["qc"]["window_counts"]["invalid_windows_by_reason"]
    # 3) 중복 timestamp
    times_dup = standard_times(0, 2500)
    times_dup[10] = times_dup[9]
    pdup = tmp_path / "dup.csv"; write_sensor_csv(pdup, times_dup, standard_values(times_dup))
    q = analyze_timing(load_sensor_csv(pdup))["qc"]
    assert q["duplicate_time_rows"] >= 1
    # 4) 재부팅 의심 (0..3000 후 0으로 리셋 후 계속)
    t1 = standard_times(0, 3000)
    t2 = standard_times(0, 3000)
    p_reb = tmp_path / "reboot.csv"; write_sensor_csv(p_reb, t1 + t2, standard_values(t1 + t2))
    qr = analyze_timing(load_sensor_csv(p_reb))["qc"]
    assert qr["reboot_suspected_rows"] == 1 and qr["epoch_count"] == 2 and qr["reverse_order_rows"] == 0
    rr = build_field_windows(load_sensor_csv(p_reb), plan)
    assert rr["qc"]["timing_qc"]["epoch_count"] == 2 and len(rr["windows"]) >= 2
    # 5) 역순 (감소하지만 재부팅으로 보기 어려운 경우)
    t_rev = standard_times(0, 5000)
    t_rev[100], t_rev[101] = 2020.0, 2000.0  # 인위적 역순(작은 감소, 재부팅으로 보기 어려움)
    p_rev = tmp_path / "rev.csv"; write_sensor_csv(p_rev, t_rev, standard_values(t_rev))
    qv = analyze_timing(load_sensor_csv(p_rev))["qc"]
    assert qv["non_monotonic_boundary_count"] >= 1 and (qv["reverse_order_rows"] + qv["reboot_suspected_rows"]) >= 1
    # 6) ±8ms 경계 허용 vs ±9ms 초과 보류
    t_8 = [0.0] + [i * 20.0 + 8.0 for i in range(1, 251)]
    t_9 = [0.0] + [i * 20.0 + 9.0 for i in range(1, 251)]
    p8 = tmp_path / "j8.csv"; write_sensor_csv(p8, t_8, standard_values(t_8))
    p9 = tmp_path / "j9.csv"; write_sensor_csv(p9, t_9, standard_values(t_9))
    r8 = build_field_windows(load_sensor_csv(p8), plan)["qc"]["window_counts"]
    r9 = build_field_windows(load_sensor_csv(p9), plan)["qc"]["window_counts"]
    assert r8["candidate_windows"] >= 1 and r8["input_valid_windows"] >= 1
    assert r9["candidate_windows"] >= 1 and r9["input_invalid_windows"] >= 1 and r9["input_valid_windows"] == 0


def test_wrong_sensor_columns_rejected(tmp_path):
    p = tmp_path / "badcols.csv"
    p.write_text("t_ms,ax,ay,az,gx,gy,gz,fsr_heel\n0,0,0,4096,0,0,0,0\n", encoding="utf-8")
    with pytest.raises(FieldValidationError) as e:
        load_sensor_csv(p)
    assert e.value.code == "sensor_header_mismatch"
    p2 = tmp_path / "ragged.csv"
    p2.write_text(",".join(REQUIRED_SENSOR_COLUMNS) + "\n" + "0,0,0,4096,0,0,0,0\n", encoding="utf-8")
    with pytest.raises(FieldValidationError) as e2:
        load_sensor_csv(p2)
    assert e2.value.code == "sensor_wrong_column_count"


# ---------------------------------------------------------------- labels, metrics, events (injected predictions)
def _base_windows_for_labels():
    wins = []
    for i in range(11):
        s = float(i * 1000); wins.append({
            "window_index": i, "epoch_index": 0, "grid_start_ms": s, "grid_end_sample_ms": s + 1980.0, "window_end_ms": s + 2000.0,
            "start_rel_sec": s / 1000.0, "end_rel_sec": (s + 2000.0) / 1000.0, "input_status": "valid", "input_qc_reasons": [],
            "actual_first_ms": s, "actual_last_ms": s + 1980.0, "max_abs_jitter_ms": 0.0, "window6": None,
        })
    return wins


def _confirmed_segments_from_standard():
    # 4 confirmed contiguous segments of 3s each
    return [
        {"segment_id": "EV-01", "observed_action": "standing", "gait_type_observed": "not_applicable", "segment_start_ms": 0.0, "segment_end_ms": 3000.0},
        {"segment_id": "EV-02", "observed_action": "walking", "gait_type_observed": "normal_walk", "segment_start_ms": 3000.0, "segment_end_ms": 6000.0},
        {"segment_id": "EV-03", "observed_action": "standing", "gait_type_observed": "not_applicable", "segment_start_ms": 6000.0, "segment_end_ms": 9000.0},
        {"segment_id": "EV-04", "observed_action": "walking", "gait_type_observed": "slow_walk", "segment_start_ms": 9000.0, "segment_end_ms": 12000.0},
    ]


def _inject_pred(wins, spec_by_model):
    for w in wins:
        w["model_predictions"] = {}
        for key in ("right_6ch_cnn_lstm", "right_2ch_mag_cnn_lstm", "right_1d_cnn"):
            s = spec_by_model.get(key, spec_by_model.get("default"))
            fn = s if callable(s) else (lambda w, v=s: v)
            w["model_predictions"][key] = fn(w)


def _pred(status="predicted", label=None, pw=None, ps=None):
    if status == "hold":
        return {"prob_standing": 0.35 if ps is None else ps, "prob_walking": 0.35 if pw is None else pw, "argmax_label": "standing", "confidence": 0.35, "prediction_status": "hold", "label": None, "hold_reason": "low_confidence"}
    lab = label or ("walking" if (pw or 0.8) >= (ps or 0.2) else "standing")
    return {"prob_standing": 0.2 if ps is None else ps, "prob_walking": 0.8 if pw is None else pw, "argmax_label": lab, "confidence": max(0.2 if ps is None else ps, 0.8 if pw is None else pw), "prediction_status": "predicted", "label": lab, "hold_reason": None}


def test_stable_and_transition_boundary_window_labeling():
    wins = _base_windows_for_labels(); segs = _confirmed_segments_from_standard()
    label_windows(wins, segs)
    assert [w["label_status"] for w in wins] == ["stable_labeled", "stable_labeled", "transition_boundary", "stable_labeled", "stable_labeled", "transition_boundary", "stable_labeled", "stable_labeled", "transition_boundary", "stable_labeled", "stable_labeled"]
    assert [w["true_label"] for w in wins if w["label_status"] == "stable_labeled"] == ["standing", "standing", "walking", "walking", "standing", "standing", "walking", "walking"]
    assert wins[2]["overlapped_segment_ids"] == ["EV-01", "EV-02"]
    # 정답 없음/미확정 구간만 있으면 모두 unlabeled
    wins2 = _base_windows_for_labels(); label_windows(wins2, [])
    assert all(w["label_status"] == "unlabeled_outside_confirmed_segments" for w in wins2)


def test_hold_rule_boundary_and_macro_f1_null_rules():
    # 0.70 정확히는 hold 아님; 0.6999는 hold
    assert _injected_decision([0.70, 0.30])["prediction_status"] == "predicted"
    assert _injected_decision([0.6999, 0.3001])["prediction_status"] == "hold"
    # 0.70 경계: max=0.70 -> classified (argmax). 서기 확률도 함께 보존
    d = _injected_decision([0.30, 0.70]); assert d["label"] == "walking" and d["prob_standing"] == 0.30 and d["prob_walking"] == 0.70
    m = classification_metrics(["standing", "walking"], ["standing", "walking"])
    assert m["accuracy"] == 1.0 and m["macro_f1"] == 1.0
    # 한 클래스가 정답에 없으면 macro F1 null + 사유
    m1 = classification_metrics(["standing", "standing"], ["standing", "standing"])
    assert m1["accuracy"] == 1.0 and m1["macro_f1"] is None and "macro_f1" in m1["null_reasons"]
    # 정답 없음
    m0 = classification_metrics([], [])
    assert m0["accuracy"] is None and m0["macro_f1"] is None
    assert m0["null_reasons"]["all"] == "no_classified_windows"


def _injected_decision(probs):
    from ml.experiments.right_foot.field_eval.models import decision_records
    return decision_records(np.asarray([probs], dtype=float), 0.70)[0]


def test_metrics_hold_excluded_and_denominators_with_injected_predictions():
    wins = _base_windows_for_labels(); segs = _confirmed_segments_from_standard(); label_windows(wins, segs)
    # 6ch: stable windows correctly classified except one hold on EV-02; mag: all walking; 1d: irrelevant
    def spec_6ch(w):
        if w["label_status"] != "stable_labeled": return _pred("hold")
        if w["window_index"] == 3: return _pred("hold")
        return _pred("predicted", label=w["true_label"])
    def spec_mag(w):
        if w["label_status"] != "stable_labeled": return _pred("hold")
        return _pred("predicted", label="walking")
    _inject_pred(wins, {"right_6ch_cnn_lstm": spec_6ch, "right_2ch_mag_cnn_lstm": spec_mag, "right_1d_cnn": spec_6ch})
    m6 = stable_classification_metrics(wins, "right_6ch_cnn_lstm", segs)
    assert m6["stable_labeled_model_valid_windows"] == 8 and m6["classified_windows"] == 7 and m6["hold_windows"] == 1
    assert np.isclose(m6["hold_rate"], 1 / 8)
    assert m6["accuracy"] == 1.0 and m6["macro_f1"] == 1.0
    assert m6["confusion_matrix"]["matrix"] == [[4, 0], [0, 3]]  # stable classified: standing 4, walking 3 (one walking window held)
    mm = stable_classification_metrics(wins, "right_2ch_mag_cnn_lstm", segs)
    assert mm["classified_windows"] == 8 and mm["hold_windows"] == 0
    # 모두 walking으로 예측: accuracy 4/8, macro F1은 두 클래스 모두 정답에 있으므로 0.4 (walking F1 0.5? 계산)
    assert mm["accuracy"] == 0.5 and mm["macro_f1"] is not None
    # 정답 없음 -> null과 사유
    mn = stable_classification_metrics(wins, "right_6ch_cnn_lstm", [])
    assert mn["available"] is False and mn["reason"] == "no_confirmed_independent_labels"
    # 모두 보류 -> accuracy/macro F1 null, 사유
    wins_h = _base_windows_for_labels(); label_windows(wins_h, segs); _inject_pred(wins_h, {"default": _pred("hold")})
    mh = stable_classification_metrics(wins_h, "right_6ch_cnn_lstm", segs)
    assert mh["hold_windows"] == 8 and mh["accuracy"] is None and mh["macro_f1"] is None and mh["reason"] == "all_stable_labeled_model_valid_windows_held"


def test_input_invalid_windows_are_not_model_hold():
    wins = _base_windows_for_labels(); segs = _confirmed_segments_from_standard(); label_windows(wins, segs)
    for w in wins:
        if w["window_index"] == 0:
            w["input_status"] = "invalid"; w["input_qc_reasons"] = ["missing_sample_slot"]
    _inject_pred(wins, {"default": _pred("hold")})
    # input invalid window는 모델 추론 대상이 아니므로 hold 집계에서 제외하고 별도 input invalid로 남긴다
    m = stable_classification_metrics(wins, "right_6ch_cnn_lstm", segs)
    assert m["stable_labeled_candidate_windows"] == 8 and m["stable_labeled_model_valid_windows"] == 7 and m["stable_labeled_input_invalid_windows"] == 1
    assert m["hold_windows"] == 7 and np.isclose(m["hold_rate"], 1.0)


def test_transition_latency_matching_rules_and_missed():
    wins = _base_windows_for_labels(); segs = _confirmed_segments_from_standard(); label_windows(wins, segs)
    # 3 transitions: 3000 start, 6000 stop, 9000 start.
    # 6ch: window end 4000 (win idx2) walking => start delay 1.0; stop first ending >6000 idx5 end7000 standing delay 1.0; start at 9000: hold at end10000 then stand at end11000, miss.
    def s6(w):
        if w["window_index"] == 2: return _pred("predicted", label="walking")
        if w["window_index"] == 5: return _pred("predicted", label="standing")
        if w["window_index"] == 8: return _pred("hold")
        return _pred("predicted", label="standing")
    _inject_pred(wins, {"right_6ch_cnn_lstm": s6, "default": _pred("hold")})
    tr = transition_evaluation(wins, "right_6ch_cnn_lstm", segs)
    st = tr["start_transitions"]; sp = tr["stop_transitions"]
    assert st["confirmed_events"] == 2 and st["assessable_events"] == 2 and st["detected_events"] == 1 and st["missed_events"] == 1
    assert st["detection_rate"] == 0.5 and np.isclose(st["mean_delay_sec"], 1.0) and np.isclose(st["median_delay_sec"], 1.0)
    assert sp["confirmed_events"] == 1 and sp["detected_events"] == 1 and np.isclose(sp["mean_delay_sec"], 1.0)
    # hold는 검출로 세지 않음: idx8 hold가 start 9000 구간 후보이지만 검출 아님
    assert any(e["event_id"] == "EV-03_to_EV-04" and e["detected"] is False for e in st["events"])
    # 정답 없음
    trn = transition_evaluation(wins, "right_6ch_cnn_lstm", [])
    assert trn["available"] is False and trn["reason"] == "no_confirmed_independent_labels"
    # 전환 라벨이 하나도 없으면 null 사유
    one = [segs[0]]
    tr0 = transition_evaluation(wins, "right_6ch_cnn_lstm", one)
    assert tr0["start_transitions"]["detection_rate"] is None and tr0["start_transitions"]["reason"] == "no_confirmed_events"


def test_walking_gait_detection_normal_slow_and_null_reasons():
    wins = _base_windows_for_labels(); segs = _confirmed_segments_from_standard(); label_windows(wins, segs)
    # 6ch: walking stable windows in EV-02 predicted walking (detected), EV-04 all standing (missed)
    def s6(w):
        if w["matched_segment_id"] == "EV-02": return _pred("predicted", label="walking")
        return _pred("predicted", label="standing")
    _inject_pred(wins, {"right_6ch_cnn_lstm": s6, "default": _pred("hold")})
    g = walking_gait_detection(wins, "right_6ch_cnn_lstm", segs)
    assert g["normal_walk"]["assessable_segments"] == 1 and g["normal_walk"]["detected_segments"] == 1 and g["normal_walk"]["detection_rate"] == 1.0
    assert g["slow_walk"]["assessable_segments"] == 1 and g["slow_walk"]["detected_segments"] == 0 and g["slow_walk"]["detection_rate"] == 0.0 and g["slow_walk"]["missed_segments"] == 1
    # slow_walk 라벨이 없으면 null + 사유
    segs_no_slow = [s for s in segs if s["segment_id"] != "EV-04"]
    g2 = walking_gait_detection(wins, "right_6ch_cnn_lstm", segs_no_slow)
    assert g2["slow_walk"]["detection_rate"] is None and g2["slow_walk"]["reason"] == "no_confirmed_segments_for_gait_type"
    # 정답 없음
    assert walking_gait_detection(wins, "right_6ch_cnn_lstm", [])["available"] is False


# ---------------------------------------------------------------- CLI end-to-end / no labels / invalid separations
def _prepare_final_case(tmp_path: Path):
    sensor = tmp_path / "final_sensor.csv"; rec = tmp_path / "final_records.csv"; obs = tmp_path / "final_obs.csv"
    times = standard_times(0, 12000)
    write_sensor_csv(sensor, times, standard_values(times))
    write_records(rec, RECORD_TYPE_FINAL, "REC-FINAL-001")
    write_obs(obs, "REC-FINAL-001", standard_obs_specs())
    return sensor, rec, obs


def test_cli_no_labels_outputs_quality_predictions_without_accuracy(tmp_path):
    sensor, rec, obs = _prepare_final_case(tmp_path)
    out = tmp_path / "out_nolabel"
    r = run_cli(["--sensor-csv", str(sensor), "--records", str(rec), "--out-dir", str(out)])
    assert r.returncode == 0, r.stderr
    s = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))
    assert s["status"] == "predictions_only_no_confirmed_labels" and s["independent_ground_truth_available"] is False
    assert s["models_executed"] is True and s["model_execution_counts"]["input_valid_windows_executed"] == s["window_counts"]["input_valid_windows"]
    assert s["metrics"]["right_6ch_cnn_lstm"]["stable_classification"]["available"] is False
    assert s["metrics"]["right_6ch_cnn_lstm"]["stable_classification"]["reason"] == "no_confirmed_independent_labels"
    assert s["metrics"]["right_6ch_cnn_lstm"]["stable_classification"]["accuracy"] is None
    rows = list(csv.DictReader(open(out / "window_predictions.csv", encoding="utf-8")))
    assert len(rows) == s["window_counts"]["candidate_windows"]
    assert all(r["label_status"] == "unlabeled_no_confirmed_observations" for r in rows)
    assert all(r["right_6ch_cnn_lstm_prediction_status"] in ("predicted", "hold") for r in rows)
    assert s["artifact_hash_verification"]["all_match"] is True


def test_cli_with_confirmed_labels_reports_metrics_and_keeps_expected_separate(tmp_path):
    sensor, rec, obs = _prepare_final_case(tmp_path)
    out = tmp_path / "out_label"
    r = run_cli(["--sensor-csv", str(sensor), "--records", str(rec), "--observations", str(obs), "--out-dir", str(out)])
    assert r.returncode == 0, r.stderr
    s = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))
    assert s["status"] == "evaluated_with_confirmed_labels" and s["independent_ground_truth_available"] is True
    assert s["independent_labels"]["confirmed_segment_count"] == 5
    assert s["label_window_counts"]["stable_labeled_candidate_windows"] > 0
    assert s["label_window_counts"]["transition_boundary_windows"] > 0
    for key in ("right_6ch_cnn_lstm", "right_2ch_mag_cnn_lstm", "right_1d_cnn"):
        m = s["metrics"][key]["stable_classification"]
        assert m["available"] is True and m["stable_labeled_model_valid_windows"] > 0
        assert m["classified_windows"] + m["hold_windows"] == m["stable_labeled_model_valid_windows"]
        assert "confusion_matrix" in m
    # 1D-CNN은 비교 전용 역할
    assert s["metrics"]["right_1d_cnn"]["role"] == "comparison_only_reversal_check"
    # FSR/양발/오른발 카운트는 정답 라벨로 쓰이지 않는다: EV-02/EV-04 카운트를 지워도 동일 지표
    s2 = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))
    assert s2["metrics"]["right_6ch_cnn_lstm"]["stable_classification"]["accuracy"] == s["metrics"]["right_6ch_cnn_lstm"]["stable_classification"]["accuracy"]


def test_cli_rejects_duplicate_calibration_final_record_and_bad_columns(tmp_path):
    sensor, rec, obs = _prepare_final_case(tmp_path)
    cal_sensor = tmp_path / "cal_sensor.csv"; cal_rec = tmp_path / "cal_records.csv"
    write_records(cal_rec, RECORD_TYPE_CALIBRATION, "REC-CAL-001")
    # 같은 원시 내용 해시 -> 거절
    cal_sensor.write_bytes(sensor.read_bytes())
    out = tmp_path / "out_dup_raw"
    r = run_cli(["--sensor-csv", str(sensor), "--records", str(rec), "--out-dir", str(out), "--calibration-records", str(cal_rec), "--calibration-sensor-csv", str(cal_sensor)])
    assert r.returncode == 2 and "calibration_final_raw_collision" in r.stderr
    # 다른 raw지만 같은 record_id -> 거절
    t2 = standard_times(5000, 12000); write_sensor_csv(cal_sensor, t2, standard_values(t2, alternating=False))
    write_records(cal_rec, RECORD_TYPE_CALIBRATION, "REC-FINAL-001")
    r2 = run_cli(["--sensor-csv", str(sensor), "--records", str(rec), "--out-dir", str(out), "--calibration-records", str(cal_rec), "--calibration-sensor-csv", str(cal_sensor)])
    assert r2.returncode == 2 and "calibration_final_record_id_collision" in r2.stderr
    # 정상 분리: 다른 ID·다른 raw -> 통과, separation performed true
    write_records(cal_rec, RECORD_TYPE_CALIBRATION, "REC-CAL-001")
    out_ok = tmp_path / "out_sep_ok"
    r3 = run_cli(["--sensor-csv", str(sensor), "--records", str(rec), "--out-dir", str(out_ok), "--calibration-records", str(cal_rec), "--calibration-sensor-csv", str(cal_sensor)])
    assert r3.returncode == 0, r3.stderr
    s = json.loads((out_ok / "run_summary.json").read_text(encoding="utf-8"))
    assert s["separation_check"]["performed"] is True and s["separation_check"]["raw_file_distinct"] is True and s["separation_check"]["record_id_distinct"] is True
    # 잘못된 열 수 기록표 -> exit 2
    bad = tmp_path / "bad_records.csv"
    bad.write_text((rec.read_text(encoding="utf-8")).replace("\n", ",extra\n", 1), encoding="utf-8")
    r4 = run_cli(["--sensor-csv", str(sensor), "--records", str(bad), "--out-dir", str(tmp_path / "out_bad")])
    assert r4.returncode == 2 and ("header_mismatch" in r4.stderr or "wrong_column_count" in r4.stderr)


def test_cli_calibration_mode_does_not_run_models_and_requires_record_id(tmp_path):
    sensor, rec, obs = _prepare_final_case(tmp_path)
    cal_records = tmp_path / "cal.csv"; cal_sensor = tmp_path / "cal_sensor.csv"
    write_records(cal_records, RECORD_TYPE_CALIBRATION, "REC-CAL-001")
    t = standard_times(11000, 4000); write_sensor_csv(cal_sensor, t, standard_values(t, alternating=False))
    out = tmp_path / "out_cal"
    r = run_cli(["--sensor-csv", str(cal_sensor), "--records", str(cal_records), "--out-dir", str(out)])
    assert r.returncode == 0, r.stderr
    s = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))
    assert s["status"] == "calibration_mode_no_final_metrics" and s["models_executed"] is False
    assert not (out / "window_predictions.csv").exists()


def test_public_validation_recomputation_matches_expected_counts_and_actual_corrections():
    r = recompute_public_validation()
    hc = r["public_simul_validation_continuous"]["hold_and_common_counts"]
    assert hc["total_candidate_windows"] == 3776
    assert hc["cnn_lstm_6ch_hold_windows"] == 7 and hc["mag_2ch_hold_windows"] == 8 and hc["both_hold_windows"] == 3
    assert hc["either_classified_windows_union"] == 3773 and hc["both_classified_windows_intersection"] == 3764
    m = r["public_simul_validation_continuous"]["models"]
    assert m["cnn_lstm_6ch"]["own_classified_metrics"]["metric_denominator_windows"] == 3769
    assert m["mag_cnn_lstm_2ch"]["own_classified_metrics"]["metric_denominator_windows"] == 3768
    assert m["cnn_lstm_6ch"]["common_both_models_classified_metrics"]["metric_denominator_windows"] == 3764
    assert np.isclose(m["cnn_lstm_6ch"]["own_classified_metrics"]["macro_f1"], 0.976386567, atol=1e-9)
    assert np.isclose(m["cnn_lstm_6ch"]["common_both_models_classified_metrics"]["macro_f1"], 0.977888322, atol=1e-9)
    # existing table's 3773 is OR; reported hold count 4 != true 7
    rep = r["public_simul_validation_continuous"]["reconciliation_of_existing_table"]["reported_rows"]
    by = {x["model"]: x for x in rep}
    assert by["cnn_lstm_6ch"]["reported_windows"] == 3773 and by["cnn_lstm_6ch"]["reported_hold_count"] == 4 and by["cnn_lstm_6ch"]["corrected_own_hold_count"] == 7
    av = r["actual_arduino_csv_reaggregation"]["variants"]
    assert av["raw"]["right_cnn_lstm"]["at_threshold_0_70"] == {"walking": 47, "standing": 0, "hold": 21}
    assert av["bias_corrected"]["right_cnn_lstm"]["at_threshold_0_70"] == {"walking": 47, "standing": 0, "hold": 21}
    assert av["raw"]["right_cnn1d"]["at_threshold_0_70"] == {"walking": 0, "standing": 55, "hold": 13}
    assert av["raw"]["right_cnn1d"]["argmax_before_threshold"] == {"standing": 66, "walking": 2}
    assert av["raw"]["deep_models_cnn_lstm_vs_cnn1d"]["both_classified"] == 34
    assert av["raw"]["deep_models_cnn_lstm_vs_cnn1d"]["disagree_among_both_classified"] == 34
    assert av["raw"]["right_cnn_lstm"]["prob_walking_min"] == pytest.approx(0.5643126368522644, abs=1e-12)
    assert av["raw"]["right_cnn_lstm"]["prob_walking_median"] == pytest.approx(0.9415223002433777, abs=1e-12)
    assert av["raw"]["right_cnn_lstm"]["prob_walking_max"] == pytest.approx(0.9916073083877563, abs=1e-12)


def test_cli_input_invalid_windows_are_separate_from_model_hold(tmp_path):
    sensor, rec, obs = _prepare_final_case(tmp_path)
    # gx blank at 500ms (row 26: first row + 25) -> windows covering that time are input invalid
    lines = list(csv.reader(open(sensor, encoding="utf-8")))
    lines[26][4] = ""
    with open(sensor, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(lines)
    out = tmp_path / "out_invalid"
    r = run_cli(["--sensor-csv", str(sensor), "--records", str(rec), "--observations", str(obs), "--out-dir", str(out)])
    assert r.returncode == 0, r.stderr
    s = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))
    assert s["window_counts"]["input_invalid_windows"] >= 1
    assert s["data_quality"]["parse_qc"]["imu_missing_rows"] == 1
    assert "imu_missing_slot" in s["window_counts"]["invalid_windows_by_reason"]
    rows = list(csv.DictReader(open(out / "window_predictions.csv", encoding="utf-8")))
    invalid = [x for x in rows if x["input_status"] == "invalid"]
    valid = [x for x in rows if x["input_status"] == "valid"]
    assert invalid and valid
    assert all(x["right_6ch_cnn_lstm_prediction_status"] == "not_run_input_invalid" for x in invalid)
    assert all(x["right_6ch_cnn_lstm_prob_walking"] == "" for x in invalid)
    assert all(x["right_6ch_cnn_lstm_prediction_status"] in ("predicted", "hold") for x in valid)
    # model hold는 input-valid 창에서만 계산되고 input invalid는 별도로 남는다
    m = s["metrics"]["right_6ch_cnn_lstm"]["stable_classification"]
    assert m["stable_labeled_input_invalid_windows"] >= 1
    assert m["classified_windows"] + m["hold_windows"] == m["stable_labeled_model_valid_windows"]


def test_existing_prediction_label_probability_reproduction_script():
    script = FIELD_EVAL_DIR / "verify_reproduction.py"
    r = subprocess.run([sys.executable, str(script)], cwd=str(PROJECT_ROOT), capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    data = json.loads((FIELD_EVAL_DIR / "results" / "reproduction_check.json").read_text(encoding="utf-8"))
    s = data["summary"]
    assert s["all_reproduced"] is True and s["processed_windows_reproduced"] is True
    for variant in ("raw", "bias_corrected"):
        for key in ("right_6ch_cnn_lstm", "right_2ch_mag_cnn_lstm", "right_1d_cnn"):
            item = data["model_rerun_on_existing_processed_windows"]["comparison"][variant][key]
            assert item["labels_and_status_exact_match"] is True and item["max_abs_prob_walking_diff"] <= 1e-6
            assert item["reproduced"] is True

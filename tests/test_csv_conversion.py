"""팀원 CSV(IMU/FSR 분리) 형식 검증·v1 변환·결측·호환성 오프라인 테스트."""
from __future__ import annotations

import math
import unicodedata
from pathlib import Path

import pytest

from app import sensor_csv
from app.calibration import transform_packet_rows
from app.imu_preprocess import mpu6050_to_common
from app.service import WalkCareService
from app.slipper import normalize_packet, validate_row
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "ml" / "models"
BASE_MS = 1_700_000_000_000


def example_paths():
    home = Path.home() / "Downloads"
    found = {}
    if home.is_dir():
        for p in home.iterdir():
            n = unicodedata.normalize("NFC", p.name)
            if n in ("imu_example.csv", "fsr_example.csv"):
                found[n] = p
    if len(found) != 2:
        pytest.skip("Downloads의 imu_example.csv / fsr_example.csv 예시 파일이 없습니다.")
    return found["imu_example.csv"], found["fsr_example.csv"]


def test_example_csv_pass_conditions_missing_row_and_diagnostics():
    imu_path, fsr_path = example_paths()
    result = sensor_csv.analyze_record(imu_path, fsr_path, side="left")
    assert result["mode"] == "dry_run_offline_only"
    assert result["network_requests_sent"] == 0 and result["presentation_db_written"] is False
    assert result["file_reports"]["imu"]["unique_row_count"] == 150
    assert result["file_reports"]["fsr"]["unique_row_count"] == 150
    assert result["file_reports"]["imu"]["comments_skipped"] >= 2
    assert result["file_reports"]["imu"]["had_bom"] is True
    assert result["time_quality"]["start_ms"] == 0
    assert result["time_quality"]["end_ms"] == 2980
    assert result["time_quality"]["sample_interval_ms"] == 20
    assert result["time_quality"]["interval_issue_count"] == 0
    assert result["bundle_valid_row_counts"] == {"0": 49, "1": 50, "2": 50}
    assert result["valid_row_count"] == 149 and result["invalid_row_count"] == 1
    assert result["first_converted_row"] == [0, 5, 2, None, None, 130, -49, 4026, -13, 14, -7]
    assert result["packet_metadata"] == {
        "imu_units": "mpu6050_lsb",
        "mpu6050_accel_range_g": 8,
        "mpu6050_gyro_range_dps": 500,
        "pressure_mode": "adc",
    }
    # 740ms IMU 6축 결측과 같은 시점 FSR 5,7 보존, 0/보간 없음
    b0 = result["bundles"][0]
    assert b0["complete"] is False and b0["valid_row_count"] == 49 and b0["invalid_row_count"] == 1
    invalid = b0["invalid_rows"][0]
    assert invalid["t_ms"] == 740 and invalid["rel_ms"] == 740
    assert invalid["sample_9"] == [740, None, None, None, None, None, None, 5, 7]
    assert invalid["imu"] == {"ax": None, "ay": None, "az": None, "gx": None, "gy": None, "gz": None}
    assert invalid["fsr_heel"] == 5 and invalid["fsr_ball"] == 7
    assert "imu_missing" in invalid["reason"]
    assert all(len(row) == 11 for bundle in result["bundles"] for row in bundle["rows"])
    assert all(row[0] != 740 for row in b0["rows"])
    assert result["bundles"][1]["complete"] is True and result["bundles"][2]["complete"] is True
    # 중복/역순/한쪽만 있는 시각 없음
    assert result["merge"]["duplicates"] == {"imu": [], "fsr": []}
    assert result["merge"]["out_of_order"] == {"imu": [], "fsr": []}
    assert result["merge"]["imu_only_times"] == [] and result["merge"]["fsr_only_times"] == []
    assert any(item["t_ms"] == 740 and "ax" in item["missing_fields"] for item in result["merge"]["missing_imu_fields"])
    # 단위 1회 변환 미리보기
    up = result["unit_preview"]
    assert up["performed"] is True and up["firmware_calibration"] == "unknown"
    assert up["metadata_for_packet"]["imu_units"] == "mpu6050_lsb"
    assert up["accel_mps2"][0] == pytest.approx(130 / 4096 * 9.80665)
    assert up["gyro_rad_s"][0] == pytest.approx(-13 / 65.5 * math.pi / 180)
    # 걸음 규칙 호환성 진단: 680ms 발볼 하강, 720ms 각속도 0.5 최초 초과, 규칙 변경 없음
    compat = result["step_compatibility"]
    assert compat["fsr_ball_drop_time_ms"] == 680 and compat["fsr_ball_drop_adc"] == 74
    assert compat["fsr_ball_values_around"]["700"] == 3
    assert compat["gyro_first_above_0_5_rad_s_ms"] == 720
    assert compat["gyro_magnitude_at_first_above_0_5_rad_s"] > 0.5
    assert compat["gyro_magnitude_at_700ms_rad_s"] < 0.5
    assert compat["gap_ms"] == 40.0 and compat["within_contact_under_literal_rule"] is False
    assert "문턱값이나 판정 규칙을 변경하지 않는다" in compat["warning"]
    # 오른발 없음 → 양발 CNN-LSTM/비대칭/30초 분석 미실시, t0_ms 임의 생성 금지
    assert result["two_foot"]["feet_present"] == ["left"] and result["two_foot"]["two_foot_ready"] is False
    assert result["two_foot"]["cnn_lstm_dual_foot_inference"]["performed"] is False
    assert result["two_foot"]["left_right_asymmetry"]["performed"] is False
    assert result["thirty_second_analysis"]["performed"] is False
    assert result["server_packet_roadmap"]["t0_ms"] is None
    assert result["server_packet_roadmap"]["t0_ms_generated"] is False
    assert result["server_packet_roadmap"]["ready_for_live_packet"] is False


def test_bom_comments_duplicates_reverse_onesided_blanks_and_zero(tmp_path):
    imu = tmp_path / "imu.csv"
    fsr = tmp_path / "fsr.csv"
    # UTF-8 BOM + # 주석 + 역순(40 -> 20) + 중복 t_ms=20 + 빈칸과 실제 0 혼재
    imu_text = (
        "# 설명\n"
        "t_ms,ax,ay,az,gx,gy,gz\n"
        "0,0,0,0,0,0,0\n"
        "40,4,4,4,4,4,4\n"
        "20,2,2,2,2,2,2\n"
        "20,9,9,9,9,9,9\n"
        "60,,,,,,\n"
        "80,8,8,8,8,8,8\n"
    )
    fsr_text = (
        "# 설명\n"
        "t_ms,fsr_heel,fsr_ball\n"
        "0,0,0\n"
        "40,40,40\n"
        "20,20,20\n"
        "20,21,21\n"
        "60,6,7\n"
    )
    imu.write_bytes(b"\xef\xbb\xbf" + imu_text.encode("utf-8"))
    fsr.write_bytes(b"\xef\xbb\xbf" + fsr_text.encode("utf-8"))
    result = sensor_csv.analyze_record(imu, fsr, side="left")
    rep_i, rep_f = result["file_reports"]["imu"], result["file_reports"]["fsr"]
    assert rep_i["had_bom"] is True and rep_i["comments_skipped"] == 1
    assert rep_i["data_row_count"] == 6 and rep_i["unique_row_count"] == 5
    assert rep_i["duplicate_count"] == 1 and rep_i["duplicates"][0]["t_ms"] == 20
    assert rep_i["out_of_order_detected"] is True and rep_i["out_of_order"][0]["t_ms"] == 20
    assert rep_f["duplicate_count"] == 1 and rep_f["out_of_order_detected"] is True
    # 행 번호가 아니라 t_ms로 병합: 20ms의 첫 행(2) 유지, 중복 9/21은 버림
    timeline = sensor_csv.merge_imu_fsr(sensor_csv.parse_sensor_csv(imu, "imu"), sensor_csv.parse_sensor_csv(fsr, "fsr"))["timeline"]
    t20 = next(x for x in timeline if x["t_ms"] == 20)
    assert t20["imu"]["ax"] == 2 and t20["fsr_heel"] == 20 and t20["fsr_ball"] == 20
    # 한쪽 파일에만 있는 시각
    assert result["merge"]["imu_only_times"] == [80]
    assert result["merge"]["fsr_only_times"] == []  # 60은 FSR 행도 있음(값 6,7)
    # 60은 IMU 빈칸(6축 None), FSR 6,7 보존; 80은 IMU만 있고 FSR 없음
    b = result["bundles"][0]
    inv60 = next(x for x in b["invalid_rows"] if x["t_ms"] == 60)
    assert inv60["sample_9"] == [60, None, None, None, None, None, None, 6, 7]
    assert inv60["fsr_heel"] == 6 and inv60["fsr_ball"] == 7
    inv80 = next(x for x in b["invalid_rows"] if x["t_ms"] == 80)
    assert inv80["sample_9"] == [80, 80, 80, 80, 80, 80, 80, None, None] or inv80["sample_9"][-2:] == [None, None]
    # 실제 0과 빈칸 구분 보고
    assert result["merge"]["zero_cell_count"] > 0 and result["merge"]["blank_cell_count"] > 0
    assert result["merge"]["zero_cell_count"] > 0
    # 0ms 행은 실제 0값이므로 정상 변환 가능, 빈칸은 결측으로 남아 무효 행
    valid_ts = [r[0] for r in b["rows"]]
    assert 0 in valid_ts and 20 in valid_ts and 40 in valid_ts
    assert all(len(row) == 11 and row[1] is not None and row[2] is not None for row in b["rows"])
    # 0값은 0으로 보존
    row0 = next(row for row in b["rows"] if row[0] == 0)
    assert row0 == [0, 0, 0, None, None, 0, 0, 0, 0, 0, 0]
    # 한쪽만 있는 90ms 추가 시 imu_only/fsr_only 각각 보고
    fsr.write_bytes(b"\xef\xbb\xbf" + (fsr_text + "100,1,2\n").encode("utf-8"))
    result2 = sensor_csv.analyze_record(imu, fsr, side="left")
    assert result2["merge"]["imu_only_times"] == [80]
    assert result2["merge"]["fsr_only_times"] == [100]
    assert any(x["t_ms"] == 100 and x["sample_9"][1:7] == [None] * 6 for x in result2["bundles"][0]["invalid_rows"])


def test_explicit_sample9_v1_conversion_time_split_and_validator_boundary():
    # t_ms=1120 -> 두 번째 1초 묶음 rel_ms=120
    sample = [1120, 130, -49, 4026, -13, 14, -7, 5, 2]
    row = sensor_csv.sample9_to_v1_row(sample)
    assert row == [120, 5, 2, None, None, 130, -49, 4026, -13, 14, -7]
    assert validate_row(row) == []
    assert sensor_csv.v1_row_to_sample9(row, second_start_ms=1000) == sample
    # 0과 4095 자체는 유효, 범위 밖/결측은 변환 불가 예외
    row_bounds = sensor_csv.sample9_to_v1_row([2980, 1, 2, 3, 4, 5, 6, 0, 4095])
    assert row_bounds[:3] == [980, 0, 4095]
    for bad in (
        [0, None, 0, 0, 0, 0, 0, 5, 2],
        [0, 1, 2, 3, 4, 5, 6, None, 2],
        [0, 1, 2, 3, 4, 5, 6, 4096, 2],
        [0, 1, 2, 3, 4, 5, 6, 2, -1],
        [0, 1, 2, 3, 4, 5, 6, 5],
    ):
        with pytest.raises(ValueError):
            sensor_csv.sample9_to_v1_row(bad)
    # 기존 v1 검증기는 약화되지 않음(결측 IMU null 금지, 11칸 강제)
    assert validate_row([0, 5, 2, None, None, None, -49, 4026, -13, 14, -7])
    assert validate_row([0, 5, 2, None, 130, -49, 4026, -13, 14, -7])
    bad_packet = {
        "format_version": "v1",
        "session_id": "s",
        "side": "left",
        "device_id": "d",
        "boot_id": "b",
        "seq": 0,
        "t0_ms": 0,
        "rows": [[0, 5, 2, None, None, None, -49, 4026, -13, 14, -7]],
    }
    packet, errors = normalize_packet(bad_packet)
    assert packet is None and any("유한한 숫자" in e for e in errors)


def test_server_lsb_8g_500dps_converts_exactly_once():
    calibration = {
        "required": True,
        "status": "calibrated",
        "sides": {
            "left": {
                "status": "calibrated",
                "data": {"gyro_bias_rad_s": [0.0, 0.0, 0.0], "accel_offset_m_s2": [0.0, 0.0, 0.0], "accel_scale": [1.0, 1.0, 1.0]},
            }
        },
    }
    meta = dict(sensor_csv.PACKET_METADATA)
    meta["imu_calibrated"] = False
    rows = [[0, 5, 2, None, None, 130, -49, 4026, -13, 14, -7]]
    out, info = transform_packet_rows(rows, side="left", source="arduino_realtime", is_public_replay=False, sensor_meta=meta, calibration=calibration)
    assert info["register_lsb_conversion_applied"] is True and info["unit_conversion_applied"] is True
    assert info["imu_calibration_applied"] is True
    expected_accel, expected_gyro = mpu6050_to_common([[130 / 4096, -49 / 4096, 4026 / 4096]], [[-13 / 65.5, 14 / 65.5, -7 / 65.5]])
    for i, idx in enumerate((5, 6, 7)):
        assert out[0][idx] == pytest.approx(float(expected_accel[0][i]))
        assert out[0][idx] == pytest.approx([130, -49, 4026][i] / 4096 * 9.80665)
    for i, idx in enumerate((8, 9, 10)):
        assert out[0][idx] == pytest.approx(float(expected_gyro[0][i]))
        assert out[0][idx] == pytest.approx([-13, 14, -7][i] / 65.5 * math.pi / 180)
    # calibration gate: 펌웨어 보정 여부를 true로 단정하지 않으며, 서버 보정을 한 번만 적용한다.
    meta_fw = dict(meta)
    meta_fw["imu_calibrated"] = True
    out_fw, info_fw = transform_packet_rows(rows, side="left", source="arduino_realtime", is_public_replay=False, sensor_meta=meta_fw, calibration=calibration)
    assert info_fw["imu_calibration_applied"] is False and info_fw["firmware_calibrated"] is True
    for idx in (5, 6, 7, 8, 9, 10):
        assert out_fw[0][idx] == pytest.approx(out[0][idx])


def test_dual_foot_common_2s_window_requires_all_valid_12ch_samples():
    imu_path, fsr_path = example_paths()
    result = sensor_csv.analyze_record(imu_path, fsr_path, side="left")
    left_bundles = result["bundles"]
    # 오른발은 구조 검증용 완전한 3초 fixture(예시 파일을 실측처럼 등록하는 것이 아님)
    right_bundles = []
    for sec in range(3):
        rows = []
        for rel in range(0, 1000, 20):
            rows.append([rel, 100, 100, None, None, 10, -5, 4000, -1, 2, -3])
        right_bundles.append({"bundle_index": sec, "second_start_ms": sec * 1000, "rows": rows})
    dual = sensor_csv.check_dual_foot_windows(left_bundles, right_bundles, window_seconds=2)
    # 왼발 0~980 구간은 740 결측 때문에 불완전, 1000~2980 구간은 정상 → 공통 2초 창 1개
    assert dual["ready"] is True and dual["common_window_count"] == 1
    assert dual["windows"][0]["start_ms"] == 1000 and dual["windows"][0]["valid_12ch_samples"] == 100
    assert dual["left_valid_times"] == 149 and dual["right_valid_times"] == 150
    # 결측이 있는 구간을 0/보간으로 채우지 않으므로 시작 0ms 창은 성립하지 않는다.
    assert all(w["start_ms"] != 0 for w in dual["windows"])


def _right_packet(sec: int, session_id: str, pair: str, t0_ms: int) -> dict:
    packet = build_packet(session_id=session_id, participant_id="B", device_pair_id=pair, side="right", seq=sec, t0_ms=t0_ms, scenario="normal")
    packet["imu_calibrated"] = False
    packet["imu_units"] = "mpu6050_lsb"
    packet["mpu6050_accel_range_g"] = 8
    packet["mpu6050_gyro_range_dps"] = 500
    packet["pressure_mode"] = "adc"
    for row in packet["rows"]:
        ax, ay, az = row[5], row[6], row[7]
        gx, gy, gz = row[8], row[9], row[10]
        row[5] = int(round(ax / 9.80665 * 4096))
        row[6] = int(round(ay / 9.80665 * 4096))
        row[7] = int(round(az / 9.80665 * 4096))
        row[8] = int(round(gx * 180 / math.pi * 65.5))
        row[9] = int(round(gy * 180 / math.pi * 65.5))
        row[10] = int(round(gz * 180 / math.pi * 65.5))
        row[1] = int(round(max(0.0, min(1.0, row[1])) * 4095))
        row[2] = int(round(max(0.0, min(1.0, row[2])) * 4095))
    return packet


def test_missing_imu_row_blocks_inference_and_recovers_after_enough_valid_samples(tmp_path):
    imu_path, fsr_path = example_paths()
    result = sensor_csv.analyze_record(imu_path, fsr_path, side="left")
    service = WalkCareService(tmp_path / "csv_missing.db", device_token="test-csv", model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        sid, pair = "csv-left-example", "CSV-EX-PAIR"
        service.register_sensor_session({"session_id": sid, "participant_id": "B", "device_pair_id": pair, "source": "arduino_realtime", "wear_state": "worn", "measurement_active": True})
        # 오프라인 테스트용 보정 fixture(현장 보정값 아님) — LSB/ADC 변환 경로만 활성화
        cal = {
            "device_pair_id": pair, "side": "both", "status": "calibrated",
            "gyro_bias_rad_s": [0.0, 0.0, 0.0], "accel_offset_m_s2": [0.0, 0.0, 0.0], "accel_scale": [1.0, 1.0, 1.0],
            "gravity_m_s2": 9.80665, "sample_rate_hz": 50.0, "axis_orientation": "test fixture only",
            "pressure_heel_unloaded": 0.0, "pressure_ball_unloaded": 0.0, "pressure_heel_worn": 1.0, "pressure_ball_worn": 1.0,
            "adc_heel_unloaded": 0, "adc_heel_worn": 4095, "adc_ball_unloaded": 0, "adc_ball_worn": 4095,
            "saturation_accel": False, "saturation_gyro": False,
        }
        assert service.submit_sensor_calibration(cal)["ok"] is True
        meta = dict(result["packet_metadata"])
        for sec in range(3):
            bundle = result["bundles"][sec]
            left_payload = {
                "format_version": "v1", "session_id": sid, "device_pair_id": pair, "side": "left",
                "device_id": "esp32c3-left-csv", "boot_id": "left-boot-csv", "seq": sec,
                "t0_ms": BASE_MS + sec * 1000, "imu_calibrated": False, **meta, "rows": bundle["rows"],
            }
            # 왼발 v1 변환 불가 행(740ms)은 보내지 않는다: 0/보간 없이 그 구간을 비워 둔다.
            assert len(left_payload["rows"]) == (49 if sec == 0 else 50)
            rp = _right_packet(sec, sid, pair, BASE_MS + sec * 1000)
            service.ingest_sensor_packet(left_payload)
            service.ingest_sensor_packet(rp)
            snap = service.get_sensor_session_snapshot(sid)
            if sec == 1:
                # 왼발 0초(49)+1초(50)=99샘플: 2초 창 미완성 → 정상 추론 금지
                assert snap["ml_window"]["valid"] is False
                assert snap["ml"]["prediction_status"] == "hold"
                assert snap["display"]["state"] not in ("walking", "standing")
            if sec == 2:
                # 1초+2초의 정상 샘플 100개가 확보되면 같은 세션에서 다시 판정 가능
                assert snap["ml_window"]["valid"] is True
                assert snap["ml"]["prediction_status"] == "predicted"
                assert snap["display"]["state"] in ("walking", "standing")
                assert snap["processing"]["register_lsb_conversion_packets"] == 6
                assert snap["processing"]["pressure_adc_conversion_applied_packets"] == 6
    finally:
        service.close()

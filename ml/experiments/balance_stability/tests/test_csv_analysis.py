from __future__ import annotations

import json
import math
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[4]
MODULE_DIR = ROOT / "ml/experiments/balance_stability"
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

from balance_features import DEFAULT_CONFIG, analyze_balance  # noqa: E402
from csv_loader import load_foot_csv, synchronize_feet  # noqa: E402

HEADER = "t_ms,ax,ay,az,gx,gy,gz,fsr_heel,fsr_ball"
RAW_GX_FOR_0_3_RAD_S = int(round(0.3 / (math.pi / 180.0 / 65.5)))


def _write_csv(path: Path, rows: list[list[object]], header: str = HEADER) -> None:
    lines = ["# synthetic test csv", header]
    lines.extend(",".join(str(v) for v in row) for row in rows)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def _row(t_ms: object, heel: object, ball: object, gx: object = RAW_GX_FOR_0_3_RAD_S) -> list[object]:
    return [t_ms, 0, 0, 4096, gx, 0, 0, heel, ball]


def _pulses(t_ms: np.ndarray, intervals: list[tuple[float, float]]) -> np.ndarray:
    out = np.zeros(len(t_ms), dtype=np.float64)
    for start, end in intervals:
        out[(t_ms >= start) & (t_ms < end)] = 4000.0
    return out


def _write_clean_pair(tmp_path: Path) -> tuple[Path, Path]:
    t = np.arange(0, 6000, 20, dtype=np.float64)
    left_heel = _pulses(t, [(400, 700), (1600, 1900), (2800, 3100), (4000, 4300)])
    right_heel = _pulses(t, [(1000, 1200), (2200, 2400), (3400, 3600), (4600, 4800)])
    left_ball = _pulses(t, [(600, 1300), (1800, 2500), (3000, 3700), (4200, 4900)])
    right_ball = _pulses(t, [(1100, 1300), (2300, 2500), (3500, 3700), (4700, 4900)])
    left_path = tmp_path / "left.csv"
    right_path = tmp_path / "right.csv"
    _write_csv(left_path, [_row(int(ti), int(lh), int(lb)) for ti, lh, lb in zip(t, left_heel, left_ball)])
    _write_csv(right_path, [_row(int(ti), int(rh), int(rb)) for ti, rh, rb in zip(t, right_heel, right_ball)])
    return left_path, right_path


def test_csv_loader_duplicates_conflicts_out_of_order_missing_and_gyro_units(tmp_path):
    path = tmp_path / "left.csv"
    rows = [
        _row(0, 0, 0),
        _row(20, 4000, 0),
        _row(60, 4000, 0),
        _row(40, 4000, 0),
        _row(60, 4000, 0),
        _row(80, 4000, 0),
        _row(80, 0, 4000),
        _row(100, "", 0),
        _row("abc", 0, 0),
        _row(140, 0, 0),
    ]
    _write_csv(path, rows)
    parsed = load_foot_csv(path, "left", gyro_units="auto")
    qc = parsed["qc"]
    assert qc["data_row_count"] == 10
    assert qc["valid_timestamp_row_count"] == 9
    assert qc["invalid_timestamp_row_count"] == 1
    assert qc["unique_timestamp_count"] == 7
    assert qc["duplicate_row_count"] == 2
    assert qc["duplicate_identical_count"] == 1
    assert qc["conflicting_duplicate_count"] == 1
    assert qc["conflicting_duplicate_times_ms"] == [80.0]
    assert qc["out_of_order_row_count"] == 1
    assert qc["missing_pressure_cell_count"] == 1
    assert qc["t_ms_strictly_increasing"] is True
    assert qc["gyro_units_input"] == "raw_lsb_8g_500dps"
    assert "assumed_current_firmware_raw_mpu6050_lsb_8g_500dps" in qc["gyro_units_basis"]
    assert qc["comment_lines_skipped"] == 1
    assert "duplicate_timestamp_rows_2" in qc["quality_issues"]
    assert "conflicting_duplicate_timestamps_1" in qc["quality_issues"]
    assert "out_of_order_rows_1" in qc["quality_issues"]
    assert "pressure_missing_cells_1" in qc["quality_issues"]
    t = parsed["t_ms"]
    assert list(t) == [0.0, 20.0, 40.0, 60.0, 80.0, 100.0, 140.0]
    idx80 = int(np.where(t == 80.0)[0][0])
    assert np.isnan(parsed["heel"][idx80]) and np.isnan(parsed["ball"][idx80])
    idx100 = int(np.where(t == 100.0)[0][0])
    assert np.isnan(parsed["heel"][idx100]) and parsed["ball"][idx100] == 0.0
    assert parsed["gyro"][0, 0] == pytest.approx(0.3, abs=1e-4)
    assert parsed["t_ms"].dtype == np.float64

    parsed_rad = load_foot_csv(path, "left", gyro_units="rad_s")
    assert parsed_rad["qc"]["gyro_units_input"] == "rad_s"
    assert parsed_rad["qc"]["gyro_conversion"] == "none"
    assert parsed_rad["gyro"][0, 0] == pytest.approx(float(RAW_GX_FOR_0_3_RAD_S))


def test_csv_sync_aligns_by_timestamp_offset_withholds_missing_without_fill(tmp_path):
    t = np.arange(0, 2001, 20, dtype=np.float64)
    left_heel = _pulses(t, [(200, 400), (800, 1000), (1400, 1600)])
    right_heel = _pulses(t, [(300, 500), (900, 1100), (1500, 1700)])
    left_path = tmp_path / "left.csv"
    right_path = tmp_path / "right.csv"
    _write_csv(left_path, [_row(int(ti), int(h), 0) for ti, h in zip(t, left_heel)])
    right_rows = [_row(int(ti), int(h), 0) for ti, h in zip(t, right_heel) if not (600 <= ti < 800)]
    _write_csv(right_path, right_rows)
    left = load_foot_csv(left_path, "left")
    right = load_foot_csv(right_path, "right")
    sync = synchronize_feet(left, right, right_offset_ms=100.0, tolerance_ms=8.0)
    assert sync["status"] == "aligned_with_missing_or_dt_mismatch"
    grid = sync["t_ms"]
    assert grid is not None
    assert grid[0] == pytest.approx(100.0)
    assert grid[-1] == pytest.approx(2000.0)
    assert len(grid) == 96
    qc = sync["time_sync"]
    assert qc["left_offset_applied_ms"] == 0.0
    assert qc["right_offset_applied_ms"] == 100.0
    assert qc["left"]["missing_sample_count"] == 0
    assert qc["right"]["missing_sample_count"] == 10
    assert qc["right"]["matched_sample_count"] == 86
    assert any("time_sync_right_missing_grid_samples_10" in x for x in sync["side_quality_issues"]["right"])
    assert sync["side_quality_issues"]["left"] == []
    idx800 = int(np.where(grid == 800.0)[0][0])
    assert np.isnan(sync["right"]["heel"][idx800])
    assert np.isfinite(sync["left"]["heel"][idx800])
    assert np.isnan(sync["right"]["gyro"][idx800, 0])

    no_overlap = synchronize_feet(left, right, right_offset_ms=5000.0, tolerance_ms=8.0)
    assert no_overlap["status"] == "no_overlap"
    assert no_overlap["t_ms"] is None
    assert no_overlap["time_sync"]["status"] == "no_overlap"


def test_ingest_side_quality_issues_block_rag_even_with_nominally_valid_config(tmp_path):
    left_path, right_path = _write_clean_pair(tmp_path)
    left = load_foot_csv(left_path, "left")
    right = load_foot_csv(right_path, "right")
    sync = synchronize_feet(left, right)
    assert sync["status"] == "aligned_timestamp_grid"
    cfg = replace(
        DEFAULT_CONFIG,
        pressure_calibration_confirmed=True,
        pressure_thresholds_validated=True,
        gyro_calibration_confirmed=True,
        gyro_axis_calibration_confirmed=True,
        gyro_rest_threshold_validated=True,
        gyro_activity_threshold_validated=True,
    )
    clean = analyze_balance(sync["t_ms"], right=sync["right"], left=sync["left"], config=cfg)
    assert clean["rag_evidence"]["rag_eligible_metric_groups"]
    flagged = analyze_balance(
        sync["t_ms"], right=sync["right"], left=sync["left"], config=cfg,
        side_quality_issues={"left": ["duplicate_timestamp_rows_1"], "right": []},
        session_quality_issues=["duplicate_timestamp_rows_1"],
    )
    assert flagged["rag_evidence"]["rag_eligible_metric_groups"] == []
    for side in ("left", "right"):
        assert flagged["sides"][side]["heel"]["quality"] == "limited"
        assert "duplicate_timestamp_rows_1" in flagged["sides"][side]["heel"]["quality_reasons"]
        assert flagged["sides"][side]["ball"]["rag_eligible"] is False
        assert flagged["sides"][side]["gyro"]["rag_eligible"] is False
    assert flagged["bilateral"]["rag_eligible"] is False
    assert flagged["session_quality_issues"] == ["duplicate_timestamp_rows_1"]
    assert flagged["input_quality_issues"]["left"] == ["duplicate_timestamp_rows_1"]
    assert flagged["input_quality_issues"]["right"] == ["duplicate_timestamp_rows_1"]

    side_only = analyze_balance(
        sync["t_ms"], right=sync["right"], left=sync["left"], config=cfg,
        side_quality_issues={"left": ["duplicate_timestamp_rows_1"], "right": []},
    )
    assert side_only["sides"]["left"]["heel"]["rag_eligible"] is False
    assert side_only["bilateral"]["rag_eligible"] is False
    assert side_only["sides"]["right"]["heel"]["rag_eligible"] is True


def test_csv_cli_bilateral_auto_analysis_and_korean_figures(tmp_path):
    left_path, right_path = _write_clean_pair(tmp_path)
    out_dir = tmp_path / "out"
    cmd = [
        sys.executable, str(MODULE_DIR / "run_csv_analysis.py"),
        "--left-csv", str(left_path), "--right-csv", str(right_path),
        "--out-dir", str(out_dir), "--gyro-units", "raw_lsb_8g_500dps",
    ]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["status"] == "ok"
    assert payload["sync_status"] == "aligned_timestamp_grid"
    assert payload["ingest_rag_gate"]["passed"] is True
    assert payload["rag_eligible_metric_groups"] == []
    assert payload["bilateral_available"] is True
    assert payload["bilateral_quality"] == "limited"
    for name in ("balance_analysis.json", "balance_summary.json", "ingest_qc.json", "normalized_input.npz"):
        assert (out_dir / name).is_file()
    figure_dir = out_dir / "figures"
    figures = sorted(figure_dir.glob("*.png"))
    assert [p.name for p in figures] == [
        "01_pressure_contacts.png", "02_pairing_gait_timing.png", "03_gyro_quality.png",
        "04_bilateral_sensor_design.png", "05_rag_quality_gate.png",
    ]
    assert all(p.stat().st_size > 5000 for p in figures)

    summary = json.loads((out_dir / "balance_summary.json").read_text(encoding="utf-8"))
    ingest = json.loads((out_dir / "ingest_qc.json").read_text(encoding="utf-8"))
    assert ingest["sync_status"] == "aligned_timestamp_grid"
    assert ingest["files"]["left"]["gyro_units_input"] == "raw_lsb_8g_500dps"
    assert ingest["files"]["right"]["gyro_conversion"] == "raw_lsb_div_65.5_times_pi_over_180"
    assert summary["rag_eligible_metric_groups"] == []
    assert summary["sides"]["left"]["available"] and summary["sides"]["right"]["available"]
    assert summary["sides"]["left"]["heel"]["quality"] == "limited"
    assert summary["sides"]["right"]["heel"]["quality"] == "limited"
    bilateral = summary["bilateral"]
    assert bilateral["available"] is True
    assert bilateral["quality"] == "limited"
    assert bilateral["gait_timing"]["quality"] == "limited"
    assert bilateral["heel_only_support"]["quality"] == "limited"
    assert bilateral["observed_sites_support"]["quality"] == "limited"
    assert bilateral["gyro_activity_ratio"]["quality"] == "limited"
    assert bilateral["gait_timing"]["left_right_heel_contact_duration_asymmetry_ms"] == pytest.approx(100.0)
    assert bilateral["heel_only_support"]["heel_double_support_ratio"] == pytest.approx(0.0)
    assert bilateral["observed_sites_support"]["observed_sites_double_support_ratio"] > 0.0
    assert bilateral["observed_sites_support"]["basis"] == "heel_or_ball_contact_at_two_sites_not_whole_plantar_foot" or \
        bilateral["observed_sites_support"]["basis"] == "heel_or_ball_contact_at_two_measured_sites_not_whole_plantar_foot"
    assert summary["input"]["ingest_rag_gate"]["passed"] is True
    design = summary["sensor_design_validation"]["sides"]["left"]
    assert design["site_effect"]["full_plantar_contact_available"] is False
    assert design["site_effect"]["either_heel_or_ball_contact_ratio"] > design["site_effect"]["heel_contact_ratio"]
    normalized = np.load(out_dir / "normalized_input.npz")
    assert {"t_ms", "left_heel_adc", "left_ball_adc", "left_gyro_rad_s", "right_heel_adc", "right_ball_adc", "right_gyro_rad_s"} <= set(normalized.files)
    assert len(normalized["t_ms"]) == len(normalized["left_heel_adc"]) == len(normalized["right_heel_adc"])

#!/usr/bin/env python3
"""합성 배치로 좌우 CSV 내보내기·메타데이터를 시험한다(실제 측정 아님)."""
import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from export_session_csv import export_db  # noqa: E402


class ExportSessionCsvTest(unittest.TestCase):
    def test_export_units_phase_saturation_and_empty(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gps-export-") as td:
            tmp = Path(td)
            db = tmp / "t.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE batches (id INTEGER PRIMARY KEY, device_id TEXT, elder_id INTEGER, side TEXT, boot INTEGER, seq INTEGER, t0_ms INTEGER, clock TEXT, received_at_ms INTEGER, sample_count INTEGER, last_t_ms INTEGER, time_basis TEXT, samples_json TEXT, alert_type TEXT, minute_json TEXT, rate_ok INTEGER)")
            samples = [[i * 20, 0, 0, 4096, 0, 0, 0, 500, 4095] for i in range(50)]
            samples[10][1:7] = [None] * 6
            t0 = 1_800_000_000_000
            con.execute("INSERT INTO batches(device_id,elder_id,side,boot,seq,t0_ms,clock,received_at_ms,sample_count,last_t_ms,time_basis,samples_json,alert_type,minute_json,rate_ok) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("SL01-L", 9, "L", 1, 1, t0, "ntp", t0 + 980, 50, 980, "ntp", json.dumps(samples), None, None, 1))
            con.commit(); con.close()
            observer = tmp / "obs.csv"
            with open(observer, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["phase", "action_expected", "start_epoch_ms", "end_epoch_ms", "right_total_contacts", "total_steps_both_feet", "ball_max_without_load"])
                w.writerow(["no_load", "무부하", t0, t0 + 500, "", "", ""])
                w.writerow(["normal_20", "보통", t0 + 500, t0 + 1000, "20", "40", ""])
            out = tmp / "out"
            meta = export_db(db, out, "synthetic_test", str(observer))
            with open(out / "slipper_left.csv", newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 50)
            self.assertEqual(rows[0]["phase"], "no_load")
            self.assertEqual(rows[30]["phase"], "normal_20")
            self.assertEqual(rows[0]["imu_valid"], "1")
            self.assertEqual(rows[10]["imu_valid"], "0")
            self.assertEqual(rows[10]["ax_raw"], "")
            self.assertAlmostEqual(float(rows[0]["ax_mps2"]), 0.0)
            self.assertAlmostEqual(float(rows[0]["gx_dps"]), 0.0)
            self.assertEqual(rows[0]["ball_saturated"], "1")
            self.assertEqual(meta["sides"]["L"]["samples"], 50)
            self.assertEqual(meta["sides"]["L"]["imu_missing_rows"], 1)
            self.assertEqual(meta["sides"]["L"]["ball_saturation_pct"], 100.0)
            self.assertEqual(meta["sides"]["R"]["samples"], 0)
            no_load = next(p for p in meta["phases"] if p["phase"] == "no_load")
            self.assertTrue(no_load["no_load_ball_always_max"])
            with open(out / "slipper_right.csv", newline="", encoding="utf-8") as fh:
                self.assertEqual(list(csv.DictReader(fh)), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

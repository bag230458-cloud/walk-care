"""Synthetic verification of the 8014 SQLite -> v3 ingest bridge."""
from __future__ import annotations

import json
import sqlite3

from app.ingest import bridge
from app.ingest import jobs as ingest_jobs

SYNTHETIC_SAMPLES = [[i * 20, 0, 0, 4096, 0, 0, 0, 100 + i, 50 + i] for i in range(50)]


def _make_sqlite(path, rows):
    con = sqlite3.connect(path)
    con.execute(
        """
        CREATE TABLE batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL, elder_id INTEGER NOT NULL, side TEXT NOT NULL,
            boot INTEGER NOT NULL, seq INTEGER NOT NULL, t0_ms INTEGER NOT NULL,
            clock TEXT NOT NULL, fw TEXT, rssi INTEGER, sample_count INTEGER NOT NULL,
            event_count INTEGER NOT NULL, has_minute INTEGER NOT NULL, minute_steps INTEGER,
            minute_still_s INTEGER, minute_worn INTEGER, alert_type TEXT, alert_still_s INTEGER,
            first_t_ms INTEGER NOT NULL, last_t_ms INTEGER NOT NULL, rate_ok INTEGER NOT NULL,
            received_at_ms INTEGER NOT NULL, last_sample_epoch_ms INTEGER,
            time_basis TEXT NOT NULL, receive_latency_ms INTEGER,
            samples_json TEXT NOT NULL, events_json TEXT NOT NULL,
            minute_json TEXT, alert_json TEXT, UNIQUE(device_id, boot, seq)
        )
        """
    )
    for row in rows:
        con.execute(
            "INSERT INTO batches(device_id, elder_id, side, boot, seq, t0_ms, clock, fw, rssi, "
            "sample_count, event_count, has_minute, first_t_ms, last_t_ms, rate_ok, received_at_ms, "
            "time_basis, samples_json, events_json) "
            "VALUES (?, 9, ?, 1001, ?, 1799999999020, 'ntp', '1.0.0', -60, 50, 0, 0, 0, 980, 1, 1799999999999, "
            "'ntp', ?, '[]')",
            (
                row["device_id"], row["side"], row["seq"],
                json.dumps(row.get("samples", SYNTHETIC_SAMPLES), separators=(",", ":")),
            ),
        )
    con.commit()
    con.close()


def test_bridge_mirrors_synthetic_batch_once_and_restart_dedupes(conn, tmp_path):
    bridge.reset_bridge_state()
    db_path = tmp_path / "gps_test.db"
    _make_sqlite(db_path, [{"device_id": "SL01-L", "side": "L", "seq": 1}])

    first = bridge.sync_once(conn, db_path)
    assert first == {"read": 1, "stored": 1, "skipped": 0, "duplicates": 0, "errors": 0}
    assert conn.execute("SELECT count(*) AS n FROM gait_batches").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM ingest_receipts").fetchone()["n"] == 1
    conn.commit()

    # Polling again does not re-send the same row.
    second = bridge.sync_once(conn, db_path)
    assert second["read"] == 0 and second["stored"] == 0
    assert conn.execute("SELECT count(*) AS n FROM gait_batches").fetchone()["n"] == 1

    # Simulated v3 restart: SQLite already known batch is skipped by receipt lookup.
    bridge.reset_bridge_state()
    third = bridge.sync_once(conn, db_path)
    assert third == {"read": 1, "stored": 0, "skipped": 1, "duplicates": 0, "errors": 0}
    assert conn.execute("SELECT count(*) AS n FROM gait_batches").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM ingest_receipts").fetchone()["n"] == 1
    conn.commit()


def test_bridge_skips_unpaired_or_wrong_elder_rows_and_keeps_real_zero(conn, tmp_path):
    bridge.reset_bridge_state()
    db_path = tmp_path / "gps_wrong.db"
    _make_sqlite(db_path, [
        {"device_id": "SL01-R", "side": "R", "seq": 1},
        {"device_id": "SL01-R", "side": "L", "seq": 2},  # side mismatch must not be mirrored
    ])
    result = bridge.sync_once(conn, db_path)
    assert result["read"] == 2 and result["stored"] == 1 and result["skipped"] == 1
    assert conn.execute("SELECT count(*) AS n FROM gait_batches").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM gait_batches WHERE device_id = 'SL01-R'").fetchone()["n"] == 1
    conn.commit()


def test_bridge_job_is_registered_and_disabled_without_env(monkeypatch):
    assert any(func is bridge.sync_from_gps_db for _, func in ingest_jobs.JOBS)
    monkeypatch.delenv("GPS_BRIDGE_DB", raising=False)
    assert bridge.sync_from_gps_db()["enabled"] is False

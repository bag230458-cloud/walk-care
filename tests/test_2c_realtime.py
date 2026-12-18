from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from app.ml_model import FEATURE_NAMES, ModelRunner, extract_features
from app.server import create_server
from app.service import ServiceError, WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "test-device-token-2c"
BASE_MS = 1_700_000_000_000


class RealtimeServer:
    def __init__(self, db_path, token=TOKEN):
        self.db_path = str(db_path)
        self.httpd = create_server("127.0.0.1", 0, self.db_path, device_token=token)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


@contextmanager
def run_server(db_path, token=TOKEN):
    srv = RealtimeServer(db_path, token)
    try:
        yield srv
    finally:
        srv.stop()


def login(base, account_id):
    session = requests.Session()
    response = session.post(f"{base}/api/login", json={"account_id": account_id})
    assert response.status_code == 200, response.text
    return session


def register_session(service, session_id, participant="B", pair=None, source="sensor_simulator", wear_state="worn", measurement_active=True):
    pair = pair or f"SIM-PAIR-{participant}"
    return service.register_sensor_session(
        {
            "session_id": session_id,
            "participant_id": participant,
            "device_pair_id": pair,
            "source": source,
            "wear_state": wear_state,
            "measurement_active": measurement_active,
            "closed": False,
        }
    )


def send_second(service, session_id, participant, pair, t0_ms, seq, scenario, sides=("left", "right")):
    results = []
    for side in sides:
        packet = build_packet(
            session_id=session_id,
            participant_id=participant,
            device_pair_id=pair,
            side=side,
            seq=seq,
            t0_ms=t0_ms,
            scenario=scenario,
        )
        results.append(service.ingest_sensor_packet(packet))
    return results


def test_realtime_cumulative_steps_duplicate_conflict_and_pressure_series(tmp_path):
    service = WalkCareService(tmp_path / "rt.db", device_token=TOKEN)
    assert service.initialize() is True
    register_session(service, "sess-normal")
    pair = "SIM-PAIR-B"
    first = send_second(service, "sess-normal", "B", pair, BASE_MS, 0, "normal")
    snapshot = first[-1]["snapshot"]
    assert first[0]["accepted"] is True and first[1]["accepted"] is True
    assert snapshot["steps"] == {"left": 1, "right": 1, "total": 2}
    assert snapshot["valid_seconds"] == 1
    assert snapshot["stationary_seconds"] == 0
    assert snapshot["activity_state"] == "walking"
    assert snapshot["connection_status"] == "connected"
    assert snapshot["quality"] == "valid"
    assert snapshot["source"] == "sensor_simulator"
    assert snapshot["packet_count"] == 2
    assert snapshot["pressure"]["left"]["heel"] is not None
    assert len(snapshot["pressure"]["left"]["series"]) > 0
    assert len(snapshot["minute_buckets"]) == 1
    assert snapshot["minute_buckets"][0]["steps"]["total"] == 2

    second = send_second(service, "sess-normal", "B", pair, BASE_MS + 1000, 1, "normal")
    snapshot2 = second[-1]["snapshot"]
    assert snapshot2["steps"] == {"left": 2, "right": 2, "total": 4}
    assert snapshot2["valid_seconds"] == 2

    duplicate_packet = build_packet(
        session_id="sess-normal",
        participant_id="B",
        device_pair_id=pair,
        side="left",
        seq=0,
        t0_ms=BASE_MS,
        scenario="normal",
    )
    dup = service.ingest_sensor_packet(duplicate_packet)
    assert dup["accepted"] is False and dup["duplicate"] is True and dup["conflict"] is False
    assert dup["snapshot"]["steps"]["total"] == 4
    assert dup["snapshot"]["duplicate_count"] == 1

    conflict_packet = build_packet(
        session_id="sess-normal",
        participant_id="B",
        device_pair_id=pair,
        side="left",
        seq=0,
        t0_ms=BASE_MS,
        scenario="normal",
    )
    conflict_packet["rows"][0][1] = 0.9
    conflict = service.ingest_sensor_packet(conflict_packet)
    assert conflict["accepted"] is False and conflict["conflict"] is True and conflict["duplicate"] is False
    assert conflict["conflict_key"]["side"] == "left"
    assert conflict["snapshot"]["steps"]["total"] == 4
    assert conflict["snapshot"]["conflict_count"] == 1
    assert conflict["snapshot"]["quality"] == "insufficient"
    assert any("충돌" in reason for reason in conflict["snapshot"]["reasons"])


def test_realtime_stationary_seated_not_worn_stopped_and_recovery_states(tmp_path):
    service = WalkCareService(tmp_path / "states.db", device_token=TOKEN)
    assert service.initialize() is True
    now = [datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)]
    service._clock = lambda: now[0]
    register_session(service, "sess-states")
    pair = "SIM-PAIR-B"

    still = send_second(service, "sess-states", "B", pair, BASE_MS, 0, "still")
    s1 = still[-1]["snapshot"]
    assert s1["activity_state"] == "stationary"
    assert s1["steps"]["total"] == 0
    assert s1["stationary_seconds"] == 1
    assert s1["quality"] == "valid"

    seated = send_second(service, "sess-states", "B", pair, BASE_MS + 1000, 1, "seated")
    s2 = seated[-1]["snapshot"]
    assert s2["steps"]["total"] == 0
    assert s2["stationary_seconds"] == 1
    assert s2["valid_seconds"] == 2
    assert s2["activity_state"] == "pending"

    reg = service.register_sensor_session({"session_id": "sess-states", "wear_state": "not_worn"})
    assert reg["snapshot"]["activity_state"] == "not_worn"
    send_second(service, "sess-states", "B", pair, BASE_MS + 2000, 2, "still")
    s3 = service.get_sensor_session_snapshot("sess-states")
    assert s3["activity_state"] == "not_worn"
    assert s3["quality"] == "insufficient"
    assert s3["insufficient_seconds"] >= 1

    stopped = service.register_sensor_session(
        {"session_id": "sess-states", "wear_state": "worn", "measurement_active": False}
    )
    assert stopped["snapshot"]["activity_state"] == "measurement_stopped"

    register_session(service, "sess-recovery")
    normal = send_second(service, "sess-recovery", "B", pair, BASE_MS + 10_000, 0, "normal")
    assert normal[-1]["snapshot"]["activity_state"] == "walking"
    now[0] = now[0] + timedelta(seconds=3)
    stale = service.get_sensor_session_snapshot("sess-recovery")
    assert stale["connection_status"] == "stale"
    assert stale["activity_state"] == "pending"
    now[0] = now[0] + timedelta(seconds=5)
    offline = service.get_sensor_session_snapshot("sess-recovery")
    assert offline["connection_status"] == "offline"
    assert offline["activity_state"] == "pending"
    assert any("연결 끊김" in reason for reason in offline["reasons"])
    recovered = send_second(service, "sess-recovery", "B", pair, BASE_MS + 11_000, 1, "normal")
    r = recovered[-1]["snapshot"]
    assert r["connection_status"] == "connected"
    assert r["activity_state"] == "walking"
    assert r["steps"]["total"] == 4


def test_realtime_one_side_missing_and_unconfirmed_wear_are_insufficient_or_pending(tmp_path):
    service = WalkCareService(tmp_path / "missing.db", device_token=TOKEN)
    assert service.initialize() is True
    register_session(service, "sess-one-side")
    pair = "SIM-PAIR-B"
    result = send_second(service, "sess-one-side", "B", pair, BASE_MS, 0, "normal", sides=("left",))
    snapshot = result[-1]["snapshot"]
    assert snapshot["steps"]["total"] == 0
    assert snapshot["activity_state"] == "insufficient"
    assert snapshot["quality"] == "insufficient"
    assert snapshot["insufficient_seconds"] == 1
    assert any("오른발 누락" in reason for reason in snapshot["reasons"])

    register_session(service, "sess-unconfirmed", wear_state="unconfirmed")
    unconfirmed = send_second(service, "sess-unconfirmed", "B", pair, BASE_MS, 0, "normal")
    u = unconfirmed[-1]["snapshot"]
    assert u["activity_state"] == "pending"
    assert u["quality"] == "insufficient"
    assert u["wear_state"] == "unconfirmed"


def test_ml_model_contract_and_not_connected_default(tmp_path):
    service = WalkCareService(tmp_path / "ml.db", device_token=TOKEN)
    assert service.initialize() is True
    register_session(service, "sess-ml")
    send_second(service, "sess-ml", "B", "SIM-PAIR-B", BASE_MS, 0, "normal")
    snapshot = service.get_sensor_session_snapshot("sess-ml")
    ml = snapshot["ml"]
    assert ml["status"] == "not_connected"
    assert ml["enabled"] is False and ml["used"] is False
    assert ml["label"] is None and ml["label_ko"] is None and ml["probabilities"] is None
    assert "accuracy" not in ml
    assert "정확도를 표시하지" in ml["note"]

    sample = {
        "side": "left",
        "abs_ms": BASE_MS,
        "heel": 0.8,
        "ball": 0.2,
        "ax": 0.0,
        "ay": 0.0,
        "az": 1.0,
        "gx": 0.2,
        "gy": 0.0,
        "gz": 0.0,
    }
    features = extract_features([sample])
    assert features["contract_version"] == "v1"
    assert tuple(features["values"].keys()) == FEATURE_NAMES
    assert features["sample_count"] == 1

    model_file = tmp_path / "model.json"
    model_file.write_text(
        json.dumps(
            {
                "contract_version": "v1",
                "model_version": "unit-test-linear",
                "feature_names": list(FEATURE_NAMES),
                "classes": ["walking", "stationary"],
                "coefficients": [[0.0] * len(FEATURE_NAMES), [0.0] * len(FEATURE_NAMES)],
                "intercepts": [1.0, 0.0],
            }
        ),
        encoding="utf-8",
    )
    runner = ModelRunner(str(model_file))
    assert runner.status == "connected"
    prediction = runner.predict(features)
    assert prediction["used"] is True
    assert prediction["label"] == "walking"
    assert set(prediction["probabilities"]) == {"walking", "stationary"}


def test_device_token_configuration_and_validation(tmp_path):
    unconfigured = WalkCareService(tmp_path / "notoken.db", device_token=None)
    unconfigured.device_token = None
    with pytest.raises(ServiceError) as info:
        unconfigured.authenticate_device("anything")
    assert info.value.http_status == 503
    configured = WalkCareService(tmp_path / "token.db", device_token=TOKEN)
    with pytest.raises(ServiceError) as wrong:
        configured.authenticate_device("wrong")
    assert wrong.value.http_status == 401
    configured.authenticate_device(TOKEN)


def test_realtime_http_four_sessions_simulator_and_separate_daily_data(tmp_path):
    db = tmp_path / "api.db"
    with run_server(db) as srv:
        base = srv.base
        assert requests.post(f"{base}/api/sensor/sessions", json={"session_id": "x"}).status_code == 401
        assert requests.get(f"{base}/api/realtime").status_code == 401

        sim = subprocess.run(
            [
                sys.executable,
                str(ROOT / "simulator.py"),
                "--base-url",
                base,
                "--token",
                TOKEN,
                "--participant",
                "B",
                "--session-id",
                "sim-http-1",
                "--scenario",
                "normal",
                "--seconds",
                "1",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert sim.returncode == 0, sim.stderr
        assert "sim-http-1" in sim.stdout

        sw = login(base, "sw_kim")
        elder = login(base, "elder_b")
        guardian = login(base, "guardian_b")
        other_sw = login(base, "sw_other")
        guardian_a = login(base, "guardian_a")
        elder_a = login(base, "elder_a")

        sw_rt = sw.get(f"{base}/api/realtime").json()
        elder_rt = elder.get(f"{base}/api/realtime").json()
        guardian_rt = guardian.get(f"{base}/api/realtime").json()
        b_entry = next(p for p in sw_rt["participants"] if p["participant_id"] == "B")
        snapshots = [b_entry["realtime"], elder_rt["realtime"], guardian_rt["realtime"]]
        assert all(s is not None for s in snapshots)
        assert all(s["session_id"] == "sim-http-1" for s in snapshots)
        assert all(s["steps"]["total"] == 2 for s in snapshots)
        assert all(s["activity_state"] == "walking" for s in snapshots)
        assert all(s["source"] == "sensor_simulator" for s in snapshots)
        assert b_entry["daily"]["today"]["steps"] == 1550
        assert b_entry["daily"]["today"]["collection_state"] == "valid"

        assert other_sw.get(f"{base}/api/realtime").json()["participants"] == []
        assert guardian_a.get(f"{base}/api/realtime").json()["realtime"] is None
        assert elder_a.get(f"{base}/api/realtime").json()["realtime"] is None

        conn = sqlite3.connect(str(db))
        row = conn.execute(
            "SELECT steps, quality FROM observation_days WHERE participant_id='B' AND date='2026-12-18' AND source='virtual_demo_30d'"
        ).fetchone()
        conn.close()
        assert row == (1550, "valid")

        bad = build_packet(
            session_id="sim-http-1",
            participant_id="B",
            device_pair_id="SIM-PAIR-B",
            side="left",
            seq=0,
            t0_ms=BASE_MS,
            scenario="normal",
        )
        bad["rows"] = [r[:10] for r in bad["rows"]]
        bad["seq"] = 99
        bad["rows"][0][0] = 0
        response = requests.post(f"{base}/api/sensor/packets", headers={"X-Device-Token": TOKEN}, json=bad)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_sensor_packet"

        js = requests.get(f"{base}/static/app.js").text
        assert "/api/realtime" in js and "data-realtime-slot" in js and "renderRealtimeOperator" in js

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from app.server import create_server
from app.service import WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "ml" / "models"
TOKEN = "test-device-token-2e"
BASE_MS = 1_700_000_000_000


class ServerThread:
    def __init__(self, db_path):
        self.httpd = create_server("127.0.0.1", 0, db_path, device_token=TOKEN, model_dir=MODEL_DIR)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


@contextmanager
def run_server(db_path):
    srv = ServerThread(db_path)
    try:
        yield srv
    finally:
        srv.stop()


def register(service, session_id, participant="B", pair="SIM-PAIR-B", source="sensor_simulator", wear="worn", measurement=True):
    return service.register_sensor_session(
        {
            "session_id": session_id,
            "participant_id": participant,
            "device_pair_id": pair,
            "source": source,
            "wear_state": wear,
            "measurement_active": measurement,
            "closed": False,
        }
    )


def send_second(service, session_id, participant, pair, second, scenario="normal", sides=("left", "right"), t0_base=BASE_MS):
    results = []
    for side in sides:
        payload = build_packet(
            session_id=session_id,
            participant_id=participant,
            device_pair_id=pair,
            side=side,
            seq=second,
            t0_ms=t0_base + second * 1000,
            scenario=scenario,
        )
        results.append(service.ingest_sensor_packet(payload))
    return results


def test_realtime_uses_imu_model_four_models_and_clears_prediction_on_gating(tmp_path):
    service = WalkCareService(tmp_path / "realtime.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        clock = [datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)]
        service._clock = lambda: clock[0]
        register(service, "sess-2e")
        send_second(service, "sess-2e", "B", "SIM-PAIR-B", 0)
        first = service.get_sensor_session_snapshot("sess-2e")
        assert first["ml_window"]["valid"] is False
        assert first["display"]["state"] == "preparing"
        assert first["ml"]["prediction_status"] == "hold"
        assert first["steps"]["total"] == 2

        send_second(service, "sess-2e", "B", "SIM-PAIR-B", 1)
        snap = service.get_sensor_session_snapshot("sess-2e")
        assert snap["active_model"] == "cnn_lstm"
        assert set(snap["ml_models"]) == {"lr", "xgb", "cnn1d", "cnn_lstm"}
        assert all(m["status"] == "connected" for m in snap["ml_models"].values())
        assert all(m["label"] == "walking" for m in snap["ml_models"].values())
        assert snap["ml"]["status"] == "connected"
        assert snap["ml"]["prediction_status"] == "predicted"
        assert snap["ml"]["label"] == "walking"
        assert snap["display"]["state"] == "walking"
        assert "현재 걷고" in snap["display"]["label"]
        assert snap["model_agreement"]["all_agree"] is True
        assert snap["model_rule"]["agreement"] is True
        assert snap["steps"]["total"] == 4
        assert snap["calibration"]["status"] == "simulation"
        assert snap["source"] == "sensor_simulator"
        assert len(snap["imu_series"]["left"]) > 0
        assert snap["activity_history"]

        register(service, "sess-2e", wear="not_worn")
        worn_off = service.get_sensor_session_snapshot("sess-2e")
        assert worn_off["display"]["state"] == "not_worn"
        assert worn_off["ml"]["used"] is False and worn_off["ml"]["label"] is None and worn_off["ml"]["probabilities"] is None
        service.register_sensor_session({"session_id": "sess-2e", "wear_state": "worn", "measurement_active": False})
        stopped = service.get_sensor_session_snapshot("sess-2e")
        assert stopped["display"]["state"] == "measurement_stopped"
        assert stopped["ml"]["label"] is None and stopped["ml"]["probabilities"] is None

        register(service, "sess-2e", measurement=True)
        clock[0] = clock[0] + timedelta(seconds=10)
        offline = service.get_sensor_session_snapshot("sess-2e")
        assert offline["connection_status"] == "offline"
        assert offline["display"]["state"] == "disconnected"
        assert offline["ml"]["used"] is False and offline["ml"]["label"] is None

        register(service, "sess-one-side")
        send_second(service, "sess-one-side", "B", "SIM-PAIR-B", 0, sides=("left",))
        send_second(service, "sess-one-side", "B", "SIM-PAIR-B", 1, sides=("left",))
        one_side = service.get_sensor_session_snapshot("sess-one-side")
        assert one_side["ml_window"]["valid"] is False
        assert one_side["ml"]["used"] is False
        assert one_side["display"]["state"] in ("hold", "preparing")
        assert "sensor_missing" in one_side["ml"]["hold_reason"] or "insufficient" in one_side["ml"]["hold_reason"]
    finally:
        service.close()


def test_arduino_calibration_gates_model_then_allows_after_submit(tmp_path):
    service = WalkCareService(tmp_path / "cal.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        service.register_sensor_session(
            {
                "session_id": "sess-arduino",
                "participant_id": "B",
                "device_pair_id": "ESP32-PAIR-B",
                "source": "arduino_realtime",
                "wear_state": "worn",
                "measurement_active": True,
            }
        )
        for second in range(2):
            for side in ("left", "right"):
                payload = build_packet(
                    session_id="sess-arduino",
                    participant_id="B",
                    device_pair_id="ESP32-PAIR-B",
                    side=side,
                    seq=second,
                    t0_ms=BASE_MS + second * 1000,
                    scenario="normal",
                )
                service.ingest_sensor_packet(payload)
        before = service.get_sensor_session_snapshot("sess-arduino")
        assert before["calibration"]["required"] is True
        assert before["calibration"]["status"] == "uncalibrated"
        assert before["display"]["state"] == "calibration_required"
        assert before["ml"]["hold_reason"] == "calibration_required"

        calibration_payload = {
            "device_pair_id": "ESP32-PAIR-B",
            "side": "both",
            "status": "calibrated",
            "gyro_bias_rad_s": [0.001, 0.0, -0.002],
            "accel_offset_m_s2": [0.0, 0.0, 0.0],
            "accel_scale": [1.0, 1.0, 1.0],
            "gravity_m_s2": 9.80665,
            "sample_rate_hz": 50.0,
            "axis_orientation": "left/right physical axes verified (test fixture)",
            "pressure_heel_unloaded": 0.02,
            "pressure_ball_unloaded": 0.02,
            "pressure_heel_worn": 0.8,
            "pressure_ball_worn": 0.8,
            "saturation_accel": False,
            "saturation_gyro": False,
        }
        res = service.submit_sensor_calibration(calibration_payload)
        assert res["ok"] is True and res["status"] == "calibrated"
        after = service.get_sensor_session_snapshot("sess-arduino")
        assert after["calibration"]["status"] == "calibrated"
        assert after["calibration"]["required"] is True
        assert after["ml"]["prediction_status"] == "predicted"
        assert after["ml"]["label"] == "walking"
        assert after["display"]["state"] == "walking"

        with pytest.raises(Exception):
            service.submit_sensor_calibration({"device_pair_id": "ESP32-PAIR-B", "side": "both", "status": "calibrated"})
    finally:
        service.close()


def test_replay_controller_sequential_pause_resume_stop(tmp_path):
    service = WalkCareService(tmp_path / "replay.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        catalog = service.replay.catalog()
        if not catalog["participants"]:
            pytest.skip("SIMUL raw data not available")
        chosen = next((p for p in catalog["participants"] if p["participant_id"] == 7), catalog["participants"][0])
        file_name = chosen["files"][0]
        sw = service.authenticate(service.login("sw_kim")["token"])
        status = service.start_replay(sw, {"participant_id": "B", "simul_participant_id": chosen["participant_id"], "file": file_name, "speed": 4})
        assert status["state"] == "running"
        deadline = time.time() + 4.0
        while time.time() < deadline and service.replay.status().get("tick", 0) < 2:
            time.sleep(0.05)
        live = service.replay.status()
        assert live["tick"] >= 2, live
        # 좌우 패킷은 비동기로 도착할 수 있으므로 같은 구간 양발 패킷이 확보된 뒤의 스냅샷을 기다린다.
        snap = service.get_sensor_session_snapshot(live["session_id"])
        wait_deadline = time.time() + 4.0
        while time.time() < wait_deadline and not snap["ml_window"]["valid"]:
            time.sleep(0.05)
            snap = service.get_sensor_session_snapshot(live["session_id"])
        assert snap["source"] == "simul_public_replay"
        assert snap["data_kind"] == "public_replay_imu"
        assert snap["pressure_available"] is False
        assert snap["rule_available"] is False
        assert snap["steps"]["total"] is None
        assert snap["pressure"]["left"]["heel"] is None
        assert snap["ml_window"]["valid"] is True
        assert snap["ml"]["prediction_status"] == "predicted"
        assert snap["display"]["state"] in ("walking", "standing")
        assert "SIMUL" in snap["source_label"]

        paused = service.pause_replay(sw)
        assert paused["state"] == "paused"
        resumed = service.resume_replay(sw)
        assert resumed["state"] == "running"
        stopped = service.stop_replay(sw)
        assert stopped["state"] == "stopped"
    finally:
        service.close()


def test_http_realtime_model_three_roles_and_static_ui(tmp_path):
    with run_server(tmp_path / "http2e.db") as srv:
        base = srv.base
        headers = {"X-Device-Token": TOKEN}
        reg = requests.post(
            f"{base}/api/sensor/sessions",
            headers=headers,
            json={
                "session_id": "sess-http-2e",
                "participant_id": "B",
                "device_pair_id": "SIM-PAIR-B",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
            },
        )
        assert reg.status_code == 200, reg.text
        for second in range(2):
            for side in ("left", "right"):
                payload = build_packet(
                    session_id="sess-http-2e",
                    participant_id="B",
                    device_pair_id="SIM-PAIR-B",
                    side=side,
                    seq=second,
                    t0_ms=BASE_MS + second * 1000,
                    scenario="normal",
                )
                resp = requests.post(f"{base}/api/sensor/packets", headers=headers, json=payload)
                assert resp.status_code == 200, resp.text
        sw = requests.Session(); assert sw.post(f"{base}/api/login", json={"account_id": "sw_kim"}).status_code == 200
        elder = requests.Session(); assert elder.post(f"{base}/api/login", json={"account_id": "elder_b"}).status_code == 200
        guardian = requests.Session(); assert guardian.post(f"{base}/api/login", json={"account_id": "guardian_b"}).status_code == 200
        sw_rt = sw.get(f"{base}/api/realtime").json()
        b_entry = next(p for p in sw_rt["participants"] if p["participant_id"] == "B")
        elder_rt = elder.get(f"{base}/api/realtime").json()["realtime"]
        guardian_rt = guardian.get(f"{base}/api/realtime").json()["realtime"]
        for snap in (b_entry["realtime"], elder_rt, guardian_rt):
            assert snap["active_model"] == "cnn_lstm"
            assert snap["ml"]["label"] == "walking"
            assert snap["display"]["state"] == "walking"
            assert snap["steps"]["total"] == 4
        assert b_entry["daily"]["today"]["steps"] == 1550
        catalog = sw.get(f"{base}/api/replay/catalog").json()
        assert "participants" in catalog and len(catalog["participants"]) > 0
        app_js = requests.get(f"{base}/static/app.js").text
        assert "replay-start" in app_js and "모델별 실시간 추론 비교" in app_js and "가속도 크기 시계열" in app_js
        assert "data-realtime-slot" in app_js

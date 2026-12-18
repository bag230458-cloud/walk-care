"""3단계 확장: 기기 등록 회귀, 다지표 기준선, 실시간→일별 연결, API."""
from __future__ import annotations

import copy
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from app import baseline
from app.server import create_server
from app.service import DEMO_DEADLINE_DATE, WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "test-device-token-stage3"
BASE_MS = 1_700_000_000_000
KST = timezone(timedelta(hours=9))
START = date(2026, 11, 19)
A_WEEK = [1250, 1350, 1450, 1550, 1650, 1750, 1850]
B_WEEK = [3400, 3600, 3800, 4000, 4200, 4400, 4600]
A_INITIAL = A_WEEK * 4
B_INITIAL = B_WEEK * 4


def records_from(values, start=START):
    out = []
    for i, value in enumerate(values):
        d = (start + timedelta(days=i)).isoformat()
        if isinstance(value, dict):
            out.append({"date": d, **value})
        elif value is None:
            out.append({"date": d, "steps": None, "quality": "missing"})
        else:
            out.append({"date": d, "steps": value, "quality": "valid"})
    return out


def kst_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def register_live(service, session_id, pair, *, source="arduino_realtime", participant="B"):
    service.register_sensor_session(
        {
            "session_id": session_id,
            "participant_id": participant,
            "device_pair_id": pair,
            "source": source,
            "wear_state": "worn",
            "measurement_active": True,
        }
    )


def send_seconds(service, session_id, pair, start_ms, seconds, *, scenario="normal"):
    for sec in range(seconds):
        for side in ("left", "right"):
            service.ingest_sensor_packet(
                build_packet(
                    session_id=session_id,
                    participant_id="B",
                    device_pair_id=pair,
                    side=side,
                    seq=sec,
                    t0_ms=start_ms + sec * 1000,
                    scenario=scenario,
                )
            )


def test_new_sensor_device_pair_does_not_hide_existing_virtual_daily_data(tmp_path):
    service = WalkCareService(tmp_path / "pair.db", device_token=TOKEN)
    assert service.initialize() is True
    try:
        sw = service.authenticate(service.login("sw_kim")["token"])
        before = service.get_dashboard(sw)
        b_before = next(p for p in before["participants"] if p["participant"]["id"] == "B")
        assert b_before["today"]["steps"] == 1550
        assert len(b_before["timeline"]) == 30

        # 실시간 기기 쌍 ID가 DEMO-PAIR-B보다 사전순으로 앞에 와도 가상 30일 시리즈는 유지되어야 한다.
        register_live(service, "ard-new-pair", "AAA-PAIR-B")
        register_live(service, "ard-new-pair-2", "ARD-PAIR-B")
        after = service.get_dashboard(sw)
        b_after = next(p for p in after["participants"] if p["participant"]["id"] == "B")
        assert b_after["today"]["steps"] == 1550
        assert len(b_after["timeline"]) == 30
        engine = service.get_engine_result("B")
        assert len(engine["items"]) == 30
        assert engine["items"][-1]["steps"] == 1550
        baseline_b = service.get_participant_baseline(sw, "B")
        assert baseline_b["series"]["device_pair_id"] == "DEMO-PAIR-B"
        assert baseline_b["latest"]["steps"] == 1550
        assert baseline_b["latest"]["result_status"] == "안부 확인 필요"
    finally:
        service.close()


def test_same_steps_different_personal_baseline_and_status_labels():
    a = baseline.evaluate_personal_baseline(records_from(A_INITIAL + [1600, 1550]), source_kind="virtual_demo_30d")
    b = baseline.evaluate_personal_baseline(records_from(B_INITIAL + [1600, 1550]), source_kind="virtual_demo_30d")
    a_last, b_last = a["items"][-1], b["items"][-1]
    assert a_last["steps"] == b_last["steps"] == 1550
    assert a_last["m"] == 1550 and b_last["m"] == 4000
    assert a_last["result_status"] == "평소 범위"
    assert a_last["activity_signal"] is False
    assert b_last["result_status"] == "안부 확인 필요"
    assert b_last["decline_pattern"] == "mixed"
    assert b_last["decrease_rate_pct"] == pytest.approx(61.25)
    assert a["baseline_metrics"]["steps"]["median"] == 1550
    assert b["baseline_metrics"]["steps"]["median"] == 4000
    assert a["baseline_metrics"]["steps"]["valid_observation_count"] == 28
    # 가상 일별 데이터에는 보행 특징이 없으므로 0이 아니라 미확인 유지
    assert a["baseline_metrics"]["step_interval_cv"]["status"] == "unconfirmed"
    assert a["baseline_metrics"]["step_interval_cv"]["latest"] is None
    assert a["baseline_metrics"]["activity_time_sec"]["status"] == "unconfirmed"


def test_rapid_gradual_recovery_missing_zero_status_mapping():
    b = baseline.evaluate_personal_baseline(records_from(B_INITIAL + [1600, 1550]), source_kind="demo")
    d = baseline.evaluate_personal_baseline(records_from(B_INITIAL + [3600, 3450, 3300, 3150]), source_kind="demo")
    e = baseline.evaluate_personal_baseline(records_from(B_INITIAL + [1600, 4000]), source_kind="demo")
    c = baseline.evaluate_personal_baseline(records_from(B_INITIAL + [None, None, None]), source_kind="demo")
    z = baseline.evaluate_personal_baseline(records_from(B_INITIAL + [0, 0]), source_kind="demo")
    assert b["items"][-1]["result_status"] == "안부 확인 필요"
    assert d["items"][-1]["result_status"] == "점진적인 활동량 감소"
    assert d["items"][-1]["decline_pattern"] == "cumulative_decline"
    assert d["activity_signals"] == [(START + timedelta(days=31)).isoformat()]
    assert e["activity_signals"] == []
    assert e["items"][-1]["result_status"] == "평소 범위"
    assert c["items"][28]["result_status"] == "데이터 부족"
    assert c["items"][29]["result_status"] == "기기 확인 필요"
    assert c["device_checks"] == [(START + timedelta(days=29)).isoformat()]
    assert z["items"][-1]["steps"] == 0
    assert z["items"][-1]["observation_quality"] == "유효"
    assert z["items"][-1]["result_status"] == "안부 확인 필요"
    assert baseline.result_status({"activity_status": "안부 확인", "signal_rules": ["rapid_drop"], "observation_quality": "유효", "scheduled": True})[0] == "급격한 활동량 감소"
    assert baseline.result_status({"activity_status": "형성 중", "observation_quality": "유효", "scheduled": True})[0] == "기준선 형성 중"


def _metric_day(day_index, *, steps=None, cv=None, asymmetry=None, transfer=None, activity_time=None, hour8=None):
    if steps is None:
        steps = B_WEEK[day_index % 7]
    # 28일 기준선의 MAD/σ가 0이 되지 않도록 작은 일별 변동을 둔다(중앙값은 유지).
    if cv is None:
        cv = 0.09 + (day_index % 5) * 0.005
    if asymmetry is None:
        asymmetry = 4.0 + (day_index % 5) * 0.5
    if transfer is None:
        transfer = 70.0 + (day_index % 5) * 5.0
    if activity_time is None:
        activity_time = 7000.0 + (day_index % 5) * 100.0
    if hour8 is None:
        hour8 = 580.0 + (day_index % 5) * 10.0
    return {
        "quality": "valid",
        "steps": steps,
        "metrics": {
            "activity_time_sec": activity_time,
            "stationary_time_sec": 600.0,
            "step_interval_mean_ms": 1000.0,
            "step_interval_cv": cv,
            "same_foot_step_interval_mean_ms": 2000.0,
            "same_foot_step_interval_cv": cv / 2,
            "contact_time_left_mean_ms": 250.0,
            "contact_time_right_mean_ms": 250.0 * (1 + asymmetry / 100.0),
            "contact_time_asymmetry_pct": asymmetry,
            "heel_to_ball_mean_ms": transfer,
            "activity_by_hour": {str(h): (hour8 if h == 8 else 0) for h in range(24)},
        },
    }


def test_multimetric_baseline_gait_stability_and_hourly_metrics():
    records = []
    for i in range(28):
        records.append({"date": (START + timedelta(days=i)).isoformat(), **_metric_day(i)})
    records.append({"date": (START + timedelta(days=28)).isoformat(), **_metric_day(28, steps=4000, cv=0.25, asymmetry=18.0, transfer=130.0, hour8=100)})
    demo = baseline.evaluate_personal_baseline(records, source_kind="sensor_simulator")
    latest = demo["items"][-1]
    metrics = latest["metric_baselines"]
    assert latest["result_status"] == "평소 범위"
    # 28 prior valid days + altered 29th steps=4000 -> average step count within normal range
    assert latest["metric_baselines"]["steps"]["valid_observation_count"] == 28
    assert metrics["step_interval_cv"]["median"] == pytest.approx(0.1)
    assert metrics["step_interval_cv"]["latest"] == pytest.approx(0.25)
    assert metrics["step_interval_cv"]["change_pct"] == pytest.approx(150.0)
    assert metrics["step_interval_mean_ms"]["median"] == pytest.approx(1000.0)
    assert metrics["same_foot_step_interval_mean_ms"]["median"] == pytest.approx(2000.0)
    assert metrics["contact_time_asymmetry_pct"]["valid_observation_count"] == 28
    assert metrics["heel_to_ball_mean_ms"]["change_pct"] == pytest.approx(62.5)
    assert metrics["activity_time_sec"]["median"] == pytest.approx(7200.0)
    assert len(latest["activity_by_hour_baseline"]) == 24
    hour8 = latest["activity_by_hour_baseline"][8]
    assert hour8["median"] == 600.0 and hour8["latest"] == 100.0
    stability = demo["stability"]
    assert stability["threshold_basis"] == "demo_thresholds_unvalidated"
    assert stability["metrics"]["step_interval_variability"]["status"] == "change_watch_demo"
    assert stability["metrics"]["heel_to_ball_transfer_time"]["status"] == "change_watch_demo"
    assert stability["metrics"]["contact_time_asymmetry"]["status"] == "change_watch_demo"

    real = baseline.evaluate_personal_baseline(records, source_kind="arduino_realtime")
    assert real["stability"]["threshold_basis"] == "real_thresholds_unconfirmed"
    assert real["stability"]["thresholds_applied"] is None
    assert real["stability"]["metrics"]["step_interval_variability"]["status"] == "value_only_threshold_unconfirmed"
    assert real["stability"]["metrics"]["step_interval_variability"]["change_pct"] == pytest.approx(150.0)


def test_sensor_daily_aggregation_kst_midnight_multiple_sessions_restart_and_zero(tmp_path):
    db_path = tmp_path / "daily.db"
    service = WalkCareService(db_path, device_token=TOKEN)
    assert service.initialize() is True
    try:
        sw = service.authenticate(service.login("sw_kim")["token"])
        # 실측(아두이노) 일별 유효 기준은 기본 미설정 -> valid로 올리지 않는다.
        assert service.daily_validity_config["min_valid_seconds"] is None
        register_live(service, "day-a", "ARD-DAY-PAIR")
        register_live(service, "day-b", "ARD-DAY-PAIR")
        noon_ms = kst_ms(datetime(2023, 11, 15, 12, 0, 0, tzinfo=KST))
        send_seconds(service, "day-a", "ARD-DAY-PAIR", noon_ms, 2, scenario="normal")
        send_seconds(service, "day-b", "ARD-DAY-PAIR", noon_ms + 60_000, 2, scenario="still")
        day = "2023-11-15"
        unset = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id="ARD-DAY-PAIR", start_date=day, through_date=day)
        d0 = unset["days"][0]
        assert d0["observation_quality"] == "관측 불충분"
        assert d0["steps"] is None
        assert d0["daily_quality_reason_code"] == "daily_validity_threshold_unconfigured"
        assert d0["metrics"]["steps"] is None

        # 테스트용 합성 기준을 명시적으로 설정한 경우에만 일별 유효 집계
        service.daily_validity_config.update({"min_valid_seconds": 4})
        day_resp = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id="ARD-DAY-PAIR", start_date=day, through_date=day)
        d = day_resp["days"][0]
        assert d["observation_quality"] == "유효"
        assert d["steps"] == 4
        assert d["metrics"]["activity_time_sec"] == 4
        assert d["metrics"]["stationary_time_sec"] == 2
        assert d["sessions"] == ["day-a", "day-b"]
        assert d["gait_features"]["alternating_step_interval_ms"]["mean_ms"] is not None
        assert d["metrics"]["same_foot_step_interval_mean_ms"] is not None

        # 중복 패킷은 일별 집계를 두 번 더하지 않는다.
        dup_packet = build_packet(session_id="day-a", participant_id="B", device_pair_id="ARD-DAY-PAIR", side="left", seq=0, t0_ms=noon_ms, scenario="normal")
        dup = service.ingest_sensor_packet(dup_packet)
        assert dup["duplicate"] is True
        day_after_dup = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id="ARD-DAY-PAIR", start_date=day, through_date=day)["days"][0]
        assert day_after_dup["steps"] == 4

        # KST 자정 경계: 23:59:58~00:00:01 패킷을 두 날짜로 나눈다.
        register_live(service, "midnight", "ARD-MID-PAIR")
        midnight_base = kst_ms(datetime(2023, 11, 15, 23, 59, 58, tzinfo=KST))
        send_seconds(service, "midnight", "ARD-MID-PAIR", midnight_base, 4, scenario="normal")
        service.daily_validity_config.update({"min_valid_seconds": 2})
        first = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id="ARD-MID-PAIR", start_date="2023-11-15", end_date="2023-11-16", through_date="2023-11-16")
        by_date = {x["date"]: x for x in first["days"]}
        assert by_date["2023-11-15"]["steps"] == 4
        assert by_date["2023-11-16"]["steps"] == 4
        assert by_date["2023-11-15"]["metrics"]["activity_time_sec"] == 2
        assert by_date["2023-11-16"]["metrics"]["activity_time_sec"] == 2

        # 서버 재시작 후에도 저장된 일별 집계가 유지되고 새 세션이 누적된다.
        service.close()
        service = WalkCareService(db_path, device_token=TOKEN)
        assert service.initialize() is False
        service.daily_validity_config.update({"min_valid_seconds": 4})
        sw = service.authenticate(service.login("sw_kim")["token"])
        persisted = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id="ARD-DAY-PAIR", start_date=day, through_date=day)["days"][0]
        assert persisted["steps"] == 4
        register_live(service, "day-c", "ARD-DAY-PAIR")
        send_seconds(service, "day-c", "ARD-DAY-PAIR", noon_ms + 120_000, 2, scenario="still")
        merged = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id="ARD-DAY-PAIR", start_date=day, through_date=day)["days"][0]
        assert merged["steps"] == 4
        assert merged["metrics"]["activity_time_sec"] == 6
        assert merged["sessions"] == ["day-a", "day-b", "day-c"]
    finally:
        service.close()


def test_source_separation_public_replay_and_multiple_pairs(tmp_path):
    service = WalkCareService(tmp_path / "sep.db", device_token=TOKEN)
    assert service.initialize() is True
    try:
        sw = service.authenticate(service.login("sw_kim")["token"])
        service.daily_validity_config.update({"min_valid_seconds": 1})
        register_live(service, "sim-sess", "SIM-PAIR-1", source="sensor_simulator")
        send_seconds(service, "sim-sess", "SIM-PAIR-1", BASE_MS, 2, scenario="normal")
        # 공개 재생 세션(센서 시뮬레이터 transport + replay_source)
        service.register_sensor_session(
            {
                "session_id": "replay-sess",
                "participant_id": "B",
                "device_pair_id": "REPLAY-PAIR-1",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
                "replay_source": "simul_public_imu",
                "replay_file": "x.csv",
                "replay_participant_id": "7",
            }
        )
        for sec in range(2):
            for side in ("left", "right"):
                packet = build_packet(session_id="replay-sess", participant_id="B", device_pair_id="REPLAY-PAIR-1", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal")
                for row in packet["rows"]:
                    row[1] = 0.0
                    row[2] = 0.0
                service.ingest_sensor_packet(packet)
        replay_date = datetime.fromtimestamp(BASE_MS / 1000, tz=KST).date().isoformat()
        replay_daily = service.get_participant_daily(sw, "B", source="simul_public_replay", device_pair_id="REPLAY-PAIR-1", start_date=replay_date, through_date=replay_date)["days"][0]
        assert replay_daily["daily_quality"] == "insufficient"
        assert replay_daily["steps"] is None
        assert replay_daily["gait_features"]["pressure_available"] is False
        # 시뮬레이터 소스에는 재생 데이터가 섞이지 않는다.
        with service._read() as conn:
            sim_pairs = [r["device_pair_id"] for r in conn.execute("SELECT DISTINCT device_pair_id FROM sensor_session_daily WHERE participant_id='B' AND source='sensor_simulator'").fetchall()]
        assert sim_pairs == ["SIM-PAIR-1"]

        # 같은 참여자·출처에 기기 쌍이 2개면 임의 선택하지 않고 device_pair_id를 요구한다.
        register_live(service, "sim-sess-2", "SIM-PAIR-2", source="sensor_simulator")
        send_seconds(service, "sim-sess-2", "SIM-PAIR-2", BASE_MS, 2, scenario="normal")
        with pytest.raises(Exception) as exc:
            service.get_participant_baseline(sw, "B", source="sensor_simulator")
        assert getattr(exc.value, "code", None) == "device_pair_required"
        # 가상 A/B/C 데이터는 그대로 유지되고 섞이지 않는다.
        virtual = service.get_participant_baseline(sw, "B")
        assert virtual["series"]["source"] == "virtual_demo_30d"
        assert virtual["latest"]["steps"] == 1550
    finally:
        service.close()


class ServerThread:
    def __init__(self, db_path):
        self.httpd = create_server("127.0.0.1", 0, db_path, device_token=TOKEN)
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


def _login(base, account):
    session = requests.Session()
    resp = session.post(base + "/api/login", json={"account_id": account})
    assert resp.status_code == 200, resp.text
    return session


def test_stage3_http_endpoints_and_role_permissions(tmp_path):
    with run_server(tmp_path / "api3.db") as srv:
        base = srv.base
        sw = _login(base, "sw_kim")
        elder = _login(base, "elder_b")
        guardian = _login(base, "guardian_b")
        other = _login(base, "sw_other")
        for endpoint in ("baseline", "daily", "trends", "gait-stability", "anomalies", "observation-status"):
            resp = sw.get(f"{base}/api/participants/B/{endpoint}")
            assert resp.status_code == 200, (endpoint, resp.text)
            payload = resp.json()
            assert payload["participant_id"] == "B"
            assert payload["series"]["source"] == "virtual_demo_30d"
        b = sw.get(f"{base}/api/participants/B/baseline").json()
        assert b["latest"]["steps"] == 1550
        assert b["latest"]["result_status"] == "안부 확인 필요"
        assert b["trends"]["7d"]["valid_days"] >= 1 and b["trends"]["28d"]["valid_days"] == 28
        an = sw.get(f"{base}/api/participants/B/anomalies").json()
        assert an["latest"]["result_status"] == "안부 확인 필요"
        assert an["latest"]["activity_signal"] is True
        assert an["activity_signals"] == [DEMO_DEADLINE_DATE]
        # 어르신 본인/보호자 공유 대상만 허용, 타인·미배정·다른 참여자는 거부
        assert elder.get(f"{base}/api/participants/B/baseline").status_code == 200
        assert elder.get(f"{base}/api/participants/A/baseline").status_code == 403
        assert guardian.get(f"{base}/api/participants/B/gait-stability").status_code == 200
        assert guardian.get(f"{base}/api/participants/A/baseline").status_code == 403
        assert other.get(f"{base}/api/participants/B/baseline").status_code == 403
        bad = sw.get(f"{base}/api/participants/B/baseline?source=unknown")
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_source"

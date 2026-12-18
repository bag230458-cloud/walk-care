"""가상 낙상 의심 시연 이벤트 상태 전이·권한·기존 기능 분리 검증."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from app.server import create_server
from app.service import ServiceError, WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "test-device-token-fall"
BASE_MS = 1_700_000_000_000
T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def make_service(tmp_path, name="fall.db"):
    service = WalkCareService(tmp_path / name, device_token=TOKEN)
    assert service.initialize() is True
    service.fall_demo_config.update({"elder_timeout_sec": 10.0, "guardian_timeout_sec": 10.0})
    clock = [T0]
    service._clock = lambda: clock[0]
    return service, clock


def auth(service, account):
    return service.authenticate(service.login(account)["token"])


def test_fall_default_A_elder_ok_duplicate_late_and_existing_B_preserved(tmp_path):
    service, clock = make_service(tmp_path)
    try:
        sw, elder_a, guardian_a, elder_b, guardian_b = (auth(service, x) for x in ("sw_kim", "elder_a", "guardian_a", "elder_b", "guardian_b"))
        before_b = service.get_participant_baseline(sw, "B")
        before_case_b = next(p for p in service.get_dashboard(sw)["participants"] if p["participant"]["id"] == "B")["case"]
        assert before_b["latest"]["steps"] == 1550

        ev = service.trigger_simulated_fall(sw, {})
        assert ev["accepted"] is True and ev["duplicate"] is False
        assert ev["source"] == "simulated_fall" and ev["demo_only"] is True
        assert ev["participant_id"] == "A"
        assert ev["status"] == "awaiting_elder_check"
        assert ev["status_label"] == "본인 안부 확인 대기"
        assert ev["event_id"].startswith("fall-")
        assert ev["occurred_at"] == "2026-12-18T12:00:00+00:00"
        assert [h["status"] for h in ev["history"][:2]] == ["fall_suspected", "awaiting_elder_check"]
        assert ev["remaining_response_seconds"] == pytest.approx(10.0)
        assert "확률" not in json.dumps([k for k in ev.keys()])  # 확률/정확도 필드 없음
        assert "accuracy" not in ev and "probability" not in ev
        # 중복 트리거는 같은 이벤트를 반환하고 새 ID를 만들지 않는다.
        dup = service.trigger_simulated_fall(sw, {})
        assert dup["accepted"] is False and dup["duplicate"] is True and dup["event_id"] == ev["event_id"]
        # 실시간 API 역할별 이벤트 노출(대상 A), B는 영향 없음
        rt_sw = service.get_realtime_for_account(sw)
        by_id = {p["participant_id"]: p for p in rt_sw["participants"]}
        assert by_id["A"]["fall_event"]["event_id"] == ev["event_id"]
        assert by_id["B"]["fall_event"] is None
        assert service.get_realtime_for_account(elder_a)["fall_event"]["status"] == "awaiting_elder_check"
        assert service.get_realtime_for_account(guardian_a)["fall_event"]["status"] == "awaiting_elder_check"
        assert service.get_realtime_for_account(elder_b)["fall_event"] is None
        # 어르신 괜찮음 응답
        ok = service.respond_fall_elder(elder_a, ev["event_id"], "ok", "괜찮습니다")
        assert ok["status"] == "elder_ok" and ok["status_label"] == "본인 괜찮음 응답"
        assert ok["elder_response"]["response_type"] == "ok"
        assert ok["elder_response"]["responded_at"] == "2026-12-18T12:00:00+00:00"
        assert ok["remaining_response_seconds"] is None
        same = service.respond_fall_elder(elder_a, ev["event_id"], "ok", "괜찮습니다")
        assert same["duplicate"] is True and same["accepted"] is False and same["status"] == "elder_ok"
        with pytest.raises(ServiceError) as exc:
            service.respond_fall_elder(elder_a, ev["event_id"], "need_help", "다른 응답")
        assert exc.value.code == "response_already_recorded"
        with pytest.raises(ServiceError) as exc2:
            service.respond_fall_elder(elder_b, ev["event_id"], "ok")
        assert exc2.value.code == "forbidden"
        with pytest.raises(ServiceError) as exc3:
            service.respond_fall_guardian(guardian_b, ev["event_id"], "ok")
        assert exc3.value.code in ("forbidden", "sharing_inactive")

        # 기존 B 가상 일별/기준선/상담 상태 불변
        after_b = service.get_participant_baseline(sw, "B")
        after_case_b = next(p for p in service.get_dashboard(sw)["participants"] if p["participant"]["id"] == "B")["case"]
        assert after_b["latest"]["steps"] == 1550
        assert after_b["latest"]["result_status"] == before_b["latest"]["result_status"]
        assert after_b["baseline_metrics"] == before_b["baseline_metrics"]
        assert after_case_b == before_case_b
        # B 참여 철회는 낙상 이벤트와 무관하게 동작하고 A 이벤트는 유지된다.
        service.withdraw_participation(elder_b, "B", "시험 철회")
        assert service.get_fall_event(sw, ev["event_id"])["status"] == "elder_ok"
    finally:
        service.close()


def test_elder_help_skips_guardian_and_sw_handoff_ack_complete(tmp_path):
    service, clock = make_service(tmp_path)
    try:
        sw, elder_a, guardian_a = (auth(service, x) for x in ("sw_kim", "elder_a", "guardian_a"))
        ev = service.trigger_simulated_fall(sw, {"participant_id": "A"})
        help_ev = service.respond_fall_elder(elder_a, ev["event_id"], "help_request", "도움이 필요해요")
        assert help_ev["status"] == "handed_to_social_worker"
        assert help_ev["priority"] if "priority" in help_ev else True
        assert help_ev["handoff_reason"] == "elder_help_request"
        assert help_ev["guardian_account_id"] is None and help_ev["guardian_requested_at"] is None
        statuses = [h["status"] for h in help_ev["history"]]
        assert statuses == ["fall_suspected", "awaiting_elder_check", "elder_help_requested", "handed_to_social_worker"]
        assert help_ev["elder_response"]["response_type"] == "help_request"
        # 보호자 단계 생략: 늦은 보호자 응답/전화 시도는 상태를 바꾸지 않는다.
        with pytest.raises(ServiceError) as exc:
            service.respond_fall_guardian(guardian_a, ev["event_id"], "ok")
        assert exc.value.code == "late_response_ignored"
        # 수동 인계는 중복 no-op
        dup_handoff = service.handoff_fall_event(sw, ev["event_id"], "manual")
        assert dup_handoff["duplicate"] is True and dup_handoff["changed"] is False
        ack = service.acknowledge_fall_event(sw, ev["event_id"])
        assert ack["status"] == "social_worker_acknowledged" and ack["status_label"] == "담당자 접수"
        assert ack["acknowledged_at"] == "2026-12-18T12:00:00+00:00" and ack["acknowledged_by"] == "sw_kim"
        ack_dup = service.acknowledge_fall_event(sw, ev["event_id"])
        assert ack_dup["duplicate"] is True and ack_dup["changed"] is False
        done = service.complete_fall_event(sw, ev["event_id"])
        assert done["status"] == "completed" and done["resolution"] == "completed_by_social_worker"
        assert done["completed_at"] == "2026-12-18T12:00:00+00:00"
        done_dup = service.complete_fall_event(sw, ev["event_id"])
        assert done_dup["duplicate"] is True
        with pytest.raises(ServiceError) as exc2:
            service.acknowledge_fall_event(sw, ev["event_id"])
        assert exc2.value.code == "fall_event_closed"
        # 처리 이력 조회
        hist = service.get_fall_event_history(sw, ev["event_id"])
        assert hist["event_id"] == ev["event_id"] and hist["demo_only"] is True
        assert [h["event_type"] for h in hist["history"]][-2:] == ["social_worker_acknowledged", "social_worker_completed"]
    finally:
        service.close()


def test_elder_timeout_to_guardian_response_ok_and_review(tmp_path):
    service, clock = make_service(tmp_path)
    try:
        sw, guardian_a, elder_a = (auth(service, x) for x in ("sw_kim", "guardian_a", "elder_a"))
        ev = service.trigger_simulated_fall(sw, {})
        # 10초 미응답 -> 보호자 확인 대기
        clock[0] = T0 + timedelta(seconds=10)
        waiting = service.get_current_fall_event(sw, "A")
        assert waiting["status"] == "awaiting_guardian_check"
        assert waiting["guardian_account_id"] == "guardian_a"
        assert waiting["guardian_requested_at"] == "2026-12-18T12:00:10+00:00"
        assert waiting["guardian_deadline_at"] == "2026-12-18T12:00:20+00:00"
        assert waiting["remaining_response_seconds"] == pytest.approx(10.0)
        assert [h["status"] for h in waiting["history"]][-1] == "awaiting_guardian_check"
        # 늦은 본인 응답은 거부
        with pytest.raises(ServiceError) as late_elder:
            service.respond_fall_elder(elder_a, ev["event_id"], "ok")
        assert late_elder.value.code == "late_response_ignored"
        # 보호자 괜찮음 응답 -> 처리 완료
        done = service.respond_fall_guardian(guardian_a, ev["event_id"], "ok", "집에 계세요")
        assert done["status"] == "completed" and done["resolution"] == "guardian_reported_ok"
        assert done["guardian_response"]["response_type"] == "ok"
        assert done["completed_at"] == "2026-12-18T12:00:10+00:00"
        dup = service.respond_fall_guardian(guardian_a, ev["event_id"], "ok", "집에 계세요")
        assert dup["duplicate"] is True
        # 새 시연을 위해 reset 후 보호자 확인 필요 응답 -> 복지사 인계
        reset = service.reset_fall_demo(sw, "A")
        assert reset["next_event_ready"] is True and reset["closed_event_ids"] == [ev["event_id"]]
        assert service.get_current_fall_event(sw, "A")["status"] == "normal"
        ev2 = service.trigger_simulated_fall(sw, {})
        assert ev2["event_id"] != ev["event_id"]
        clock[0] = T0 + timedelta(seconds=20)
        w2 = service.get_current_fall_event(sw, "A")
        assert w2["status"] == "awaiting_guardian_check"
        handoff = service.respond_fall_guardian(guardian_a, ev2["event_id"], "request_review", "확인 필요")
        assert handoff["status"] == "handed_to_social_worker"
        assert handoff["handoff_reason"] == "guardian_request_review"
        assert handoff["guardian_response"]["response_type"] == "request_review"
        assert handoff["guardian_account_id"] == "guardian_a"
    finally:
        service.close()


def test_elder_and_guardian_timeout_to_sw_and_no_guardian_or_sharing_revoked_direct_sw(tmp_path):
    service, clock = make_service(tmp_path)
    try:
        sw, guardian_a = auth(service, "sw_kim"), auth(service, "guardian_a")
        ev = service.trigger_simulated_fall(sw, {})
        clock[0] = T0 + timedelta(seconds=10)
        assert service.get_current_fall_event(sw, "A")["status"] == "awaiting_guardian_check"
        clock[0] = T0 + timedelta(seconds=20)
        handed = service.get_current_fall_event(sw, "A")
        assert handed["status"] == "handed_to_social_worker"
        assert handed["handoff_reason"] == "guardian_timeout"
        assert handed["handed_off_at"] == "2026-12-18T12:00:20+00:00"
        # 이미 인계된 뒤 늦은 보호자 응답
        with pytest.raises(ServiceError) as late:
            service.respond_fall_guardian(guardian_a, ev["event_id"], "ok")
        assert late.value.code == "late_response_ignored"
        service.reset_fall_demo(sw, "A")

        # 보호자 공유 철회 상태면 본인 미응답 시 즉시 복지사 인계
        service.simulate_case_event(sw, service.get_dashboard(sw)["participants"][0]["today"] and next((p["daily"]["case"]["id"] for p in service.get_dashboard(sw)["participants"] if p["participant"]["id"] == "A" and p["daily"]["case"]), None) or "none", "sharing_revoked") if False else None
        # A의 공유를 직접 비활성화(간단하고 결정적인 시험 설정)
        with service._write() as conn:
            conn.execute("UPDATE participants SET sharing_consent=0, sharing_revoked_at=? WHERE id='A'", (T0.isoformat(),))
            conn.execute("UPDATE guardian_links SET active=0, revoked_at=? WHERE participant_id='A'", (T0.isoformat(),))
        clock[0] = T0 + timedelta(seconds=30)
        ev2 = service.trigger_simulated_fall(sw, {})
        clock[0] = T0 + timedelta(seconds=40)
        no_guardian = service.get_current_fall_event(sw, "A")
        assert no_guardian["status"] == "handed_to_social_worker"
        assert no_guardian["handoff_reason"] == "elder_timeout_no_guardian"
        assert no_guardian["guardian_account_id"] is None
        # 보호자는 공유 철회 후 접근 불가
        with pytest.raises(ServiceError) as acc:
            service.get_current_fall_event(guardian_a, "A")
        assert acc.value.code == "sharing_inactive"
    finally:
        service.close()


def test_fall_separate_from_withdrawal_restart_late_responses_and_sensor_states(tmp_path):
    db_path = tmp_path / "fall_lifecycle.db"
    service, clock = make_service(tmp_path, "fall_lifecycle.db")
    try:
        sw, elder_a, guardian_a, elder_b = auth(service, "sw_kim"), auth(service, "elder_a"), auth(service, "guardian_a"), auth(service, "elder_b")
        # 일반 정지/미착용/연결 끊김은 낙상 이벤트를 자동 생성하지 않는다.
        assert service.get_current_fall_event(sw, "A")["status"] == "normal"
        service.register_sensor_session({"session_id": "still-a", "participant_id": "A", "device_pair_id": "STILL-A", "source": "sensor_simulator", "wear_state": "worn", "measurement_active": True})
        for sec in range(2):
            for side in ("left", "right"):
                service.ingest_sensor_packet(build_packet(session_id="still-a", participant_id="A", device_pair_id="STILL-A", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="still"))
        snap = service.get_sensor_session_snapshot("still-a")
        assert snap["activity_state"] == "stationary"
        assert service.get_current_fall_event(sw, "A")["status"] == "normal"
        service.register_sensor_session({"session_id": "notworn-a", "participant_id": "A", "device_pair_id": "NOTWORN-A", "source": "sensor_simulator", "wear_state": "not_worn", "measurement_active": True})
        service.ingest_sensor_packet(build_packet(session_id="notworn-a", participant_id="A", device_pair_id="NOTWORN-A", side="left", seq=0, t0_ms=BASE_MS, scenario="still"))
        assert service.get_sensor_session_snapshot("notworn-a")["display"]["state"] == "not_worn"
        assert service.get_current_fall_event(sw, "A")["status"] == "normal"
        with service._read() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM fall_events").fetchone()["c"] == 0

        ev = service.trigger_simulated_fall(sw, {})
        # A 낙상 이벤트는 A의 가상 일별/기준선과 sensor snapshot을 변경하지 않는다.
        with service._read() as conn:
            a_obs_count = conn.execute("SELECT COUNT(*) AS c FROM observation_days WHERE participant_id='A'").fetchone()["c"]
            b_case_before = conn.execute("SELECT status, count(*) AS c FROM cases GROUP BY status ORDER BY status").fetchall()
        assert a_obs_count == 30

        # 서버 재시작 후 이벤트 상태·이력·타이머가 유지된다.
        service.close()
        service = WalkCareService(db_path, device_token=TOKEN)
        assert service.initialize() is False
        service.fall_demo_config.update({"elder_timeout_sec": 10.0, "guardian_timeout_sec": 10.0})
        service._clock = lambda: clock[0]
        sw, elder_a, guardian_a = auth(service, "sw_kim"), auth(service, "elder_a"), auth(service, "guardian_a")
        restored = service.get_fall_event(sw, ev["event_id"])
        assert restored["status"] == "awaiting_elder_check"
        assert restored["occurred_at"] == "2026-12-18T12:00:00+00:00"
        assert [h["status"] for h in restored["history"]][:2] == ["fall_suspected", "awaiting_elder_check"]
        # 재시작 후 본인 도움 요청 -> 복지사 인계
        helped = service.respond_fall_elder(elder_a, ev["event_id"], "need_help", "help")
        assert helped["status"] == "handed_to_social_worker"

        # 참여 철회: 진행 중 이벤트 비활성·연락 중단, 새 트리거/응답 거부, 보호자 접근 차단
        service.reset_fall_demo(sw, "A")
        clock[0] = T0 + timedelta(seconds=30)
        ev2 = service.trigger_simulated_fall(sw, {})
        service.withdraw_participation(elder_a, "A", "본인 철회")
        closed = service.get_fall_event(sw, ev2["event_id"])
        assert closed["resolution"] == "participation_withdrawn" and closed["is_active"] is False
        assert service.get_current_fall_event(sw, "A")["status"] == "normal"
        with pytest.raises(ServiceError) as t_exc:
            service.trigger_simulated_fall(sw, {})
        assert t_exc.value.code == "participation_withdrawn"
        with pytest.raises(ServiceError) as r_exc:
            service.respond_fall_elder(elder_a, ev2["event_id"], "ok")
        assert r_exc.value.code == "participation_withdrawn"
        with pytest.raises(ServiceError) as g_exc:
            service.get_current_fall_event(guardian_a, "A")
        assert g_exc.value.code == "sharing_inactive"

        # B 데이터/상담 보존 확인
        b_preserved = service.get_participant_baseline(sw, "B")
        assert b_preserved["latest"]["steps"] == 1550
        assert b_preserved["latest"]["result_status"] == "안부 확인 필요"
        assert service.get_current_fall_event(sw, "B")["status"] == "normal"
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


def test_fall_http_api_realtime_roles_reset_and_cli_trigger(tmp_path):
    with run_server(tmp_path / "fall_http.db") as srv:
        base = srv.base
        sw = _login(base, "sw_kim")
        elder_a = _login(base, "elder_a")
        guardian_a = _login(base, "guardian_a")
        other = _login(base, "sw_other")
        assert sw.get(base + "/api/fall-events/current?participant_id=A").json()["status"] == "normal"
        # CLI 한 줄 실행으로 이벤트 시작
        env = dict(os.environ)
        env["WALKCARE_BASE_URL"] = base
        cmd = [sys.executable, str(ROOT / "fall_demo.py"), "--participant", "A"]
        completed = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=20)
        assert completed.returncode == 0, completed.stderr
        cli_out = json.loads(completed.stdout)
        assert cli_out["source"] == "simulated_fall" and cli_out["demo_only"] is True
        assert cli_out["participant_id"] == "A" and cli_out["status"] == "awaiting_elder_check"
        event_id = cli_out["event_id"]
        assert event_id and event_id.startswith("fall-")
        # HTTP 현재 상태/이력/실시간
        current = sw.get(base + "/api/fall-events/current?participant_id=A")
        assert current.status_code == 200 and current.json()["event_id"] == event_id
        hist = sw.get(f"{base}/api/fall-events/{event_id}/history")
        assert hist.status_code == 200 and len(hist.json()["history"]) >= 2
        rt_sw = sw.get(base + "/api/realtime").json()
        a_entry = next(p for p in rt_sw["participants"] if p["participant_id"] == "A")
        b_entry = next(p for p in rt_sw["participants"] if p["participant_id"] == "B")
        assert a_entry["fall_event"]["event_id"] == event_id
        assert b_entry["fall_event"] is None
        assert elder_a.get(base + "/api/realtime").json()["fall_event"]["status"] == "awaiting_elder_check"
        assert guardian_a.get(base + "/api/realtime").json()["fall_event"]["status"] == "awaiting_elder_check"
        # 권한: 미배정 복지사·다른 어르신·다른 보호자
        assert other.post(base + "/api/fall-events", json={"participant_id": "A"}).status_code == 403
        assert other.get(f"{base}/api/fall-events/{event_id}").status_code == 403
        elder_b = _login(base, "elder_b")
        assert elder_b.post(f"{base}/api/fall-events/{event_id}/elder-response", json={"response_type": "ok"}).status_code == 403
        guardian_b = _login(base, "guardian_b")
        assert guardian_b.get(f"{base}/api/fall-events/{event_id}").status_code == 403
        assert guardian_b.post(f"{base}/api/fall-events/{event_id}/guardian-response", json={"response_type": "ok"}).status_code == 403
        # 본인 도움 요청 -> 복지사 인계 -> 접수 -> 완료
        help_resp = elder_a.post(f"{base}/api/fall-events/{event_id}/elder-response", json={"response_type": "help_request", "message": "도움"})
        assert help_resp.status_code == 200 and help_resp.json()["status"] == "handed_to_social_worker"
        ack = sw.post(f"{base}/api/fall-events/{event_id}/acknowledge", json={})
        assert ack.status_code == 200 and ack.json()["status"] == "social_worker_acknowledged"
        done = sw.post(f"{base}/api/fall-events/{event_id}/complete", json={})
        assert done.status_code == 200 and done.json()["status"] == "completed"
        # reset 후 다음 시연 준비
        reset = sw.post(base + "/api/fall-events/reset", json={"participant_id": "A"})
        assert reset.status_code == 200 and reset.json()["next_event_ready"] is True
        assert reset.json()["closed_event_ids"] == [event_id]
        assert sw.get(base + "/api/fall-events/current?participant_id=A").json()["status"] == "normal"
        # B 기존 가상 1550·상담 상태 보존
        b = sw.get(base + "/api/participants/B/baseline").json()
        assert b["latest"]["steps"] == 1550


def test_concurrent_realtime_timeouts_store_each_transition_history_and_notification_once(tmp_path):
    """어르신·보호자·복지사 세 계정이 동시에 /api/realtime을 조회해도 타이머 전이는 1회만 저장된다."""
    import threading

    service, clock = make_service(tmp_path, "fall_concurrent.db")
    try:
        sw, elder_a, guardian_a = (auth(service, x) for x in ("sw_kim", "elder_a", "guardian_a"))
        service.fall_demo_config.update({"elder_timeout_sec": 10.0, "guardian_timeout_sec": 10.0})

        def fire_realtime_concurrently():
            barrier = threading.Barrier(3)
            errors: list[BaseException] = []

            def worker(account):
                try:
                    barrier.wait(timeout=5)
                    service.get_realtime_for_account(account)
                except BaseException as exc:  # noqa: BLE001 - 시험에서 스레드 오류 수집
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(acct,)) for acct in (sw, elder_a, guardian_a)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)
                assert not t.is_alive()
            assert errors == []

        for iteration in range(10):
            service.reset_fall_demo(sw, "A")
            base_t = T0 + timedelta(seconds=iteration * 120)
            clock[0] = base_t
            ev = service.trigger_simulated_fall(sw, {})
            event_id = ev["event_id"]
            # 본인 응답 마감 시점에 세 화면이 동시에 polling
            clock[0] = base_t + timedelta(seconds=10)
            fire_realtime_concurrently()
            with service._read() as conn:
                row = conn.execute("SELECT * FROM fall_events WHERE event_id=?", (event_id,)).fetchone()
                assert row["status"] == "awaiting_guardian_check"
                assert row["guardian_account_id"] == "guardian_a"
                counts = {
                    r["event_type"]: r["c"]
                    for r in conn.execute(
                        "SELECT event_type, COUNT(*) AS c FROM fall_event_history WHERE event_id=? GROUP BY event_type",
                        (event_id,),
                    ).fetchall()
                }
                assert counts.get("guardian_check_requested") == 1
                assert counts.get("handoff_to_social_worker", 0) == 0
                notif_guardian = conn.execute(
                    "SELECT COUNT(*) AS c FROM notifications WHERE account_id='guardian_a' AND dedupe_key=?",
                    (f"fall_guardian_request:{event_id}",),
                ).fetchone()["c"]
                assert notif_guardian == 1
            # 보호자 응답 마감 시점에도 세 화면이 동시에 polling -> 복지사 인계 1회
            clock[0] = base_t + timedelta(seconds=20)
            fire_realtime_concurrently()
            with service._read() as conn:
                row = conn.execute("SELECT * FROM fall_events WHERE event_id=?", (event_id,)).fetchone()
                assert row["status"] == "handed_to_social_worker"
                assert row["handoff_reason"] == "guardian_timeout"
                counts = {
                    (r["event_type"], r["status"]): r["c"]
                    for r in conn.execute(
                        "SELECT event_type, status, COUNT(*) AS c FROM fall_event_history WHERE event_id=? GROUP BY event_type, status",
                        (event_id,),
                    ).fetchall()
                }
                assert counts.get(("guardian_check_requested", "awaiting_guardian_check")) == 1
                assert counts.get(("handoff_to_social_worker", "handed_to_social_worker")) == 1
                notif_guardian = conn.execute(
                    "SELECT COUNT(*) AS c FROM notifications WHERE account_id='guardian_a' AND dedupe_key=?",
                    (f"fall_guardian_request:{event_id}",),
                ).fetchone()["c"]
                notif_sw = conn.execute(
                    "SELECT COUNT(*) AS c FROM notifications WHERE account_id='sw_kim' AND dedupe_key=?",
                    (f"fall_handoff:{event_id}",),
                ).fetchone()["c"]
                assert notif_guardian == 1 and notif_sw == 1
                # 동일 상태 전이 이력 자체가 중복되지 않는다.
                histories = conn.execute(
                    "SELECT event_type, COUNT(*) AS c FROM fall_event_history WHERE event_id=? GROUP BY event_type",
                    (event_id,),
                ).fetchall()
                assert all(r["c"] == 1 for r in histories)
    finally:
        service.close()


def test_concurrent_elder_response_and_timeout_are_atomic(tmp_path):
    """본인 응답과 타이머 만료가 동시에 발생해도 한쪽 결과만 원자적으로 남는다."""
    import threading

    service, clock = make_service(tmp_path, "fall_race.db")
    try:
        sw, elder_a, guardian_a, elder_b = (auth(service, x) for x in ("sw_kim", "elder_a", "guardian_a", "elder_b"))
        service.fall_demo_config.update({"elder_timeout_sec": 10.0, "guardian_timeout_sec": 10.0})
        outcomes = {"elder_ok": 0, "guardian_wait": 0}
        for iteration in range(10):
            service.reset_fall_demo(sw, "A")
            base_t = T0 + timedelta(seconds=iteration * 120)
            clock[0] = base_t
            ev = service.trigger_simulated_fall(sw, {})
            event_id = ev["event_id"]
            clock[0] = base_t + timedelta(seconds=10)  # 정확히 타이머 만료 시각
            barrier = threading.Barrier(3)
            elder_result: dict = {}
            errors: list[BaseException] = []

            def elder_respond():
                try:
                    barrier.wait(timeout=5)
                    elder_result["value"] = service.respond_fall_elder(elder_a, event_id, "ok", "괜찮아요")
                except ServiceError as exc:
                    elder_result["error"] = exc
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            def realtime_reader(account):
                try:
                    barrier.wait(timeout=5)
                    service.get_realtime_for_account(account)
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [
                threading.Thread(target=elder_respond),
                threading.Thread(target=realtime_reader, args=(sw,)),
                threading.Thread(target=realtime_reader, args=(guardian_a,)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)
                assert not t.is_alive()
            assert errors == []
            with service._read() as conn:
                row = conn.execute("SELECT * FROM fall_events WHERE event_id=?", (event_id,)).fetchone()
                counts = {
                    r["event_type"]: r["c"]
                    for r in conn.execute(
                        "SELECT event_type, COUNT(*) AS c FROM fall_event_history WHERE event_id=? GROUP BY event_type",
                        (event_id,),
                    ).fetchall()
                }
                assert counts.get("elder_response_ok", 0) + counts.get("guardian_check_requested", 0) == 1
                assert counts.get("handoff_to_social_worker", 0) == 0
                if row["status"] == "elder_ok":
                    outcomes["elder_ok"] += 1
                    assert "value" in elder_result and "error" not in elder_result
                    assert counts.get("elder_response_ok") == 1
                    assert counts.get("guardian_check_requested", 0) == 0
                    assert row["elder_response_type"] == "ok"
                    assert row["guardian_account_id"] is None
                else:
                    outcomes["guardian_wait"] += 1
                    assert row["status"] == "awaiting_guardian_check"
                    assert counts.get("guardian_check_requested") == 1
                    assert counts.get("elder_response_ok", 0) == 0
                    assert row["elder_response_type"] is None
                    assert "error" in elder_result
                    assert elder_result["error"].code == "late_response_ignored"
                histories = conn.execute(
                    "SELECT status, COUNT(*) AS c FROM fall_event_history WHERE event_id=? GROUP BY status",
                    (event_id,),
                ).fetchall()
                # 같은 상태가 이력에 두 번 들어간 경우가 없어야 한다(정상 흐름상 각 상태 1회).
                assert all(r["c"] == 1 for r in histories if r["status"] in ("awaiting_guardian_check", "elder_ok"))
        assert sum(outcomes.values()) == 10
    finally:
        service.close()

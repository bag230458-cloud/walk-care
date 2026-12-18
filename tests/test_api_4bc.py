"""4A/4B/4C HTTP API 통합 시험: 실제 로컬 서버 + 쿠키 세션 + SQLite."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
import requests

from app.server import create_server
from app.service import DEMO_DEADLINE_DATE, DEMO_SOURCE, OBSERVATION_SCOPE


class RunningServer:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        self.httpd = create_server("127.0.0.1", 0, self.db_path)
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
    srv = RunningServer(db_path)
    try:
        yield srv
    finally:
        srv.stop()


def login(base, account_id):
    s = requests.Session()
    r = s.post(f"{base}/api/login", json={"account_id": account_id})
    assert r.status_code == 200, r.text
    return s


def b_case_for(base, sw_session):
    dash = sw_session.get(f"{base}/api/dashboard").json()
    return next(p for p in dash["participants"] if p["participant"]["id"] == "B")["case"]["id"]


# --------------------------------------------------------------- server/UI
def test_static_files_served_and_path_traversal_blocked(tmp_path):
    with run_server(tmp_path / "ui.db") as srv:
        home = requests.get(f"{srv.base}/")
        assert home.status_code == 200
        assert "걸음으로 잇는 돌봄" in home.text
        assert "/static/app.js" in home.text
        js = requests.get(f"{srv.base}/static/app.js")
        css = requests.get(f"{srv.base}/static/styles.css")
        assert js.status_code == 200 and "withBusy" in js.text
        assert css.status_code == 200 and "--green" in css.text
        assert "http://" not in home.text and "https://" not in home.text  # 외부 CDN 없음
        traversal = requests.get(f"{srv.base}/static/%2e%2e/app/server.py")
        assert traversal.status_code in (403, 404)
        assert srv.httpd.service is not None
        # API는 /api/ 밖에서 노출되지 않는다.
        assert requests.get(f"{srv.base}/app/server.py").status_code == 404


def test_health_and_demo_login_cookie(tmp_path):
    with run_server(tmp_path / "auth.db") as srv:
        h = requests.get(f"{srv.base}/api/health").json()
        assert h["ok"] is True and h["foreign_api_calls"] == 0 and h["app_llm_calls"] == 0
        accounts = requests.get(f"{srv.base}/api/demo/accounts").json()["accounts"]
        assert {a["id"] for a in accounts} >= {"sw_kim", "elder_b", "guardian_b", "sw_other", "elder_a", "guardian_a"}
        assert all("password" not in a and "token" not in a for a in accounts)
        r = requests.post(f"{srv.base}/api/login", json={"account_id": "sw_kim"})
        assert r.status_code == 200
        cookie = r.headers.get("Set-Cookie", "")
        assert "walkcare_session=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie
        assert "token" not in r.json()  # 세션 토큰은 HttpOnly 쿠키로만
        # 잘못된 계정
        bad = requests.post(f"{srv.base}/api/login", json={"account_id": "nobody"})
        assert bad.status_code == 401


# ----------------------------------------------------------- API permission
def test_api_permissions_unauthenticated_and_cross_role(tmp_path):
    with run_server(tmp_path / "perm.db") as srv:
        assert requests.get(f"{srv.base}/api/dashboard").status_code == 401
        assert requests.get(f"{srv.base}/api/welfare/search").status_code == 401
        sw = login(srv.base, "sw_kim")
        case_id = b_case_for(srv.base, sw)
        other_sw = login(srv.base, "sw_other")
        assert other_sw.get(f"{srv.base}/api/dashboard").json()["participants"] == []
        assert other_sw.get(f"{srv.base}/api/cases/{case_id}").status_code == 403
        elder_a = login(srv.base, "elder_a")
        elder_b = login(srv.base, "elder_b")
        guardian_a = login(srv.base, "guardian_a")
        guardian_b = login(srv.base, "guardian_b")
        assert elder_a.get(f"{srv.base}/api/cases/{case_id}").status_code == 403
        assert guardian_a.get(f"{srv.base}/api/cases/{case_id}").status_code == 403
        assert elder_a.get(f"{srv.base}/api/welfare/search").status_code == 403
        assert guardian_b.get(f"{srv.base}/api/welfare/search").status_code == 403
        assert guardian_b.get(f"{srv.base}/api/dashboard").status_code == 403
        assert elder_b.get(f"{srv.base}/api/dashboard").status_code == 403
        # 본인/연결 대상 제한 보기
        own = elder_b.get(f"{srv.base}/api/cases/{case_id}").json()
        assert own["mode"] == "elder" and "consultation" not in own and "evidence" not in own
        gsum = guardian_b.get(f"{srv.base}/api/guardian/summary").json()
        assert gsum["mode"] == "guardian" and "consultation" not in gsum and "summary" in gsum
        assert gsum["actual_push"] is False
        gview = guardian_b.get(f"{srv.base}/api/cases/{case_id}").json()
        assert gview["mode"] == "guardian" and "consultation" not in gview
        # 보호자 잘못된 공유 링크
        assert guardian_b.get(f"{srv.base}/api/guardian/summary", headers={"X-Share-Token": "old-link"}).status_code == 403
        # 복지사가 다른 어르신 화면 API 직접 호출 불가
        assert sw.get(f"{srv.base}/api/elder/overview").status_code == 403
        assert sw.post(f"{srv.base}/api/elder/respond", json={"response_type": "ok"}).status_code == 403


# ------------------------------------------------------------- 4B/4C flow
def test_B_full_demo_flow_welfare_evidence_consult_save_recontact_and_restart(tmp_path):
    db = tmp_path / "flow.db"
    with run_server(db) as srv:
        sw = login(srv.base, "sw_kim")
        guardian = login(srv.base, "guardian_b")
        elder = login(srv.base, "elder_b")
        base = srv.base
        case_id = b_case_for(base, sw)

        # 4B 복지사 대시보드: A·B·C 비교 + 점수 총점 비움
        dash = sw.get(f"{base}/api/dashboard").json()
        assert dash["demo"]["label"] == "가상 시연 · 30일차 마감"
        assert [p["participant"]["id"] for p in dash["participants"]] == ["A", "B", "C"]
        by_id = {p["participant"]["id"]: p for p in dash["participants"]}
        assert by_id["A"]["today"]["activity_status"] == "평소 범위"
        assert by_id["B"]["today"]["activity_status"] == "안부 확인"
        assert by_id["B"]["today"]["steps"] == 1550
        assert by_id["B"]["today"]["decrease_rate_pct"] == pytest.approx(61.25)
        assert by_id["B"]["baseline"]["m"] == 4000
        assert len(by_id["B"]["baseline"]["values"]) == 28
        assert len(by_id["B"]["recent_days"]) >= 2
        assert by_id["B"]["demo"]["source"] == "가상 일별 입력 (시연)"
        assert by_id["B"]["last_observation_date"] == DEMO_DEADLINE_DATE
        assert by_id["C"]["today"]["collection_state"] == "missing"
        rubric = dash["score_rubric"]
        assert rubric["weights"] == {"activity": 40, "stability": 20, "welfare_gap": 30, "environment": 10}
        assert rubric["total"] is None and "산식" in rubric["total_display"]
        assert len(rubric["missing"]) == 4
        assert all(it["status"] != "산출됨" for it in rubric["items"])
        # 상세: 28일 기준선, 최근 이틀, 출처, 마지막 관측, 보호자 응답·상담 이력
        detail = sw.get(f"{base}/api/cases/{case_id}").json()
        assert detail["mode"] == "social_worker"
        assert detail["baseline"]["m"] == 4000
        assert detail["today"]["activity_signal"] is True
        assert detail["case"]["status"] == "guardian_pending"
        assert detail["consultation"] is None
        assert detail["score_rubric"]["total"] is None
        assert detail["ai"]["calls"] == 0
        assert detail["last_observation_date"] == DEMO_DEADLINE_DATE
        assert len(detail["evidence"]) == 2
        # 어르신 화면(큰 글씨 데이터): 오늘 걸음·기기 상태·안부 질문
        eo = elder.get(f"{base}/api/elder/overview").json()
        assert eo["today"]["steps"] == 1550
        assert eo["today"]["collection_state"] == "valid"
        assert "check_in_question" in eo and eo["ai"]["calls"] == 0
        # 보호자 화면: 동의된 요약·자기 응답만
        gs = guardian.get(f"{base}/api/guardian/summary").json()
        assert gs["summary"]["today_steps"] == 1550
        assert gs["case"]["status"] == "guardian_pending"
        assert gs["my_responses"] == []
        assert gs["actual_push"] is False
        assert "consultation" not in gs and "evidence" not in gs

        # 보호자: '복지사 확인 요청' 응답
        r = guardian.post(f"{base}/api/cases/{case_id}/guardian-response", json={"response_type": "request_review", "message": "요즘 식당 가는 길이 불편해 보여요."})
        assert r.status_code == 200 and r.json()["case_status"] == "guardian_responded"
        # 응답 후 상태 반영: 보호자 새로고침, 복지사 대시보드/상세
        assert guardian.get(f"{base}/api/guardian/summary").json()["case"]["status"] == "guardian_responded"
        assert guardian.get(f"{base}/api/guardian/summary").json()["my_responses"][0]["response_type"] == "request_review"
        dash2 = sw.get(f"{base}/api/dashboard").json()
        b2 = next(p for p in dash2["participants"] if p["participant"]["id"] == "B")
        assert b2["guardian_response"]["response_type"] == "request_review"
        assert b2["case"]["status"] == "guardian_responded"
        # 늦은/중복 응답은 상태를 되돌리지 않음
        late = guardian.post(f"{base}/api/cases/{case_id}/guardian-response", json={"response_type": "ok"})
        assert late.status_code == 409
        assert sw.get(f"{base}/api/cases/{case_id}").json()["case"]["status"] == "guardian_responded"
        # 저장 전 상담 저장은 거부
        bad_save = sw.post(f"{base}/api/cases/{case_id}/consultation", json={"consultation_text": "x"})
        assert bad_save.status_code == 409

        # 4C: 서울 중구 식사 지원 3단계 정상 조회 (가상 DEMO-)
        w1 = sw.get(f"{base}/api/welfare/search", params={"region": "서울 중구", "keyword": "식사 지원", "scenario": "normal"}).json()
        assert w1["dataset"] == "virtual_demo" and w1["approved_real_data"] is False
        assert w1["cached"] is False and w1["upstream_calls"] == 3
        assert [s["status"] for s in w1["steps"]] == ["ok", "ok", "ok"]
        assert all(s["source_type"] == "virtual" and "가상" in s["source_label"] and "실시간 아님" in s["source_label"] for s in w1["steps"])
        assert [c["card_key"] for c in w1["cards"]] == ["DEMO-SVC-001", "DEMO-ORG-001"]
        svc_card, org_card = w1["cards"]
        assert svc_card["service_id"].startswith("DEMO-") and org_card["org_id"].startswith("DEMO-")
        # 없는 링크·문의처·지원 자격·배달 가능 여부를 만들지 않음
        assert svc_card["original_link"] is None and svc_card["contact"] is None and svc_card["eligibility"] is None
        assert org_card["original_link"] is None and org_card["contact"] is None and org_card["delivery_available"] is None
        assert "요일만으로" in org_card["delivery_label"]
        assert all(card["collected_at"] and card["questions"] and card["support_basis"] for card in w1["cards"])
        ai = w1["ai_summary"]
        assert ai["enabled"] is False and ai["used"] is False and ai["calls"] == 0
        assert "상담" in ai["reason"] and "0회" in ai["reason"]
        # 공개 결과 페이로드에는 상담 원문·식별자·센서 기록이 없다.
        payload = json.dumps(w1["ai_public_payload"], ensure_ascii=False)
        assert "consultation" not in payload and "case-" not in payload and "DEMO-PAIR" not in payload and "guardian" not in payload
        # 서버 캐시 재사용: 같은 조건 두 번째 호출은 데이터 소스 호출 0회
        w2 = sw.get(f"{base}/api/welfare/search", params={"region": "서울 중구", "keyword": "식사 지원", "scenario": "normal"}).json()
        assert w2["cached"] is True and w2["upstream_calls"] == 0
        assert w2["lookup_id"] == w1["lookup_id"]
        assert [c["card_key"] for c in w2["cards"]] == ["DEMO-SVC-001", "DEMO-ORG-001"]
        # 캐시 로그: 최초 1회만 데이터 소스 3회
        log = sqlite3.connect(str(db))
        log.row_factory = sqlite3.Row
        rows = log.execute("SELECT upstream_calls, cache_hit FROM welfare_lookup_log WHERE cache_key=? ORDER BY id", (w1["lookup_id"],)).fetchall()
        log.close()
        assert [r["upstream_calls"] for r in rows] == [3, 0]
        assert [r["cache_hit"] for r in rows] == [0, 1]

        # 복지사 확인 → 근거 연결 → 상담 저장(추천/LLM 미연결)
        assert sw.post(f"{base}/api/cases/{case_id}/confirm", json={"note": "확인"}).json()["case_status"] == "social_worker_confirmed"
        attach = sw.post(f"{base}/api/cases/{case_id}/welfare-evidence", json={"lookup_id": w1["lookup_id"], "card_keys": ["DEMO-SVC-001", "DEMO-ORG-001"]})
        assert attach.status_code == 200 and len(attach.json()["attached"]) == 2
        assert all(a["created"] is True for a in attach.json()["attached"])
        attach_again = sw.post(f"{base}/api/cases/{case_id}/welfare-evidence", json={"lookup_id": w1["lookup_id"]})
        assert attach_again.status_code == 200 and all(a["created"] is False for a in attach_again.json()["attached"])
        consult_payload = {
            "consultation_text": "요즘 식당까지 가는 길이 불편해지셨나요? → 가정 식사 지원을 원하신다고 하셨습니다.",
            "desired_support": "가정 식사 지원",
            "recontact_date": "2026-12-22",
            "service_usage_status": "unknown",
        }
        save = sw.post(f"{base}/api/cases/{case_id}/consultation", json=consult_payload)
        assert save.status_code == 200 and save.json()["case_status"] == "consult_saved"
        consult_id = save.json()["consultation"]["id"]
        # 저장 연타: 같은 요청을 동시에 여러 번 보내도 버전/건이 늘지 않는다.
        import concurrent.futures

        def post_same(_):
            return sw.post(f"{base}/api/cases/{case_id}/consultation", json=consult_payload)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(post_same, range(4)))
        assert all(r.status_code == 200 for r in results)
        assert sum(1 for r in results if r.json()["changed"]) == 0  # 이미 저장된 동일 내용
        d_after_save = sw.get(f"{base}/api/cases/{case_id}").json()
        assert d_after_save["consultation"]["id"] == consult_id
        assert d_after_save["consultation"]["version"] == 1
        assert len(d_after_save["consultation"]["history"]) == 1
        assert d_after_save["consultation"]["service_usage_label"] == "이용 여부 미확인"
        assert d_after_save["case"]["status"] == "consult_saved"
        assert len(d_after_save["welfare_evidence"]) == 2
        # 같은 case_id에서 원문 근거와 수정한 문구 재조회
        assert any(e["snapshot"]["card_key"] == "DEMO-SVC-001" for e in d_after_save["welfare_evidence"])
        assert "가정 식사 지원을 원하신다고" in d_after_save["consultation"]["consultation_text"]
        # 재연락 예정
        plan = sw.post(f"{base}/api/cases/{case_id}/recontact", json={"recontact_date": "2026-12-22"})
        assert plan.status_code == 200 and plan.json()["case_status"] == "recontact_planned"

        # 보호자 화면은 여전히 상담 원문/근거를 볼 수 없다.
        gs2 = guardian.get(f"{base}/api/guardian/summary").json()
        assert "consultation" not in gs2 and "welfare_evidence" not in gs2
        assert gs2["case"]["status"] == "recontact_planned"

        # ---------------- 서버 재시작(같은 DB): 같은 case_id로 복원 ----------------
    with run_server(db) as srv2:
        sw2 = login(srv2.base, "sw_kim")
        detail_restart = sw2.get(f"{srv2.base}/api/cases/{case_id}").json()
        assert detail_restart["case"]["id"] == case_id
        assert detail_restart["case"]["status"] == "recontact_planned"
        assert detail_restart["consultation"]["id"] == consult_id
        assert detail_restart["consultation"]["consultation_text"] == consult_payload["consultation_text"]
        assert detail_restart["consultation"]["recontact_date"] == "2026-12-22"
        assert len(detail_restart["welfare_evidence"]) == 2
        assert len(detail_restart["guardian_responses"]) == 1
        dash_restart = sw2.get(f"{srv2.base}/api/dashboard").json()
        b_after = next(p for p in dash_restart["participants"] if p["participant"]["id"] == "B")
        assert b_after["case"]["id"] == case_id and b_after["case"]["status"] == "recontact_planned"
        # 새 서버에서도 보호자 기존 계정 로그인·요약 조회 가능(공유 유지)
        guardian2 = login(srv2.base, "guardian_b")
        gs3 = guardian2.get(f"{srv2.base}/api/guardian/summary").json()
        assert gs3["case"]["status"] == "recontact_planned"


# ---------------------------------------------------- 4C failure scenarios
def test_welfare_empty_missing_detail_auth_fail_partial_and_real_no_demo(tmp_path):
    db = tmp_path / "welfare_cases.db"
    with run_server(db) as srv:
        sw = login(srv.base, "sw_kim")
        case_id = b_case_for(srv.base, sw)
        base = srv.base

        # 결과 0건
        empty = sw.get(f"{base}/api/welfare/search", params={"scenario": "empty"}).json()
        assert [s["status"] for s in empty["steps"]] == ["empty", "not_called", "not_called"]
        assert empty["cards"] == [] and empty["steps"][0]["items"] == []
        assert empty["ai_summary"]["calls"] == 0
        assert empty["missing"]
        r = sw.post(f"{base}/api/cases/{case_id}/welfare-evidence", json={"lookup_id": empty["lookup_id"]})
        assert r.status_code == 400  # 0건 결과에는 근거를 붙이지 않음

        # 상세 누락: 1·3단계 출처 유지, 2단계 확인 필요, 가상 자료로 채우지 않음
        md = sw.get(f"{base}/api/welfare/search", params={"scenario": "missing_detail"}).json()
        assert [s["status"] for s in md["steps"]] == ["ok", "missing", "ok"]
        assert md["steps"][0]["source_type"] == "virtual" and md["steps"][2]["source_type"] == "virtual"
        assert md["steps"][1]["items"] == []
        assert any("②" in m for m in md["missing"])
        assert {c["card_key"] for c in md["cards"]} == {"DEMO-SVC-001", "DEMO-ORG-001"}
        assert md["services"][0]["title"].startswith("가상")  # 목록 근거 유지(가상 출처 명시)
        assert md["ai_summary"]["used"] is False

        # 인증 실패: 1회만 시도(upstream_calls=1), 2·3단계 호출 안 함, 재호출은 캐시로 0회
        af1 = sw.get(f"{base}/api/welfare/search", params={"scenario": "auth_fail"}).json()
        assert [s["status"] for s in af1["steps"]] == ["auth_fail", "not_called", "not_called"]
        assert af1["steps"][0]["source_type"] == "none"
        assert af1["upstream_calls"] == 1 and af1["cached"] is False
        assert af1["cards"] == []
        af2 = sw.get(f"{base}/api/welfare/search", params={"scenario": "auth_fail"}).json()
        assert af2["cached"] is True and af2["upstream_calls"] == 0
        assert af2["steps"][0]["status"] == "auth_fail"
        log = sqlite3.connect(str(db))
        total_upstream = log.execute(
            "SELECT COALESCE(SUM(upstream_calls),0) FROM welfare_lookup_log WHERE scenario='auth_fail'"
        ).fetchone()[0]
        log.close()
        assert total_upstream == 1  # 인증 오류 반복 호출 없음
        r = sw.post(f"{base}/api/cases/{case_id}/welfare-evidence", json={"lookup_id": af1["lookup_id"]})
        assert r.status_code == 400

        # 일부만 조회: 기관 실패, 1·2단계 출처 유지, 누락 확인 필요
        partial = sw.get(f"{base}/api/welfare/search", params={"scenario": "partial"}).json()
        assert [s["status"] for s in partial["steps"]] == ["ok", "ok", "missing"]
        assert partial["institutions"] == []
        assert {c["card_key"] for c in partial["cards"]} == {"DEMO-SVC-001"}
        assert partial["steps"][2]["items"] == [] and any("③" in m for m in partial["missing"])
        assert partial["missing"] and partial["ai_summary"]["used"] is False

        # 실서비스 요청에는 가상 DEMO 자료를 붙이지 않는다.
        real = sw.get(f"{base}/api/welfare/search", params={"dataset": "real"}).json()
        assert real["dataset"] == "real_unavailable"
        assert real["cards"] == [] and real["services"] == [] and real["institutions"] == []
        assert all(s["status"] == "not_called" for s in real["steps"])
        assert real["approved_real_data"] is False
        assert all("DEMO-" not in json.dumps(s, ensure_ascii=False) for s in real["steps"])

        # 조회 실패 시에도 상담은 남는다: 상담 저장 후 인증 실패 조회를 해도 기존 상담 유지
        guardian = login(base, "guardian_b")
        guardian.post(f"{base}/api/cases/{case_id}/guardian-response", json={"response_type": "request_review", "message": "확인 요청"})
        sw.post(f"{base}/api/cases/{case_id}/confirm", json={})
        saved = sw.post(
            f"{base}/api/cases/{case_id}/consultation",
            json={"consultation_text": "조회 실패와 무관하게 저장된 상담", "desired_support": "가정 식사 지원", "service_usage_status": "unknown"},
        )
        assert saved.status_code == 200 and saved.json()["case_status"] == "consult_saved"
        sw.get(f"{base}/api/welfare/search", params={"scenario": "auth_fail"})
        detail = sw.get(f"{base}/api/cases/{case_id}").json()
        assert detail["consultation"]["consultation_text"] == "조회 실패와 무관하게 저장된 상담"
        assert detail["welfare_evidence"] == []
        assert detail["consultation"]["recommendation_json"] is None


# ------------------------------------------------------------- elder events
def test_elder_help_request_and_withdrawal_via_api_and_notifications(tmp_path):
    with run_server(tmp_path / "elder.db") as srv:
        base = srv.base
        sw = login(base, "sw_kim")
        elder = login(base, "elder_b")
        guardian = login(base, "guardian_b")
        case_id = b_case_for(base, sw)
        old_token = guardian.get(f"{base}/api/guardian/summary").json()["share_link"]["share_token"]
        # 본인 도움 요청 → 복지사 확인 단계로 바로 인계, 복지사 알림 1건
        r = elder.post(f"{base}/api/elder/respond", json={"response_type": "need_help", "message": "식당 가는 길이 불편해요"})
        assert r.status_code == 200 and r.json()["handoff"]["handed_off"] is True
        assert r.json()["case_status"] == "social_worker_confirmed"
        dash = sw.get(f"{base}/api/dashboard").json()
        handoff_notifs = [n for n in dash["notifications"] if n["case_id"] == case_id and n["kind"] == "handoff"]
        assert len(handoff_notifs) == 1
        # 늦은 보호자 응답은 상태를 되돌리지 않는다.
        late = guardian.post(f"{base}/api/cases/{case_id}/guardian-response", json={"response_type": "request_review", "message": "늦음"})
        assert late.status_code == 409
        assert sw.get(f"{base}/api/cases/{case_id}").json()["case"]["status"] == "social_worker_confirmed"
        # 참여 철회 → guardian 기존 링크/읽기/쓰기 차단, 복지사 수집 API 거부
        w = elder.post(f"{base}/api/participants/B/withdraw", json={"reason": "본인 요청"})
        assert w.status_code == 200 and w.json()["withdrawn"] is True
        assert guardian.get(f"{base}/api/guardian/summary").status_code == 403
        assert guardian.get(f"{base}/api/guardian/summary", headers={"X-Share-Token": old_token}).status_code == 403
        assert guardian.get(f"{base}/api/notifications").status_code == 403
        assert guardian.post(f"{base}/api/cases/{case_id}/guardian-response", json={"response_type": "ok"}).status_code == 403
        obs = sw.post(
            f"{base}/api/observations",
            json={"participant_id": "B", "date": "2026-12-19", "steps": 1500, "through_date": "2026-12-19"},
        )
        assert obs.status_code == 409 and obs.json()["error"]["code"] == "participation_withdrawn"
        # 어르신 화면에도 철회 반영
        eo = elder.get(f"{base}/api/elder/overview").json()
        assert eo["participant"]["participation_consent"] is False and eo["case"]["status"] == "participation_withdrawn"

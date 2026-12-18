"""4A 자동 시험: 3단계 결과→케이스, 권한, 동의·인계, 상담 저장, 재시작, 정정 사본 ①·②."""
from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.service import (
    DEMO_DEADLINE_DATE,
    DEMO_SOURCE,
    DEMO_START_DATE,
    OBSERVATION_SCOPE,
    PATTERN_B,
    ServiceError,
    WalkCareService,
)


@pytest.fixture
def svc(tmp_path):
    path = tmp_path / "test.db"
    service = WalkCareService(path)
    assert service.initialize() is True
    return service


def login_as(service, account_id):
    return service.authenticate(service.login(account_id)["token"])


def sw(service):
    return login_as(service, "sw_kim")


def guardian_b(service):
    return login_as(service, "guardian_b")


def elder_b(service):
    return login_as(service, "elder_b")


def b_participant(service, account=None, through=None):
    account = account or sw(service)
    dash = service.get_dashboard(account, through)
    return next(p for p in dash["participants"] if p["participant"]["id"] == "B")


def b_case_id(service):
    return b_participant(service)["case"]["id"]


def advance_b_to_recontact(service):
    account = sw(service)
    case_id = b_case_id(service)
    g = guardian_b(service)
    service.guardian_respond(g, case_id, "request_review", "요즘 식당 가는 길이 불편해 보여요.")
    service.confirm_guardian_response(account, case_id, "확인함")
    saved = service.save_consultation(
        account,
        case_id,
        {
            "consultation_text": "요즘 식당까지 가는 길이 불편해지셨나요?",
            "desired_support": "가정 식사 지원",
            "recontact_date": "2026-12-22",
            "service_usage_status": "unknown",
        },
    )
    planned = service.plan_recontact(account, case_id, "2026-12-22")
    detail = service.get_case_detail(account, case_id)
    return {
        "case_id": case_id,
        "consultation_id": saved["consultation"]["id"],
        "status": planned["case_status"],
        "detail": detail,
    }


def count_rows(service, sql, params=()):
    with service._read() as conn:  # noqa: SLF001
        return conn.execute(sql, params).fetchone()[0]


def ingest_day(service, participant_id, date_value, steps=None, *, quality="valid", scheduled=True, pair="DEMO-PAIR-B", through=None, actor="sw_kim", reason=None, device_pair=None):
    return service.ingest_observation(
        participant_id,
        device_pair_id=device_pair or pair,
        observation_scope=OBSERVATION_SCOPE,
        source=DEMO_SOURCE,
        date_value=date_value,
        scheduled=scheduled,
        quality=quality,
        steps=steps,
        actor_account_id=actor,
        reason=reason,
        through_date=through,
    )


# ---------------------------------------------------------------- seed/restart
def test_fresh_presentation_seed_creates_A_B_C_from_engine_and_B_is_guardian_pending(svc):
    account = sw(svc)
    dash = service = svc.get_dashboard(account)
    by_id = {p["participant"]["id"]: p for p in dash["participants"]}
    assert set(by_id) == {"A", "B", "C"}
    assert by_id["A"]["today"]["steps"] == 1550
    assert by_id["A"]["today"]["m"] == 1550
    assert by_id["A"]["case"] is None
    assert by_id["A"]["evaluation"]["activity_signals"] == []
    assert by_id["B"]["today"]["steps"] == 1550
    assert by_id["B"]["today"]["m"] == 4000
    assert by_id["B"]["today"]["decrease_rate_pct"] == pytest.approx(61.25)
    assert by_id["B"]["today"]["s"] == pytest.approx(10.91, abs=0.01)
    assert by_id["B"]["today"]["activity_signal"] is True
    assert by_id["B"]["evaluation"]["activity_signals"] == [DEMO_DEADLINE_DATE]
    bcase = by_id["B"]["case"]
    assert bcase["cause"] == "activity_decline"
    assert bcase["status"] == "guardian_pending"
    assert bcase["id"].startswith("case-")
    ccase = by_id["C"]["case"]
    assert ccase["cause"] == "device_missing"  # 기기 확인은 활동 확인과 분리
    assert ccase["id"] != bcase["id"]
    assert by_id["C"]["today"]["steps"] is None
    assert by_id["C"]["today"]["collection_state"] == "missing"
    assert by_id["C"]["today"]["missing_streak"] == 2
    assert by_id["C"]["evaluation"]["device_checks"] == [DEMO_DEADLINE_DATE]
    assert by_id["C"]["evaluation"]["activity_signals"] == []
    # C의 셋째 결측은 시험 전용이므로 발표 DB에는 없다(30일차까지만).
    assert all(it["date"] <= DEMO_DEADLINE_DATE for it in by_id["C"]["timeline"])
    assert by_id["B"]["today"]["collection_state"] == "valid"
    # 발표 DB는 보호자 대기에서 시작하므로 아직 상담/응답이 없다.
    assert by_id["B"]["guardian_response"] is None
    assert by_id["B"]["consultation"] is None
    # B 보호자 대기 시작 시 복지사 인계 알림을 미리 보내지 않는다.
    assert dash["notifications"] == []


def test_restart_does_not_reset_existing_db_or_case_id(svc, tmp_path):
    case_id = b_case_id(svc)
    g = guardian_b(svc)
    svc.guardian_respond(g, case_id, "request_review", "걱정됩니다")
    status_before = svc.get_case_detail(sw(svc), case_id)["case"]["status"]
    assert status_before == "guardian_responded"

    restarted = WalkCareService(svc.db_path)
    assert restarted.initialize() is False  # 기존 DB 보존
    detail = restarted.get_case_detail(sw(restarted), case_id)
    assert detail["case"]["id"] == case_id
    assert detail["case"]["status"] == "guardian_responded"
    assert len(detail["guardian_responses"]) == 1
    assert len(restarted.get_dashboard(sw(restarted))["participants"]) == 3


# --------------------------------------------------------------- permissions
def test_role_and_assignment_access_controls(svc):
    account = sw(svc)
    case_id = b_case_id(svc)
    other_sw = login_as(svc, "sw_other")
    elder_a = login_as(svc, "elder_a")
    elder_b_ = elder_b(svc)
    guardian_a = login_as(svc, "guardian_a")
    guardian_b_ = guardian_b(svc)

    # 미배정 복지사: 대시보드 비어 있고 B 상세 403
    assert svc.get_dashboard(other_sw)["participants"] == []
    with pytest.raises(ServiceError) as exc:
        svc.get_case_detail(other_sw, case_id)
    assert exc.value.http_status == 403
    with pytest.raises(ServiceError) as exc:
        svc.save_consultation(other_sw, case_id, {"consultation_text": "x", "service_usage_status": "unknown"})
    assert exc.value.http_status == 403

    # 다른 어르신/보호자는 B 상세 접근 불가
    for acc in (elder_a, guardian_a):
        with pytest.raises(ServiceError) as exc:
            svc.get_case_detail(acc, case_id)
        assert exc.value.http_status == 403

    # 어르신 본인: 제한 보기, 상담 원문·내부 근거 없음
    own = svc.get_case_detail(elder_b_, case_id)
    assert own["mode"] == "elder"
    assert own["today"]["steps"] == 1550
    assert "consultation" not in own and "evidence" not in own
    # 보호자: 동의된 요약/자기 응답만, 상담 원문·내부 근거 없음
    g_summary = svc.get_guardian_summary(guardian_b_)
    assert g_summary["participant"]["id"] == "B"
    assert "consultation" not in g_summary and "evidence" not in g_summary
    assert g_summary["my_responses"] == []
    g_view = svc.get_case_detail(guardian_b_, case_id)
    assert g_view["mode"] == "guardian"
    assert "consultation" not in g_view and "evidence" not in g_view

    # 로그인 토큰 없음/잘못된 토큰/만료 세션
    with pytest.raises(ServiceError) as exc:
        svc.authenticate(None)
    assert exc.value.http_status == 401
    with pytest.raises(ServiceError):
        svc.authenticate("not-a-session")
    expired = "expired-token-for-test"
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    with svc._write() as conn:  # noqa: SLF001
        conn.execute(
            "INSERT INTO sessions(token, account_id, created_at, expires_at) VALUES (?, 'sw_kim', ?, ?)",
            (expired, past, past),
        )
    with pytest.raises(ServiceError) as exc:
        svc.authenticate(expired)
    assert exc.value.code == "session_expired"


def test_other_account_and_old_share_link_after_revoke_are_blocked(svc):
    account = sw(svc)
    case_id = b_case_id(svc)
    gb = guardian_b(svc)
    ga = login_as(svc, "guardian_a")
    summary = svc.get_guardian_summary(gb)
    old_token = summary["share_link"]["share_token"]
    assert old_token
    # 다른 보호자 계정은 B 요약과 토큰 접근 불가
    with pytest.raises(ServiceError) as exc:
        svc.get_guardian_summary(ga, participant_id="B", share_token=old_token)
    assert exc.value.http_status == 403
    # 잘못된(이전) 토큰은 같은 계정도 거부
    with pytest.raises(ServiceError) as exc:
        svc.get_guardian_summary(gb, share_token="old-or-wrong-token")
    assert exc.value.code == "stale_share_link"

    res = svc.simulate_case_event(account, case_id, "sharing_revoked")
    assert res["state_changed"] is True
    assert res["sharing_active"] is False
    assert res["case_status"] == "social_worker_confirmed"
    # 이전 링크·현재 토큰 모두 즉시 무효, 읽기·쓰기·알림 차단
    for token in (old_token, None):
        with pytest.raises(ServiceError) as exc:
            svc.get_guardian_summary(gb, share_token=token)
        assert exc.value.http_status == 403
    with pytest.raises(ServiceError) as exc:
        svc.guardian_respond(gb, case_id, "ok", "늦은 응답")
    assert exc.value.http_status == 403
    with pytest.raises(ServiceError) as exc:
        svc.get_notifications(gb)
    assert exc.value.http_status == 403
    with pytest.raises(ServiceError) as exc:
        svc.get_guardian_summary(login_as(svc, "guardian_b"))
    assert exc.value.http_status == 403


# --------------------------------------------------------------- B workflow
def test_B_workflow_order_save_idempotent_recontact_and_restart(svc):
    account = sw(svc)
    case_id = b_case_id(svc)
    gb = guardian_b(svc)

    # 보호자 응답 전에는 확인·상담 저장 불가
    with pytest.raises(ServiceError) as exc:
        svc.confirm_guardian_response(account, case_id)
    assert exc.value.code == "guardian_response_required"
    with pytest.raises(ServiceError) as exc:
        svc.save_consultation(account, case_id, {"consultation_text": "x", "service_usage_status": "unknown"})
    assert exc.value.code == "not_ready_for_consultation"

    # 보호자 응답
    res = svc.guardian_respond(gb, case_id, "request_review", "걱정됩니다")
    assert res["state_changed"] is True
    assert res["case_status"] == "guardian_responded"
    # 같은 응답 중복 요청은 응답/알림을 늘리지 않음
    dup = svc.guardian_respond(gb, case_id, "request_review", "걱정됩니다")
    assert dup["duplicate"] is True and dup["state_changed"] is False
    assert count_rows(svc, "SELECT COUNT(*) FROM guardian_responses WHERE case_id=?", (case_id,)) == 1
    assert count_rows(svc, "SELECT COUNT(*) FROM notifications WHERE account_id='sw_kim'") == 1
    # 늦은 다른 응답은 상태를 되돌리지 않음
    with pytest.raises(ServiceError) as exc:
        svc.guardian_respond(gb, case_id, "ok", "늦은 응답")
    assert exc.value.http_status == 409
    assert svc.get_case_detail(account, case_id)["case"]["status"] == "guardian_responded"

    # 복지사 확인
    conf = svc.confirm_guardian_response(account, case_id, "확인함")
    assert conf["case_status"] == "social_worker_confirmed"
    assert svc.confirm_guardian_response(account, case_id)["duplicate"] is True

    # 추천(LLM/복지정보) 없이 상담 저장
    payload = {
        "consultation_text": "요즘 식당까지 가는 길이 불편해지셨나요?",
        "desired_support": "가정 식사 지원",
        "recontact_date": None,
        "service_usage_status": "unknown",
    }
    saved = svc.save_consultation(account, case_id, payload)
    assert saved["case_status"] == "consult_saved"
    assert saved["consultation"]["version"] == 1
    assert saved["consultation"]["recommendation_json"] is None
    assert saved["consultation"]["service_usage_label"] == "이용 여부 미확인"
    consult_id = saved["consultation"]["id"]
    # 같은 내용 재저장(연타) → 중복 생성 없음
    again = svc.save_consultation(account, case_id, payload)
    assert again["duplicate"] is True and again["changed"] is False
    assert again["consultation"]["id"] == consult_id and again["consultation"]["version"] == 1
    assert count_rows(svc, "SELECT COUNT(*) FROM consultations WHERE case_id=?", (case_id,)) == 1
    assert count_rows(svc, "SELECT COUNT(*) FROM consultation_revisions WHERE consultation_id=?", (consult_id,)) == 1

    # 재연락 예정
    planned = svc.plan_recontact(account, case_id, "2026-12-22")
    assert planned["case_status"] == "recontact_planned"
    assert planned["consultation"]["recontact_date"] == "2026-12-22"
    assert svc.plan_recontact(account, case_id, "2026-12-22")["duplicate"] is True

    # 서버 재시작 후 같은 case_id로 재조회: 응답·상담·상태 보존
    restarted = WalkCareService(svc.db_path)
    assert restarted.initialize() is False
    account2 = sw(restarted)
    detail = restarted.get_case_detail(account2, case_id)
    assert detail["case"]["id"] == case_id
    assert detail["case"]["status"] == "recontact_planned"
    assert detail["consultation"]["id"] == consult_id
    assert detail["consultation"]["consultation_text"] == payload["consultation_text"]
    assert detail["consultation"]["desired_support"] == "가정 식사 지원"
    assert detail["consultation"]["recontact_date"] == "2026-12-22"
    assert detail["consultation"]["service_usage_status"] == "unknown"
    assert len(detail["consultation"]["history"]) == 1
    assert len(detail["guardian_responses"]) == 1
    # 보호자는 여전히 상담 원문을 받지 못한다.
    gs = restarted.get_guardian_summary(login_as(restarted, "guardian_b"))
    assert "consultation" not in gs and "consultation_text" not in str(gs)


def test_consultation_edit_preserves_recontact_planned_and_records_history(svc):
    account = sw(svc)
    info = advance_b_to_recontact(svc)
    case_id = info["case_id"]
    edited = svc.save_consultation(
        account,
        case_id,
        {
            "consultation_text": "요즘 식당까지 가는 길이 불편해지셨나요? 가정 식사 지원을 원하신다고 하셨습니다.",
            "desired_support": "가정 식사 지원",
            "recontact_date": "2026-12-22",
            "service_usage_status": "not_using",
        },
    )
    assert edited["case_status"] == "recontact_planned"  # 수정 저장이 상태를 되돌리지 않음
    assert edited["consultation"]["version"] == 2
    assert len(edited["consultation"]["history"]) == 2
    assert edited["consultation"]["service_usage_status"] == "not_using"


def test_concurrent_guardian_responses_and_consultation_saves_do_not_duplicate(svc):
    account = sw(svc)
    case_id = b_case_id(svc)
    gb = guardian_b(svc)

    def send_response(kind):
        try:
            return ("ok", svc.guardian_respond(gb, case_id, kind, "동시 요청"))
        except ServiceError as exc:
            return ("error", exc.code)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(send_response, ["request_review", "ok", "request_review", "ok"]))
    assert count_rows(svc, "SELECT COUNT(*) FROM guardian_responses WHERE case_id=?", (case_id,)) == 1
    assert svc.get_case_detail(account, case_id)["case"]["status"] == "guardian_responded"
    assert count_rows(svc, "SELECT COUNT(*) FROM notifications WHERE account_id='sw_kim' AND kind='guardian_response'") == 1

    svc.confirm_guardian_response(account, case_id)
    payload = {"consultation_text": "동시 저장 시험", "desired_support": "가정 식사 지원", "service_usage_status": "unknown"}

    def save(_):
        return svc.save_consultation(account, case_id, payload)

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(save, range(5)))
    assert count_rows(svc, "SELECT COUNT(*) FROM consultations WHERE case_id=?", (case_id,)) == 1
    consult_id = results[0]["consultation"]["id"]
    assert count_rows(svc, "SELECT COUNT(*) FROM consultation_revisions WHERE consultation_id=?", (consult_id,)) == 1
    assert sum(1 for r in results if r["changed"]) == 1
    detail = svc.get_case_detail(account, case_id)
    assert detail["consultation"]["version"] == 1
    assert detail["case"]["status"] == "consult_saved"


# ----------------------------------------------------- handoff / revocation
@pytest.mark.parametrize("event", ["guardian_unavailable", "sharing_declined", "sharing_expired", "sharing_revoked", "virtual_high_risk"])
def test_handoff_events_when_participation_consent_valid(tmp_path, event):
    service = WalkCareService(tmp_path / f"{event}.db")
    service.initialize()
    account = sw(service)
    case_id = b_case_id(service)
    res = service.simulate_case_event(account, case_id, event)
    assert res["state_changed"] is True
    assert res["case_status"] == "social_worker_confirmed"
    assert count_rows(service, "SELECT COUNT(*) FROM notifications WHERE account_id='sw_kim' AND kind='handoff'") == 1
    # 반복 이벤트는 상태를 되돌리거나 알림을 늘리지 않는다.
    res2 = service.simulate_case_event(account, case_id, event)
    assert res2["state_changed"] is False
    assert res2["case_status"] == "social_worker_confirmed"
    assert count_rows(service, "SELECT COUNT(*) FROM notifications WHERE account_id='sw_kim' AND kind='handoff'") == 1
    if event in ("sharing_declined", "sharing_expired", "sharing_revoked"):
        assert res["sharing_active"] is False
        with pytest.raises(ServiceError) as exc:
            service.get_guardian_summary(login_as(service, "guardian_b"))
        assert exc.value.http_status == 403
    else:
        # 보호자 부재/가상 고위험 인계 후 늦은 보호자 응답은 상태를 되돌리지 않는다.
        with pytest.raises(ServiceError) as exc:
            service.guardian_respond(login_as(service, "guardian_b"), case_id, "request_review", "늦은 응답")
        assert exc.value.http_status == 409
        assert service.get_case_detail(account, case_id)["case"]["status"] == "social_worker_confirmed"


def test_guardian_declining_sharing_hands_off_and_blocks_access(svc):
    account = sw(svc)
    case_id = b_case_id(svc)
    gb = guardian_b(svc)
    old_token = svc.get_guardian_summary(gb)["share_link"]["share_token"]
    res = svc.guardian_respond(gb, case_id, "decline_sharing", "공유하지 않겠습니다")
    assert res["accepted"] is True
    assert res["sharing_active"] is False
    assert res["case_status"] == "social_worker_confirmed"
    detail = svc.get_case_detail(account, case_id)
    assert detail["participant"]["sharing_active"] is False
    assert detail["guardian_responses"][0]["response_type"] == "decline_sharing"
    with pytest.raises(ServiceError):
        svc.get_guardian_summary(login_as(svc, "guardian_b"), share_token=old_token)
    assert count_rows(svc, "SELECT COUNT(*) FROM notifications WHERE account_id='sw_kim' AND kind='handoff'") == 1


def test_elder_help_request_hands_off_once_without_duplicate_notifications(svc):
    account = sw(svc)
    case_id = b_case_id(svc)
    e = elder_b(svc)
    res = svc.elder_respond(e, "need_help", "식당 가는 길이 불편해요")
    assert res["accepted"] is True
    assert res["handoff"]["handed_off"] is True
    assert res["case_status"] == "social_worker_confirmed"
    assert count_rows(svc, "SELECT COUNT(*) FROM notifications WHERE account_id='sw_kim' AND kind='handoff'") == 1
    # 반복 도움 요청: 상태/알림 중복 없음
    res2 = svc.elder_respond(e, "help_request", "다시 도움 요청")
    assert res2["handoff"]["handed_off"] is False
    assert res2["case_status"] == "social_worker_confirmed"
    assert count_rows(svc, "SELECT COUNT(*) FROM notifications WHERE account_id='sw_kim' AND kind='handoff'") == 1
    assert svc.get_case_detail(account, case_id)["case"]["status"] == "social_worker_confirmed"


def test_participation_withdrawal_stops_collection_judgment_contact_and_guardian_access(svc):
    account = sw(svc)
    case_id = b_case_id(svc)
    gb = guardian_b(svc)
    e = elder_b(svc)
    old_token = svc.get_guardian_summary(gb)["share_link"]["share_token"]
    notifications_before = count_rows(svc, "SELECT COUNT(*) FROM notifications")
    res = svc.withdraw_participation(e, "B", "본인 요청")
    assert res["withdrawn"] is True and res["duplicate"] is False
    assert case_id in res["cases_changed"]
    assert svc.withdraw_participation(e, "B")["duplicate"] is True
    detail = svc.get_case_detail(account, case_id)
    assert detail["case"]["status"] == "participation_withdrawn"
    assert detail["participant"]["participation_consent"] is False
    assert detail["participant"]["sharing_active"] is False
    # 수집·판정 중단: 관측 입력 거부, sync 건너뜀
    with pytest.raises(ServiceError) as exc:
        ingest_day(svc, "B", "2026-12-19", 1500, through="2026-12-19")
    assert exc.value.code == "participation_withdrawn"
    assert svc.sync_participant("B", "2026-12-19")["skipped"] is True
    # 연락·상담 저장·도움 요청 중단
    with pytest.raises(ServiceError) as exc:
        svc.elder_respond(e, "help_request", "도움")
    assert exc.value.code == "participation_withdrawn"
    with pytest.raises(ServiceError) as exc:
        svc.save_consultation(account, case_id, {"consultation_text": "x", "service_usage_status": "unknown"})
    assert exc.value.code == "participation_withdrawn"
    ev = svc.simulate_case_event(account, case_id, "virtual_high_risk")
    assert ev["accepted"] is False
    assert ev["state_changed"] is False
    assert ev["case_status"] == "participation_withdrawn"
    # 보호자 접근 차단
    for token in (old_token, None):
        with pytest.raises(ServiceError) as exc:
            svc.get_guardian_summary(login_as(svc, "guardian_b"), share_token=token)
        assert exc.value.http_status == 403
    # 철회로 인한 새 알림/연락 없음
    assert count_rows(svc, "SELECT COUNT(*) FROM notifications") == notifications_before


# --------------------------------------------------- copies ① and ② / dedup
def test_copy1_add_day31_1500_keeps_same_single_case_id(svc, tmp_path):
    info = advance_b_to_recontact(svc)
    case_id = info["case_id"]
    notifications_before = count_rows(svc, "SELECT COUNT(*) FROM notifications")
    copy_path = tmp_path / "copy1.db"
    svc.copy_database(copy_path)
    copy = WalkCareService(copy_path)
    assert copy.initialize() is False
    res = ingest_day(copy, "B", "2026-12-19", 1500, through="2026-12-19")
    assert res["changed"] is True and res["sync"]["new_cases"] == 0
    assert res["sync"]["evidence_added"] == 2
    account = sw(copy)
    b = b_participant(copy, account, through="2026-12-19")
    activity_cases = [c for c in b["cases"] if c["cause"] == "activity_decline"]
    assert len(activity_cases) == 1
    assert activity_cases[0]["id"] == case_id
    assert activity_cases[0]["status"] == "recontact_planned"  # 상태 보존
    assert activity_cases[0]["active_evidence_count"] == 4
    assert b["evaluation"]["activity_signals"] == ["2026-12-18", "2026-12-19"]
    # 같은 하락의 추가 근거일 뿐 새 건/재발송 없음
    assert count_rows(copy, "SELECT COUNT(*) FROM notifications") == notifications_before
    assert copy.get_case_detail(account, case_id)["audit"][-1]["event_type"] != "review_required"
    # 상담·응답·ID 보존
    assert copy.get_case_detail(account, case_id)["consultation"]["id"] == info["consultation_id"]
    assert len(copy.get_case_detail(account, case_id)["guardian_responses"]) == 1


def test_copy2_correct_day29_to_4000_without_day31_marks_review_and_zero_resend(svc, tmp_path):
    info = advance_b_to_recontact(svc)
    case_id = info["case_id"]
    notifications_before = count_rows(svc, "SELECT COUNT(*) FROM notifications")
    transitions_before = count_rows(svc, "SELECT COUNT(*) FROM case_transitions WHERE case_id=?", (case_id,))
    copy_path = tmp_path / "copy2.db"
    svc.copy_database(copy_path)
    copy = WalkCareService(copy_path)
    assert copy.initialize() is False
    account = sw(copy)
    # 31일차 없이 29일차만 4000으로 정정
    res = ingest_day(copy, "B", "2026-12-17", 4000, through="2026-12-19", reason="29일차 정정 시험")
    assert res["changed"] is True
    assert res["correction"] is True
    assert res["sync"]["new_cases"] == 0
    assert res["sync"]["evidence_removed"] == 2
    assert res["sync"]["activity_signals"] == []  # 30일차까지 활동 신호 0건
    b = b_participant(copy, account)  # 기본 마감일(30일차) 기준
    assert b["today"]["date"] == DEMO_DEADLINE_DATE
    assert b["today"]["steps"] == 1550  # 30일차는 관측됨
    assert b["today"]["observation_quality"] == "유효"
    assert b["today"]["activity_signal"] is False
    assert b["today"]["activity_status"] == "하락 관찰"  # 관찰만, 안부 확인 신호 아님
    assert b["evaluation"]["activity_signals"] == []
    assert b["case"]["id"] == case_id
    assert b["case"]["status"] == "recontact_planned"  # 상태 유지(다운그레이드 없음)
    assert b["case"]["review_required"] is True
    assert b["case"]["active_evidence_count"] == 0
    assert b["case"]["total_evidence_count"] == 2
    # 기존 상담·응답·ID와 변경 이력 보존
    detail = copy.get_case_detail(account, case_id)
    assert detail["consultation"]["id"] == info["consultation_id"]
    assert detail["consultation"]["consultation_text"] == "요즘 식당까지 가는 길이 불편해지셨나요?"
    assert detail["consultation"]["version"] == 1
    assert len(detail["consultation"]["history"]) == 1
    assert len(detail["guardian_responses"]) == 1
    assert detail["guardian_responses"][0]["response_type"] == "request_review"
    assert any(a["event_type"] == "review_required" and a["detail"].get("resend_count") == 0 for a in detail["audit"])
    assert any(a["event_type"] == "evidence_removed" for a in detail["audit"])
    # 상태 전이/알림 재발송 0회
    assert count_rows(copy, "SELECT COUNT(*) FROM notifications") == notifications_before
    assert count_rows(copy, "SELECT COUNT(*) FROM case_transitions WHERE case_id=?", (case_id,)) == transitions_before
    # 정정 이력이 남고, 같은 내용 재입력은 무시된다.
    corr_rows = count_rows(copy, "SELECT COUNT(*) FROM observation_corrections WHERE participant_id='B' AND date='2026-12-17'")
    assert corr_rows == 1
    dup = ingest_day(copy, "B", "2026-12-17", 4000, through="2026-12-19")
    assert dup["changed"] is False and dup["duplicate_ignored"] is True
    assert count_rows(copy, "SELECT COUNT(*) FROM observation_corrections WHERE participant_id='B' AND date='2026-12-17'") == 1


def test_second_device_pair_adds_evidence_to_same_open_case(svc):
    initial_case_id = b_case_id(svc)
    start = datetime.fromisoformat(DEMO_START_DATE).date()
    values = PATTERN_B * 4 + [1600, 1550]
    for i, value in enumerate(values):
        day = (start + timedelta(days=i)).isoformat()
        ingest_day(
            svc,
            "B",
            day,
            value,
            pair="DEMO-PAIR-B2",
            device_pair="DEMO-PAIR-B2",
            through=DEMO_DEADLINE_DATE,
        )
    account = sw(svc)
    detail = svc.get_case_detail(account, initial_case_id)
    activity_cases = [c for c in b_participant(svc)["cases"] if c["cause"] == "activity_decline"]
    assert len(activity_cases) == 1
    assert activity_cases[0]["id"] == initial_case_id
    pairs = {e["device_pair_id"] for e in detail["evidence"] if e["active"]}
    assert pairs == {"DEMO-PAIR-B", "DEMO-PAIR-B2"}
    assert activity_cases[0]["active_evidence_count"] == 4
    # 같은 하락에서 두 규칙이 겹쳐도 한 건(케이스 1개)
    rules = {e["rule"] for e in detail["evidence"] if e["active"] and e["device_pair_id"] == "DEMO-PAIR-B2"}
    assert rules == {"rapid_drop", "cumulative_decline"}


def test_duplicate_same_date_ignored_and_correction_recomputes_from_prior_state(svc):
    # 31일차 1500을 추가한 뒤 29일차를 4000으로 정정하면 30일차 신호는 사라지고
    # 30→31일 연속 하락만 새로 계산되어 31일차 신호 1건이 남는다(이전 상태부터 재계산).
    ingest_day(svc, "B", "2026-12-19", 1500, through="2026-12-19")
    account = sw(svc)
    case_id = b_case_id(svc)
    assert svc.get_case_detail(account, case_id)["case"]["active_evidence_count"] == 4
    ingest_day(svc, "B", "2026-12-17", 4000, through="2026-12-19", reason="재계산 시험")
    b = b_participant(svc, account, through="2026-12-19")
    assert b["evaluation"]["activity_signals"] == ["2026-12-19"]
    assert b["case"]["active_evidence_count"] == 2
    active = [e for e in svc.get_case_detail(account, case_id)["evidence"] if e["active"]]
    assert {e["observation_date"] for e in active} == {"2026-12-19"}
    assert b["case"]["review_required"] is False
    assert b["case"]["id"] == case_id

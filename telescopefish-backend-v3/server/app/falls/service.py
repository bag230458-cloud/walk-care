"""Fall-suspicion event orchestration: detection, alerts, responses and handoff."""
from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any

from psycopg.types.json import Jsonb

from app.cases import service as cases_service
from app.core.access import check_elder
from app.core.consent import has_consent
from app.core.errors import ApiError
from app.core.time import iso, now_kst
from app.falls.detector import FallConfig, detect_fall
from app.notifications import service as notification_service

STATUS_LABELS = {
    "awaiting_elder": "self_check_pending",
    "awaiting_guardian": "guardian_check_pending",
    "escalated": "worker_handoff",
    "resolved": "resolved",
}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ts(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _elder(conn: Any, elder_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, alias, worker_id, user_id, region_code, dong FROM elders WHERE id = %s", (elder_id,)
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "대상자를 찾을 수 없습니다")
    return row


def _recent_rows(elder_id: int, source: str, seconds: float) -> dict[str, Any]:
    from app.ingest import service as ingest_service

    return ingest_service.recent_raw(elder_id, source, int(max(1, seconds)))


def evaluate_current(
    conn: Any,
    elder_id: int,
    source: str = "slipper",
    *,
    config: FallConfig | None = None,
    now_ms: int | None = None,
    recent_rows: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = config or FallConfig.from_env()
    current_ms = _now_ms() if now_ms is None else int(now_ms)
    rows = recent_rows if recent_rows is not None else _recent_rows(elder_id, source, cfg.window_s + 3)
    result = detect_fall(rows.get("L"), rows.get("R"), now_ms=current_ms, config=cfg)
    result["source"] = source
    result["elder_id"] = int(elder_id)
    if result.get("event_key"):
        result["event_key"] = f"fall_suspected:{source}:{elder_id}:{result.get('impact_time_ms')}"
    return result


def _event_row(conn: Any, event_id: int) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT fe.*, e.alias, e.worker_id, e.user_id AS elder_user_id, e.dong "
        "FROM fall_events fe JOIN elders e ON e.id = fe.elder_id WHERE fe.id = %s",
        (event_id,),
    ).fetchone()


def _guardian_user_ids(conn: Any, elder_id: int) -> list[int]:
    if not has_consent(conn, elder_id, "guardian_alert"):
        return []
    rows = conn.execute(
        "SELECT user_id FROM guardians WHERE elder_id = %s ORDER BY priority, user_id", (elder_id,)
    ).fetchall()
    return [int(row["user_id"]) for row in rows]


def _notify(
    conn: Any,
    *,
    event_id: int,
    user_id: int | None,
    kind: str,
    title: str,
    body: str,
    case_id: int | None,
    stage: str,
) -> int | None:
    if user_id is None:
        return None
    return notification_service.notify(
        conn, int(user_id), kind, title, body, case_id,
        dedup_key=f"fall:{event_id}:{user_id}:{stage}",
    )


def _location_for(conn: Any, elder_id: int) -> dict[str, Any] | None:
    from app.locations import service as locations_service

    try:
        location = locations_service.latest_valid_location(conn, elder_id)
    except Exception:
        return None
    return location


def event_public(conn: Any, row: dict[str, Any], user: dict[str, Any] | None = None) -> dict[str, Any]:
    role = (user or {}).get("role")
    location = _location_for(conn, int(row["elder_id"]))
    show_location = location if role in ("worker", "admin") else None
    status = row["status"]
    return {
        "id": int(row["id"]),
        "elder_id": int(row["elder_id"]),
        "alias": row.get("alias"),
        "dong": row.get("dong"),
        "case_id": row.get("case_id"),
        "event_key": row["event_key"],
        "source": row["source"],
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "risk_level": "urgent" if status != "resolved" else "resolved",
        "urgent": status != "resolved",
        "detected_at": iso(row["detected_at"]),
        "impact_at": iso(row["impact_at"]),
        "last_detected_at": iso(row["last_detected_at"]),
        "elder_response": row.get("elder_response"),
        "elder_responded_at": iso(row.get("elder_responded_at")),
        "guardian_response": row.get("guardian_response"),
        "guardian_responded_at": iso(row.get("guardian_responded_at")),
        "escalated_at": iso(row.get("escalated_at")),
        "escalation_reason": row.get("escalation_reason"),
        "resolved_at": iso(row.get("resolved_at")),
        "resolved_by": row.get("resolved_by"),
        "resolution_note": row.get("resolution_note"),
        "evidence": row.get("evidence") or {},
        "thresholds": row.get("thresholds") or {},
        "quality": row.get("quality") or {},
        "rag_status": row.get("rag_status"),
        "rag_error": row.get("rag_error"),
        "rag_checked_at": iso(row.get("rag_checked_at")),
        "location": show_location,
        "location_available": location is not None,
        "not_diagnosis": True,
        "message": "낙상 의심 신호에 대한 확인 상태입니다. 낙상 확정이나 의료 진단이 아닙니다.",
    }


def record_suspicion(
    conn: Any,
    elder_id: int,
    source: str,
    detection: dict[str, Any],
    *,
    config: FallConfig | None = None,
) -> dict[str, Any]:
    cfg = config or FallConfig.from_env()
    if detection.get("status") != "suspected" or not detection.get("fall_suspected"):
        return {"created": False, "duplicate": False, "fall_event": None, "detection": detection}
    if not has_consent(conn, elder_id, "gait"):
        detection = {**detection, "status": "hold", "fall_suspected": False, "message": "보행 측정 동의가 없어 낙상 의심 알림을 생성하지 않습니다."}
        return {"created": False, "duplicate": False, "fall_event": None, "detection": detection}
    elder = _elder(conn, elder_id)
    conn.execute("SELECT id FROM elders WHERE id = %s FOR UPDATE", (elder_id,))
    impact_ms = int(detection["impact_time_ms"])
    event_key = f"fall_suspected:{source}:{elder_id}:{impact_ms}"
    existing = conn.execute(
        "SELECT fe.*, e.alias, e.worker_id, e.user_id AS elder_user_id, e.dong FROM fall_events fe "
        "JOIN elders e ON e.id = fe.elder_id WHERE fe.elder_id = %s AND fe.status <> 'resolved' "
        "ORDER BY fe.id DESC LIMIT 1",
        (elder_id,),
    ).fetchone()
    if existing is not None:
        detection = {**detection, "event_key": existing["event_key"]}
        return {"created": False, "duplicate": True, "fall_event": event_public(conn, existing, {"role": "worker", "id": elder["worker_id"]}), "detection": detection}
    if cfg.dedup_cooldown_s > 0:
        recent = conn.execute(
            "SELECT fe.*, e.alias, e.worker_id, e.user_id AS elder_user_id, e.dong FROM fall_events fe "
            "JOIN elders e ON e.id = fe.elder_id WHERE fe.elder_id = %s "
            "AND (fe.event_key = %s OR fe.detected_at > now() - make_interval(secs => %s)) "
            "ORDER BY fe.detected_at DESC, fe.id DESC LIMIT 1",
            (elder_id, event_key, cfg.dedup_cooldown_s),
        ).fetchone()
        if recent is not None:
            detection = {**detection, "event_key": recent["event_key"]}
            return {"created": False, "duplicate": True, "fall_event": event_public(conn, recent, {"role": "worker", "id": elder["worker_id"]}), "detection": detection}
    case_id = cases_service.ensure_case(
        conn, elder_id, "posture", event_key=event_key,
        text="낙상 의심 신호가 감지되었습니다. 본인과 보호자의 확인이 필요합니다.",
    )
    now = now_kst()
    row = conn.execute(
        """
        INSERT INTO fall_events(
            elder_id, case_id, event_key, source, status, detected_at, impact_at, last_detected_at,
            evidence, thresholds, quality
        ) VALUES (%s, %s, %s, %s, 'awaiting_elder', %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            elder_id, case_id, event_key, source, now, _ts(impact_ms), now,
            Jsonb(detection.get("evidence") or {}), Jsonb(detection.get("thresholds") or {}),
            Jsonb(detection.get("quality") or {}),
        ),
    ).fetchone()
    event_id = int(row["id"])
    body = (
        f"{elder['alias']} 님에게 낙상 의심 신호가 감지되었습니다. "
        "낙상 확정이 아니며 본인·보호자 확인이 필요합니다."
    )
    _notify(conn, event_id=event_id, user_id=elder.get("worker_id"), kind="case_escalated",
            title="[긴급] 낙상 의심 신호 · 확인 필요", body=body, case_id=case_id, stage="detected_worker")
    _notify(conn, event_id=event_id, user_id=elder.get("user_id"), kind="checkin_request",
            title="낙상 의심 알림 · 괜찮으세요?", body="낙상 의심 신호가 감지되었습니다. 지금 괜찮으신가요? 아니면 도움이 필요하신가요?",
            case_id=case_id, stage="detected_elder")
    for guardian_id in _guardian_user_ids(conn, elder_id):
        _notify(conn, event_id=event_id, user_id=guardian_id, kind="case_escalated",
                title="[긴급] 낙상 의심 알림", body=body + " 본인 확인 후 보호자 확인을 요청드립니다.",
                case_id=case_id, stage="detected_guardian")
    full_row = _event_row(conn, event_id)
    assert full_row is not None
    detection = {**detection, "event_key": event_key}
    return {"created": True, "duplicate": False, "fall_event": event_public(conn, full_row, {"role": "worker", "id": elder["worker_id"]}), "detection": detection}


def evaluate_and_trigger(
    conn: Any,
    elder_id: int,
    source: str = "slipper",
    *,
    config: FallConfig | None = None,
    now_ms: int | None = None,
    recent_rows: dict[str, Any] | None = None,
) -> dict[str, Any]:
    detection = evaluate_current(conn, elder_id, source, config=config, now_ms=now_ms, recent_rows=recent_rows)
    recorded = record_suspicion(conn, elder_id, source, detection, config=config)
    return {**recorded, "detection": recorded.get("detection", detection)}


def posture_signal(conn: Any, elder_id: int, source: str = "slipper") -> dict[str, Any] | None:
    """Compatibility entry used by analysis.service.check_posture and ingest signals."""
    result = evaluate_and_trigger(conn, elder_id, source)
    event = result.get("fall_event")
    if not result.get("created") or event is None:
        return None
    return {
        "event_key": event["event_key"],
        "text": "낙상 의심 신호가 감지되었습니다. 본인과 보호자의 확인이 필요합니다.",
        "fall_event_id": event["id"],
        "fall_suspected": True,
        "not_diagnosis": True,
    }


def evaluate_and_record_for_posture(conn: Any, elder_id: int, source: str = "slipper") -> dict[str, Any]:
    return evaluate_and_trigger(conn, elder_id, source)


def _update_linked_case(
    conn: Any, case_id: int | None, *, escalate_reason: str | None, escalate: bool, fallback_status: str = "escalated",
) -> None:
    if case_id is None:
        return
    if escalate:
        conn.execute(
            "UPDATE cases SET status = CASE WHEN status = 'consulting' THEN status ELSE %s END, "
            "escalate_reason = CASE WHEN status = 'consulting' THEN escalate_reason ELSE %s END, "
            "escalated_at = CASE WHEN status = 'consulting' THEN escalated_at ELSE COALESCE(escalated_at, now()) END "
            "WHERE id = %s",
            (fallback_status, escalate_reason, case_id),
        )


def elder_respond(conn: Any, user: dict[str, Any], event_id: int, response: str) -> dict[str, Any]:
    if response not in ("ok", "help"):
        raise ApiError("VALIDATION", "응답은 ok 또는 help 여야 합니다", {"field": "response"})
    if user.get("role") not in ("elder", "admin"):
        raise ApiError("FORBIDDEN", "본인 또는 시연 관리자만 응답할 수 있습니다")
    row = conn.execute("SELECT * FROM fall_events WHERE id = %s FOR UPDATE", (event_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "낙상 의심 이벤트를 찾을 수 없습니다")
    check_elder(conn, user, int(row["elder_id"]), log=False)
    if row["status"] == "resolved":
        raise ApiError("CONFLICT", "이미 처리 완료된 이벤트입니다")
    if row.get("elder_response") is not None:
        if row["elder_response"] == response:
            return event_public(conn, _event_row(conn, event_id) or row, user)
        raise ApiError("CONFLICT", "이미 응답한 이벤트입니다")
    if row["status"] != "awaiting_elder":
        raise ApiError("CONFLICT", "현재 상태에서는 본인 응답을 변경할 수 없습니다")
    now = now_kst()
    elder = _elder(conn, int(row["elder_id"]))
    if response == "help":
        conn.execute(
            "UPDATE fall_events SET elder_response = 'help', elder_responded_at = %s, status = 'escalated', "
            "escalated_at = COALESCE(escalated_at, %s), escalation_reason = 'elder_help', last_detected_at = last_detected_at "
            "WHERE id = %s",
            (now, now, event_id),
        )
        _update_linked_case(conn, row.get("case_id"), escalate_reason="needs_help", escalate=True)
        _notify(conn, event_id=event_id, user_id=elder.get("worker_id"), kind="case_escalated",
                title="[긴급] 낙상 의심 · 본인이 도움 요청", body=f"{elder['alias']} 님이 낙상 의심 확인에서 도움이 필요하다고 응답했습니다. 즉시 확인해 주세요.",
                case_id=row.get("case_id"), stage="elder_help_worker")
        for guardian_id in _guardian_user_ids(conn, int(row["elder_id"])):
            _notify(conn, event_id=event_id, user_id=guardian_id, kind="case_escalated",
                    title="[긴급] 낙상 의심 · 도움 요청", body=f"{elder['alias']} 님이 도움이 필요하다고 응답했습니다. 담당 복지사에게 인계되었습니다.",
                    case_id=row.get("case_id"), stage="elder_help_guardian")
    else:
        guardians = _guardian_user_ids(conn, int(row["elder_id"]))
        if guardians:
            conn.execute(
                "UPDATE fall_events SET elder_response = 'ok', elder_responded_at = %s, status = 'awaiting_guardian' WHERE id = %s",
                (now, event_id),
            )
            for guardian_id in guardians:
                _notify(conn, event_id=event_id, user_id=guardian_id, kind="checkin_request",
                        title="낙상 의심 · 보호자 확인 요청", body=f"{elder['alias']} 님이 괜찮다고 응답했습니다. 보호자 확인이 필요합니다.",
                        case_id=row.get("case_id"), stage="elder_ok_guardian")
        else:
            reason = "no_guardian" if not has_consent(conn, int(row["elder_id"]), "guardian_alert") else "no_guardian"
            no_guardian = conn.execute(
                "SELECT 1 FROM guardians WHERE elder_id = %s LIMIT 1", (int(row["elder_id"]),)
            ).fetchone() is None
            reason = "no_guardian" if no_guardian else "no_consent"
            conn.execute(
                "UPDATE fall_events SET elder_response = 'ok', elder_responded_at = %s, status = 'escalated', "
                "escalated_at = COALESCE(escalated_at, %s), escalation_reason = %s WHERE id = %s",
                (now, now, reason, event_id),
            )
            _update_linked_case(conn, row.get("case_id"), escalate_reason=reason, escalate=True)
            _notify(conn, event_id=event_id, user_id=elder.get("worker_id"), kind="case_escalated",
                    title="[긴급] 낙상 의심 · 복지사 확인 필요", body=f"{elder['alias']} 님이 괜찮다고 응답했으나 보호자 확인이 불가해 담당 복지사 확인이 필요합니다.",
                    case_id=row.get("case_id"), stage="no_guardian_worker")
    full = _event_row(conn, event_id)
    assert full is not None
    return event_public(conn, full, user)


def guardian_respond(conn: Any, user: dict[str, Any], event_id: int, response: str) -> dict[str, Any]:
    if response not in ("ok", "help", "no_contact"):
        raise ApiError("VALIDATION", "응답은 ok, help, no_contact 중 하나여야 합니다", {"field": "response"})
    if user.get("role") not in ("guardian", "admin"):
        raise ApiError("FORBIDDEN", "보호자 또는 시연 관리자만 응답할 수 있습니다")
    row = conn.execute("SELECT * FROM fall_events WHERE id = %s FOR UPDATE", (event_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "낙상 의심 이벤트를 찾을 수 없습니다")
    check_elder(conn, user, int(row["elder_id"]), log=False)
    if row["status"] == "resolved":
        raise ApiError("CONFLICT", "이미 처리 완료된 이벤트입니다")
    if row.get("guardian_response") is not None:
        if row["guardian_response"] == response:
            return event_public(conn, _event_row(conn, event_id) or row, user)
        raise ApiError("CONFLICT", "이미 응답한 이벤트입니다")
    if row["status"] != "awaiting_guardian":
        raise ApiError("CONFLICT", "본인 확인 이후에만 보호자 확인을 할 수 있습니다")
    now = now_kst()
    elder = _elder(conn, int(row["elder_id"]))
    reason = {"ok": "guardian_ok", "help": "guardian_help", "no_contact": "no_contact"}[response]
    conn.execute(
        "UPDATE fall_events SET guardian_response = %s, guardian_responded_at = %s, status = 'escalated', "
        "escalated_at = COALESCE(escalated_at, %s), escalation_reason = %s WHERE id = %s",
        (response, now, now, reason, event_id),
    )
    case_reason = {"ok": None, "help": "needs_help", "no_contact": "no_contact"}[response]
    _update_linked_case(conn, row.get("case_id"), escalate_reason=case_reason, escalate=True)
    titles = {
        "ok": ("낙상 의심 · 보호자 확인 완료(괜찮음)", f"{elder['alias']} 님의 보호자가 괜찮다고 확인했습니다. 최종 확인 후 처리 완료해 주세요."),
        "help": ("[긴급] 낙상 의심 · 보호자 도움 필요", f"{elder['alias']} 님의 보호자가 도움이 필요하다고 응답했습니다. 즉시 확인해 주세요."),
        "no_contact": ("[긴급] 낙상 의심 · 보호자 연락 안 됨", f"{elder['alias']} 님의 보호자와 연락이 닿지 않았습니다. 복지사 확인이 필요합니다."),
    }
    title, body = titles[response]
    _notify(conn, event_id=event_id, user_id=elder.get("worker_id"), kind="case_escalated", title=title, body=body,
            case_id=row.get("case_id"), stage=f"guardian_{response}_worker")
    full = _event_row(conn, event_id)
    assert full is not None
    return event_public(conn, full, user)


def resolve_event(conn: Any, user: dict[str, Any], event_id: int, note: str | None = None) -> dict[str, Any]:
    if user.get("role") not in ("worker", "admin"):
        raise ApiError("FORBIDDEN", "복지사 또는 시연 관리자만 처리 완료할 수 있습니다")
    row = conn.execute("SELECT * FROM fall_events WHERE id = %s FOR UPDATE", (event_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "낙상 의심 이벤트를 찾을 수 없습니다")
    check_elder(conn, user, int(row["elder_id"]), log=False)
    if row["status"] == "resolved":
        return event_public(conn, _event_row(conn, event_id) or row, user)
    if isinstance(note, str) and len(note) > 500:
        raise ApiError("VALIDATION", "메모는 500자 이하여야 합니다", {"field": "note"})
    conn.execute(
        "UPDATE fall_events SET status = 'resolved', resolved_at = %s, resolved_by = %s, resolution_note = %s WHERE id = %s",
        (now_kst(), user["id"], note.strip() if isinstance(note, str) and note.strip() else None, event_id),
    )
    full = _event_row(conn, event_id)
    assert full is not None
    return event_public(conn, full, user)


def list_events(conn: Any, user: dict[str, Any], *, active_only: bool = False, elder_id: int | None = None) -> dict[str, Any]:
    query = (
        "SELECT fe.*, e.alias, e.worker_id, e.user_id AS elder_user_id, e.dong "
        "FROM fall_events fe JOIN elders e ON e.id = fe.elder_id JOIN cases c ON c.id = fe.case_id WHERE 1=1"
    )
    params: list[Any] = []
    if user.get("role") == "worker":
        query += " AND c.assignee_id = %s"
        params.append(user["id"])
    if active_only:
        query += " AND fe.status <> 'resolved'"
    if elder_id is not None:
        query += " AND fe.elder_id = %s"
        params.append(elder_id)
    query += " ORDER BY (fe.status <> 'resolved') DESC, fe.detected_at DESC, fe.id DESC LIMIT 100"
    rows = conn.execute(query, tuple(params)).fetchall()
    return {"items": [event_public(conn, row, user) for row in rows], "urgent_count": sum(1 for row in rows if row["status"] != "resolved")}


def get_event(conn: Any, user: dict[str, Any], event_id: int) -> dict[str, Any]:
    row = _event_row(conn, event_id)
    if row is None:
        raise ApiError("NOT_FOUND", "낙상 의심 이벤트를 찾을 수 없습니다")
    check_elder(conn, user, int(row["elder_id"]), log=False)
    return event_public(conn, row, user)


def elder_events(conn: Any, user: dict[str, Any], elder_id: int) -> dict[str, Any]:
    check_elder(conn, user, elder_id, log=False)
    rows = conn.execute(
        "SELECT fe.*, e.alias, e.worker_id, e.user_id AS elder_user_id, e.dong "
        "FROM fall_events fe JOIN elders e ON e.id = fe.elder_id WHERE fe.elder_id = %s "
        "ORDER BY (fe.status <> 'resolved') DESC, fe.detected_at DESC, fe.id DESC LIMIT 20",
        (elder_id,),
    ).fetchall()
    items = [event_public(conn, row, user) for row in rows]
    active = next((item for item in items if item["status"] != "resolved"), None)
    return {"items": items, "active": active, "urgent": bool(active)}


def request_rag_candidates(conn: Any, user: dict[str, Any], event_id: int) -> dict[str, Any]:
    if user.get("role") not in ("worker", "admin"):
        raise ApiError("FORBIDDEN", "복지사 또는 시연 관리자만 추천 후보를 요청할 수 있습니다")
    row = conn.execute("SELECT * FROM fall_events WHERE id = %s FOR UPDATE", (event_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "낙상 의심 이벤트를 찾을 수 없습니다")
    check_elder(conn, user, int(row["elder_id"]), log=False)
    case_id = row.get("case_id")
    if case_id is None:
        raise ApiError("CONFLICT", "연결된 케이스가 없어 추천 후보를 요청할 수 없습니다")
    from app.agent import service as agent_service

    now = now_kst()
    result: dict[str, Any] | None = None
    error: str | None = None
    try:
        with conn.transaction():
            result = agent_service.agent_ask(conn, user, int(case_id), allow_llm=False)
    except Exception as exc:  # RAG failure must never undo fall alerts/state
        error = type(exc).__name__
    if error is None:
        conn.execute(
            "UPDATE fall_events SET rag_status = 'ok', rag_error = NULL, rag_checked_at = %s WHERE id = %s",
            (now, event_id),
        )
    else:
        conn.execute(
            "UPDATE fall_events SET rag_status = 'failed', rag_error = %s, rag_checked_at = %s WHERE id = %s",
            (error, now, event_id),
        )
    full = _event_row(conn, event_id)
    assert full is not None
    return {
        "fall_event": event_public(conn, full, user),
        "rag_status": "ok" if error is None else "failed",
        "error": error,
        "result": result,
        "note": "RAG 후보 생성 성공 여부와 무관하게 낙상 의심 알림과 응답 상태는 이미 저장되어 있습니다. 추천은 진단이 아닙니다.",
    }

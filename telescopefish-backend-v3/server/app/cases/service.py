from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

from app.core.errors import ApiError
from app.core.time import iso, now_kst

TRIGGER_LABELS = {
    "sudden_drop": "걸음이 이틀 연속 크게 줄었음",
    "gradual_decline": "2주 동안 걸음이 조금씩 줄었음",
    "threshold": "돌봄 필요도가 기준보다 높음",
    "posture": "자세 변화와 하중 감소 · 안부 확인 요청",
    "edge_alert": "오래 움직임이 없음",
    "manual": "담당 복지사가 연 케이스",
    "sos": "긴급 도움 요청",
}


def _source_from_key(event_key: str | None) -> str | None:
    if not event_key:
        return None
    for source in ("virtual", "slipper", "replay"):
        if event_key.startswith(f"{source}:"):
            return source
    return None


def ensure_case(
    conn: Any,
    elder_id: int,
    trigger: str,
    score_id: int | None = None,
    event_key: str | None = None,
    text: str | None = None,
) -> int | None:
    """Create or return the single open case for an elder and record the reason event."""
    if trigger not in TRIGGER_LABELS:
        raise ApiError("VALIDATION", "케이스 사유가 올바르지 않습니다", {"field": "trigger"})
    elder = conn.execute(
        "SELECT id, worker_id, is_demo FROM elders WHERE id = %s", (elder_id,)
    ).fetchone()
    if elder is None:
        raise ApiError("NOT_FOUND", "대상자를 찾을 수 없습니다")

    if event_key:
        existing_event = conn.execute(
            "SELECT case_id FROM case_events WHERE elder_id = %s AND event_key = %s",
            (elder_id, event_key),
        ).fetchone()
        if existing_event is not None:
            return int(existing_event["case_id"])

    now = now_kst()
    key = event_key or f"{trigger}:{elder_id}:{int(now.timestamp())}"
    reason = {
        "trigger": trigger,
        "at": iso(now),
        "key": key,
        "text": (text or TRIGGER_LABELS.get(trigger) or trigger)[:300],
    }
    open_case = conn.execute(
        "SELECT id, reasons FROM cases WHERE elder_id = %s AND status <> 'closed' "
        "ORDER BY opened_at DESC, id DESC LIMIT 1 FOR UPDATE",
        (elder_id,),
    ).fetchone()
    if open_case is not None:
        case_id = int(open_case["id"])
        reasons = list(open_case["reasons"] or [])
        if not any(isinstance(r, dict) and r.get("key") == key for r in reasons):
            reasons.append(reason)
            conn.execute(
                "UPDATE cases SET reasons = %s WHERE id = %s",
                (Jsonb(reasons), case_id),
            )
    else:
        row = conn.execute(
            """
            INSERT INTO cases(elder_id, trigger, score_id, status, assignee_id, opened_at, reasons, facts)
            VALUES (%s, %s, %s, 'candidate', %s, %s, %s,
                    '{"ltc_grade":"unknown","lives_alone":"unknown","low_income":"unknown"}'::jsonb)
            RETURNING id
            """,
            (elder_id, trigger, score_id, elder["worker_id"], now, Jsonb([reason])),
        ).fetchone()
        case_id = int(row["id"])

    conn.execute(
        """
        INSERT INTO case_events(case_id, elder_id, source, event_key, trigger, text, occurred_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (elder_id, event_key) DO NOTHING
        """,
        (
            case_id,
            elder_id,
            _source_from_key(event_key),
            key,
            trigger,
            reason["text"],
            now,
        ),
    )
    return case_id


def cancel_pending_checkins(conn: Any, elder_id: int) -> int:
    rows = conn.execute(
        "UPDATE checkins SET result = 'cancelled', answered_at = COALESCE(answered_at, now()) "
        "WHERE elder_id = %s AND result IS NULL RETURNING id",
        (elder_id,),
    ).fetchall()
    return len(rows)

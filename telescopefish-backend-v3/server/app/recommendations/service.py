from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.access import check_elder
from app.core.consent import has_consent
from app.core.errors import ApiError
from app.core.time import iso, now_kst
from app.elders import service as elders_service

REVIEW_ACTIONS = {"approved", "held", "rejected"}
REQUEST_STAGES = ("help_requested", "application_in_progress", "institution_confirmed", "service_started")
NEXT_STAGE = {
    "help_requested": "application_in_progress",
    "application_in_progress": "institution_confirmed",
    "institution_confirmed": "service_started",
}
STAGE_TIMESTAMP = {
    "help_requested": "help_requested_at",
    "application_in_progress": "application_started_at",
    "institution_confirmed": "institution_confirmed_at",
    "service_started": "service_started_at",
}


def _require_worker(user: dict[str, Any]) -> None:
    if user.get("role") != "worker":
        raise ApiError("FORBIDDEN", "이 역할에서는 사용할 수 없습니다")


def _require_guardian(user: dict[str, Any]) -> None:
    if user.get("role") != "guardian":
        raise ApiError("FORBIDDEN", "이 역할에서는 사용할 수 없습니다")


def _latest_retrieval_hits(conn: Any, run_id: int) -> list[dict[str, Any]]:
    row = conn.execute(
        "SELECT hits FROM rag_retrievals WHERE agent_run_id = %s ORDER BY retrieved_at DESC, id DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    hits = row["hits"] if row and isinstance(row["hits"], list) else []
    return hits


def _confidence(conn: Any, elder_id: int, classification: dict[str, Any]) -> dict[str, Any]:
    signals = classification.get("signals") or []
    missing = [
        signal.get("key") for signal in signals
        if isinstance(signal, dict) and (signal.get("before") is None or signal.get("after") is None)
    ]
    try:
        collection = elders_service.collection_status(conn, elder_id)
        source = elders_service.selected_source(conn, elder_id)
    except Exception:
        collection, source = None, None
    blocked = classification.get("blocked")
    if blocked:
        level = "low"
    elif collection not in ("ok", "virtual") or missing:
        level = "medium"
    else:
        level = "high"
    return {
        "level": level,
        "format_version": "confidence-v1",
        "collection_status": collection,
        "source": source,
        "blocked": blocked,
        "signal_count": len(signals),
        "missing_signals": missing,
    }


def _quotes_for_snapshot(rec: dict[str, Any], hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    quotes = rec.get("quotes")
    if isinstance(quotes, list):
        cleaned = []
        for item in quotes:
            if not isinstance(item, dict):
                continue
            text = item.get("quote")
            if isinstance(text, str) and text.strip() and len(text) <= 200:
                cleaned.append(item)
            if len(cleaned) >= 3:
                break
        if cleaned:
            return cleaned
    service_id = rec.get("service_id")
    place_id = rec.get("place_id")
    out = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        if service_id is not None and hit.get("service_id") != service_id:
            continue
        if place_id is not None and hit.get("place_id") != place_id:
            continue
        content = hit.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        quote = {
            "quote": content[:200],
            "chunk_id": hit.get("chunk_id"),
            "document_id": hit.get("document_id"),
            "section": hit.get("section"),
            "source": hit.get("source"),
            "service_id": hit.get("service_id"),
            "place_id": hit.get("place_id"),
            "fetched_at": hit.get("fetched_at"),
        }
        if all(item["quote"] != quote["quote"] for item in out):
            out.append(quote)
        if len(out) >= 3:
            break
    return out


def _quotes_from_row(row: dict[str, Any]) -> list[dict[str, Any]]:
    snapshot = row.get("snapshot") if isinstance(row.get("snapshot"), dict) else {}
    if isinstance(snapshot.get("quotes"), list) and snapshot.get("quotes"):
        return _quotes_for_snapshot({"quotes": snapshot["quotes"],
                                     "service_id": row.get("service_id"),
                                     "place_id": row.get("place_id")}, row.get("evidence") or [])
    return _quotes_for_snapshot(
        {"service_id": row.get("service_id"), "place_id": row.get("place_id")},
        row.get("evidence") or [],
    )


def _evidence_for(rec: dict[str, Any], hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if rec.get("kind") == "service":
        service_id = rec.get("service_id")
        if service_id is None:
            return []
        # Strictly keep only retrieved chunks belonging to this service.
        return [hit for hit in hits if isinstance(hit, dict) and hit.get("service_id") == service_id]
    cited = rec.get("cited_from") or {}
    return [
        {
            "kind": "place",
            "place_id": rec.get("place_id"),
            "name": rec.get("name"),
            "source": rec.get("source"),
            "extra": rec.get("extra") or {},
            "fetched_at": cited.get("fetched_at"),
        }
    ]


def sync_run_items(conn: Any, run_id: int, *, new_revision: bool = False) -> dict[str, Any]:
    run = conn.execute(
        "SELECT ar.*, c.elder_id FROM agent_runs ar JOIN cases c ON c.id = ar.case_id WHERE ar.id = %s",
        (run_id,),
    ).fetchone()
    if run is None:
        raise ApiError("NOT_FOUND", "추천 실행을 찾을 수 없습니다")
    existing = conn.execute(
        "SELECT recommendation_revision FROM recommendation_items WHERE agent_run_id = %s "
        "ORDER BY recommendation_revision DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    if existing is not None and not new_revision:
        conn.execute(
            "UPDATE agent_runs SET recommendation_current_revision = %s "
            "WHERE id = %s AND recommendation_current_revision <> %s",
            (existing["recommendation_revision"], run_id, existing["recommendation_revision"]),
        )
        return {"agent_run_id": run_id, "recommendation_revision": existing["recommendation_revision"], "created": 0}
    revision = (existing["recommendation_revision"] + 1) if existing is not None else 1

    classification = run.get("classification") or {}
    hits = _latest_retrieval_hits(conn, run_id)
    confidence = _confidence(conn, run["elder_id"], classification)
    activity_changes = {
        "signals": classification.get("signals") or [],
        "label": classification.get("label"),
        "direction": classification.get("direction"),
        "measured": classification.get("measured"),
        "safety": bool(classification.get("safety")),
    }
    necessity = {
        "blocked": classification.get("blocked"),
        "type": classification.get("type"),
        "measured": classification.get("measured"),
        "label": classification.get("label"),
        "direction": classification.get("direction"),
        "safety": bool(classification.get("safety")),
        "agrees": classification.get("agrees"),
        "facts": run.get("facts") or {},
        "rules_version": classification.get("rules_version"),
    }
    version = f"{classification.get('rules_version') or 'unknown'}:{str(run.get('input_hash') or '')[:16]}:r{revision}"
    generated_at = now_kst() if new_revision or existing is not None else run.get("created_at") or now_kst()
    created = 0
    for rec in run.get("recommendations") or []:
        if not isinstance(rec, dict):
            continue
        kind = rec.get("kind")
        source = rec.get("source")
        service_id = rec.get("service_id")
        place_id = rec.get("place_id")
        if kind == "service" and (not service_id or place_id is not None):
            continue
        if kind == "place" and (not place_id or service_id is not None):
            continue
        if kind not in ("service", "place") or not rec.get("name"):
            continue
        if source not in ("central", "local", "provider", "facility", "meal"):
            continue
        group_name = rec.get("group") if rec.get("group") in ("first", "check", "excluded") else "first"
        cited_from = rec.get("cited_from") or {"tool": "unknown", "fetched_at": None}
        quotes = _quotes_for_snapshot(rec, hits)
        item_confidence = dict(confidence)
        if kind == "service" and not quotes:
            item_confidence.update({"level": "low", "evidence_missing": True})
        item_id = conn.execute(
            """
            INSERT INTO recommendation_items(
                agent_run_id, case_id, elder_id, recommendation_revision, kind, source,
                service_id, place_id, name, reason, summary, group_name, group_reason,
                eligibility, apply, contact, link, usage, facility_group, subtype, distance_m,
                extra_snapshot, cited_from, evidence, data_confidence, activity_changes,
                necessity, recommendation_version, snapshot, generated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s
            ) ON CONFLICT DO NOTHING RETURNING id
            """,
            (
                run_id, run["case_id"], run["elder_id"], revision, kind, source,
                service_id, place_id, rec.get("name"), rec.get("reason"), rec.get("summary"),
                group_name, rec.get("group_reason"), Jsonb(rec.get("eligibility")) if rec.get("eligibility") is not None else None,
                rec.get("apply"), rec.get("contact"), rec.get("link"), rec.get("usage"),
                rec.get("facility_group"), rec.get("subtype"), rec.get("distance_m"),
                Jsonb(rec.get("extra") or {}), Jsonb(cited_from), Jsonb(_evidence_for(rec, hits)),
                Jsonb(item_confidence), Jsonb(activity_changes), Jsonb(necessity), version,
                Jsonb({**rec, "quotes": quotes}), generated_at,
            ),
        ).fetchone()
        if item_id is not None:
            created += 1
    conn.execute(
        "UPDATE agent_runs SET recommendation_current_revision = %s WHERE id = %s",
        (revision, run_id),
    )
    return {"agent_run_id": run_id, "recommendation_revision": revision, "created": created}


def _latest_review(conn: Any, item_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM recommendation_review_events WHERE recommendation_item_id = %s "
        "ORDER BY reviewed_at DESC, id DESC LIMIT 1",
        (item_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "action": row["action"],
        "reviewer_id": row["reviewer_id"],
        "reviewed_at": iso(row["reviewed_at"]),
        "reason": row["reason"],
        "guardian_message": row["guardian_message"],
    }


def _serialize_request(conn: Any, row: dict[str, Any], *, include_history: bool = False) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "recommendation_item_id": row["recommendation_item_id"],
        "case_id": row["case_id"],
        "elder_id": row["elder_id"],
        "guardian_user_id": row["guardian_user_id"],
        "status": row["status"],
        "help_requested_at": iso(row["help_requested_at"]),
        "application_started_at": iso(row["application_started_at"]),
        "institution_confirmed_at": iso(row["institution_confirmed_at"]),
        "service_started_at": iso(row["service_started_at"]),
        "note": row["note"],
        "created_at": iso(row["created_at"]),
    }
    if include_history:
        events = conn.execute(
            "SELECT * FROM guardian_service_request_events WHERE request_id = %s ORDER BY occurred_at, id",
            (row["id"],),
        ).fetchall()
        data["history"] = [
            {
                "id": event["id"],
                "status": event["status"],
                "actor_user_id": event["actor_user_id"],
                "note": event["note"],
                "occurred_at": iso(event["occurred_at"]),
            }
            for event in events
        ]
    return data


def _request_for_item(conn: Any, item_id: int, *, include_history: bool = False) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM guardian_service_requests WHERE recommendation_item_id = %s",
        (item_id,),
    ).fetchone()
    return _serialize_request(conn, row, include_history=include_history) if row else None


def _serialize_worker_item(conn: Any, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "agent_run_id": row["agent_run_id"],
        "case_id": row["case_id"],
        "elder_id": row["elder_id"],
        "recommendation_revision": row["recommendation_revision"],
        "recommendation_version": row["recommendation_version"],
        "generated_at": iso(row["generated_at"]),
        "kind": row["kind"],
        "source": row["source"],
        "service_id": row["service_id"],
        "place_id": row["place_id"],
        "name": row["name"],
        "reason": row["reason"],
        "summary": row["summary"],
        "group": row["group_name"],
        "group_reason": row["group_reason"],
        "eligibility": row["eligibility"],
        "apply": row["apply"],
        "contact": row["contact"],
        "link": row["link"],
        "usage": row["usage"],
        "facility_group": row["facility_group"],
        "subtype": row["subtype"],
        "distance_m": row["distance_m"],
        "extra": row["extra_snapshot"],
        "cited_from": row["cited_from"],
        "evidence": row["evidence"],
        "quotes": _quotes_from_row(row),
        "data_confidence": row["data_confidence"],
        "activity_changes": row["activity_changes"],
        "necessity": row["necessity"],
        "review_status": row["review_status"],
        "review": _latest_review(conn, row["id"]),
        "request": _request_for_item(conn, row["id"]),
    }


def _serialize_guardian_item(conn: Any, row: dict[str, Any]) -> dict[str, Any]:
    review = _latest_review(conn, row["id"])
    return {
        "id": row["id"],
        "recommendation_version": row["recommendation_version"],
        "generated_at": iso(row["generated_at"]),
        "kind": row["kind"],
        "source": row["source"],
        "service_id": row["service_id"],
        "place_id": row["place_id"],
        "name": row["name"],
        "summary": row["summary"],
        "eligibility": row["eligibility"],
        "apply": row["apply"],
        "contact": row["contact"],
        "link": row["link"],
        "facility_group": row["facility_group"],
        "subtype": row["subtype"],
        "distance_m": row["distance_m"],
        "extra": row["extra_snapshot"],
        "cited_from": row["cited_from"],
        "quotes": _quotes_from_row(row),
        "guardian_message": review["guardian_message"] if review else None,
        "reviewed_at": review["reviewed_at"] if review else None,
        "request": _request_for_item(conn, row["id"]),
    }


def list_case_recommendations(conn: Any, user: dict[str, Any], case_id: int) -> dict[str, Any]:
    _require_worker(user)
    case = conn.execute("SELECT * FROM cases WHERE id = %s", (case_id,)).fetchone()
    if case is None:
        raise ApiError("NOT_FOUND", "케이스를 찾을 수 없습니다")
    check_elder(conn, user, case["elder_id"], log=False)
    run = conn.execute(
        "SELECT id, recommendation_current_revision FROM agent_runs "
        "WHERE case_id = %s ORDER BY created_at DESC, id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if run is None:
        return {"case_id": case_id, "agent_run_id": None, "recommendation_revision": None, "items": []}
    revision = run["recommendation_current_revision"]
    if not revision:
        return {"case_id": case_id, "agent_run_id": run["id"], "recommendation_revision": None, "items": []}
    items = conn.execute(
        "SELECT * FROM recommendation_items WHERE agent_run_id = %s AND recommendation_revision = %s ORDER BY id",
        (run["id"], revision),
    ).fetchall()
    return {
        "case_id": case_id,
        "agent_run_id": run["id"],
        "recommendation_revision": revision,
        "items": [_serialize_worker_item(conn, row) for row in items],
    }


def get_recommendation_item(conn: Any, user: dict[str, Any], item_id: int) -> dict[str, Any]:
    _require_worker(user)
    row = conn.execute("SELECT * FROM recommendation_items WHERE id = %s", (item_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "추천 항목을 찾을 수 없습니다")
    check_elder(conn, user, row["elder_id"], log=False)
    return _serialize_worker_item(conn, row)


def review_item(
    conn: Any,
    user: dict[str, Any],
    item_id: int,
    action: str,
    reason: str,
    guardian_message: str | None = None,
) -> dict[str, Any]:
    _require_worker(user)
    if action not in REVIEW_ACTIONS:
        raise ApiError("VALIDATION", "검토 결정이 올바르지 않습니다", {"field": "action"})
    reason = (reason or "").strip()
    if not reason:
        raise ApiError("VALIDATION", "판단 사유를 입력해 주세요", {"field": "reason"})
    if len(reason) > 1000:
        raise ApiError("VALIDATION", "판단 사유는 1000자까지 입력할 수 있습니다", {"field": "reason"})
    message = (guardian_message or "").strip() or None
    if action == "approved" and not message:
        raise ApiError("VALIDATION", "보호자에게 전달할 안내 내용을 입력해 주세요", {"field": "guardian_message"})
    if message is not None and len(message) > 1000:
        raise ApiError("VALIDATION", "안내 내용은 1000자까지 입력할 수 있습니다", {"field": "guardian_message"})

    row = conn.execute("SELECT * FROM recommendation_items WHERE id = %s FOR UPDATE", (item_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "추천 항목을 찾을 수 없습니다")
    check_elder(conn, user, row["elder_id"], log=False)
    if action == "approved":
        if row["group_name"] == "excluded":
            raise ApiError("CONFLICT", "추천 대상에서 제외된 서비스는 승인할 수 없습니다")
        confidence = row.get("data_confidence") if isinstance(row.get("data_confidence"), dict) else {}
        if confidence.get("level") != "high":
            raise ApiError("CONFLICT", "데이터 신뢰도가 충분한 추천만 승인할 수 있습니다")
        if row.get("kind") == "service" and not _quotes_from_row(row):
            raise ApiError("CONFLICT", "공공데이터 원문 인용이 없는 추천은 승인할 수 없습니다")
    conn.execute(
        "INSERT INTO recommendation_review_events(recommendation_item_id, action, reviewer_id, reviewed_at, reason, guardian_message) "
        "VALUES (%s, %s, %s, now(), %s, %s)",
        (item_id, action, user["id"], reason, message),
    )
    updated = conn.execute("SELECT * FROM recommendation_items WHERE id = %s", (item_id,)).fetchone()
    return _serialize_worker_item(conn, updated)


def _guardian_elder_ids(conn: Any, user: dict[str, Any]) -> list[int]:
    rows = conn.execute(
        "SELECT e.id FROM elders e JOIN guardians g ON g.elder_id = e.id "
        "WHERE g.user_id = %s ORDER BY e.id",
        (user["id"],),
    ).fetchall()
    return [row["id"] for row in rows if has_consent(conn, row["id"], "guardian_alert")]


def _current_item_ids(conn: Any, elder_id: int) -> set[int]:
    run = conn.execute(
        "SELECT ar.id, ar.recommendation_current_revision AS revision "
        "FROM agent_runs ar JOIN cases c ON c.id = ar.case_id "
        "WHERE c.elder_id = %s ORDER BY ar.created_at DESC, ar.id DESC LIMIT 1",
        (elder_id,),
    ).fetchone()
    if run is None or not run["revision"]:
        return set()
    rows = conn.execute(
        "SELECT id FROM recommendation_items WHERE agent_run_id = %s AND recommendation_revision = %s",
        (run["id"], run["revision"]),
    ).fetchall()
    return {row["id"] for row in rows}


def _is_current_item(conn: Any, item: dict[str, Any]) -> bool:
    run = conn.execute(
        "SELECT ar.id, ar.recommendation_current_revision AS revision "
        "FROM agent_runs ar JOIN cases c ON c.id = ar.case_id "
        "WHERE c.elder_id = %s ORDER BY ar.created_at DESC, ar.id DESC LIMIT 1",
        (item["elder_id"],),
    ).fetchone()
    return (
        run is not None
        and run["id"] == item["agent_run_id"]
        and run["revision"] == item["recommendation_revision"]
    )


def _guardian_check_item(conn: Any, user: dict[str, Any], item_id: int) -> dict[str, Any]:
    _require_guardian(user)
    row = conn.execute("SELECT * FROM recommendation_items WHERE id = %s", (item_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "추천 항목을 찾을 수 없습니다")
    elder_ids = _guardian_elder_ids(conn, user)
    if row["elder_id"] not in elder_ids:
        raise ApiError("FORBIDDEN", "이 추천을 조회할 권한이 없습니다")
    review = _latest_review(conn, item_id)
    if row["review_status"] != "approved" or review is None or review["action"] != "approved":
        raise ApiError("FORBIDDEN", "담당 복지사가 승인한 추천만 조회할 수 있습니다")
    if item_id not in _current_item_ids(conn, row["elder_id"]):
        raise ApiError("FORBIDDEN", "현재 추천 결과에 포함된 승인 서비스만 조회할 수 있습니다")
    return row


def list_me_recommendations(conn: Any, user: dict[str, Any]) -> dict[str, Any]:
    _require_guardian(user)
    items: list[dict[str, Any]] = []
    for elder_id in _guardian_elder_ids(conn, user):
        current_ids = _current_item_ids(conn, elder_id)
        if not current_ids:
            continue
        rows = conn.execute(
            "SELECT * FROM recommendation_items WHERE elder_id = %s AND review_status = 'approved' "
            "AND id = ANY(%s) ORDER BY generated_at DESC, id DESC",
            (elder_id, list(current_ids)),
        ).fetchall()
        for row in rows:
            review = _latest_review(conn, row["id"])
            if review is not None and review["action"] == "approved":
                items.append(_serialize_guardian_item(conn, row))
    items.sort(key=lambda item: (item["generated_at"], item["id"]), reverse=True)
    return {"items": items}


def get_me_recommendation(conn: Any, user: dict[str, Any], item_id: int) -> dict[str, Any]:
    row = _guardian_check_item(conn, user, item_id)
    return _serialize_guardian_item(conn, row)


def request_service_help(conn: Any, user: dict[str, Any], item_id: int) -> dict[str, Any]:
    row = _guardian_check_item(conn, user, item_id)
    existing = conn.execute(
        "SELECT id FROM guardian_service_requests WHERE recommendation_item_id = %s",
        (item_id,),
    ).fetchone()
    if existing is not None:
        raise ApiError("CONFLICT", "이미 신청 도움 요청을 보냈습니다")
    duplicate_link = conn.execute(
        "SELECT 1 FROM service_links sl JOIN cases c ON c.id = sl.case_id "
        "WHERE c.elder_id = %s AND (sl.requested_at IS NOT NULL OR sl.status IN ('applied', 'linked')) "
        "AND ((%s = 'service' AND sl.source = %s AND sl.service_id = %s) "
        "OR (%s = 'place' AND sl.place_id = %s)) LIMIT 1",
        (
            row["elder_id"],
            row["kind"], row["source"], row["service_id"],
            row["kind"], row["place_id"],
        ),
    ).fetchone()
    if duplicate_link is not None:
        raise ApiError("CONFLICT", "이미 상담 연계로 신청 요청된 서비스입니다")
    try:
        request_row = conn.execute(
            "INSERT INTO guardian_service_requests("
            "recommendation_item_id, case_id, elder_id, guardian_user_id, status"
            ") VALUES (%s, %s, %s, %s, 'help_requested') RETURNING *",
            (item_id, row["case_id"], row["elder_id"], user["id"]),
        ).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise ApiError("CONFLICT", "이미 신청 도움 요청을 보냈습니다") from exc
    except psycopg.errors.CheckViolation as exc:
        raise ApiError("FORBIDDEN", "승인된 추천만 신청할 수 있습니다") from exc
    return _serialize_request(conn, request_row)


def get_service_request(conn: Any, user: dict[str, Any], request_id: int) -> dict[str, Any]:
    _require_worker(user)
    row = conn.execute("SELECT * FROM guardian_service_requests WHERE id = %s", (request_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "신청 요청을 찾을 수 없습니다")
    check_elder(conn, user, row["elder_id"], log=False)
    return _serialize_request(conn, row, include_history=True)


def advance_service_request(
    conn: Any,
    user: dict[str, Any],
    request_id: int,
    new_status: str,
    note: str | None = None,
) -> dict[str, Any]:
    _require_worker(user)
    if new_status not in REQUEST_STAGES:
        raise ApiError("VALIDATION", "진행 상태가 올바르지 않습니다", {"field": "status"})
    row = conn.execute("SELECT * FROM guardian_service_requests WHERE id = %s FOR UPDATE", (request_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "신청 요청을 찾을 수 없습니다")
    check_elder(conn, user, row["elder_id"], log=False)
    item = conn.execute("SELECT * FROM recommendation_items WHERE id = %s", (row["recommendation_item_id"],)).fetchone()
    review = _latest_review(conn, row["recommendation_item_id"])
    if item is None or item["review_status"] != "approved" or review is None or review["action"] != "approved":
        raise ApiError("CONFLICT", "승인되지 않은 추천은 진행할 수 없습니다")
    if item["group_name"] == "excluded":
        raise ApiError("CONFLICT", "추천 대상에서 제외된 서비스는 진행할 수 없습니다")
    confidence = item.get("data_confidence") if isinstance(item.get("data_confidence"), dict) else {}
    if confidence.get("level") != "high":
        raise ApiError("CONFLICT", "데이터 신뢰도가 충분한 추천만 진행할 수 있습니다")
    if not _is_current_item(conn, item):
        raise ApiError("CONFLICT", "현재 추천 결과에 포함된 승인 서비스만 진행할 수 있습니다")
    if NEXT_STAGE.get(row["status"]) != new_status:
        raise ApiError("CONFLICT", "허용되지 않은 진행 상태 전이입니다")
    timestamp_column = STAGE_TIMESTAMP[new_status]
    conn.execute("SELECT set_config('app.actor_user_id', %s, true)", (str(user["id"]),))
    updated = conn.execute(
        f"UPDATE guardian_service_requests SET status = %s, {timestamp_column} = now(), note = %s "
        f"WHERE id = %s RETURNING *",
        (new_status, note, request_id),
    ).fetchone()
    return _serialize_request(conn, updated, include_history=True)

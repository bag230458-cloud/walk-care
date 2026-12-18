from __future__ import annotations

import base64
import json
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.access import check_elder
from app.core.consent import has_consent
from app.core.errors import ApiError
from app.core.time import iso, now_kst

STALE_AFTER = timedelta(minutes=10)
SLIPPER_ONLINE_WITHIN = timedelta(seconds=10)
_PACKAGE_ROOT = Path(__file__).resolve().parents[3]


def _scalar(conn: Any, query: str, params: tuple = ()) -> Any:
    row = conn.execute(query, params).fetchone()
    if row is None:
        return None
    return next(iter(row.values()))


def selected_source(conn: Any, elder_id: int) -> str | None:
    """Choose one source for the elder following the database design section 7 order."""
    running_replay = _scalar(
        conn,
        "SELECT EXISTS(SELECT 1 FROM demo_runs "
        "WHERE elder_id = %s AND kind = 'replay' AND status = 'running') AS ok",
        (elder_id,),
    )
    if running_replay:
        return "replay"

    has_slipper = _scalar(
        conn,
        """
        SELECT (
            EXISTS(SELECT 1 FROM devices WHERE elder_id = %s)
            OR EXISTS(SELECT 1 FROM step_cycles WHERE elder_id = %s AND source = 'slipper')
            OR EXISTS(SELECT 1 FROM minute_stats WHERE elder_id = %s AND source = 'slipper')
            OR EXISTS(SELECT 1 FROM daily_metrics WHERE elder_id = %s AND source = 'slipper')
            OR EXISTS(SELECT 1 FROM baselines WHERE elder_id = %s AND source = 'slipper')
            OR EXISTS(SELECT 1 FROM care_scores WHERE elder_id = %s AND source = 'slipper')
        ) AS ok
        """,
        (elder_id,) * 6,
    )
    if has_slipper:
        return "slipper"

    has_replay = _scalar(
        conn,
        """
        SELECT (
            EXISTS(SELECT 1 FROM demo_runs WHERE elder_id = %s AND kind = 'replay')
            OR EXISTS(SELECT 1 FROM step_cycles WHERE elder_id = %s AND source = 'replay')
            OR EXISTS(SELECT 1 FROM minute_stats WHERE elder_id = %s AND source = 'replay')
            OR EXISTS(SELECT 1 FROM daily_metrics WHERE elder_id = %s AND source = 'replay')
            OR EXISTS(SELECT 1 FROM baselines WHERE elder_id = %s AND source = 'replay')
            OR EXISTS(SELECT 1 FROM care_scores WHERE elder_id = %s AND source = 'replay')
        ) AS ok
        """,
        (elder_id,) * 6,
    )
    if has_replay:
        return "replay"

    is_demo = _scalar(conn, "SELECT is_demo FROM elders WHERE id = %s", (elder_id,))
    if is_demo is True:
        return "virtual"
    return None


def _slipper_last_received(conn: Any, elder_id: int) -> Any:
    row = conn.execute(
        """
        SELECT GREATEST(
            (SELECT max(d.last_seen_at) FROM devices d WHERE d.elder_id = %s),
            (SELECT max(r.accepted_at) FROM ingest_receipts r
             JOIN devices d ON d.device_id = r.device_id WHERE d.elder_id = %s),
            (SELECT max(b.received_at) FROM gait_batches b
             JOIN devices d ON d.device_id = b.device_id WHERE d.elder_id = %s)
        ) AS last_at
        """,
        (elder_id, elder_id, elder_id),
    ).fetchone()
    return row["last_at"] if row else None


def _replay_last_received(conn: Any, elder_id: int) -> Any:
    row = conn.execute(
        "SELECT max(COALESCE(stopped_at, started_at)) AS last_at "
        "FROM demo_runs WHERE elder_id = %s AND kind = 'replay'",
        (elder_id,),
    ).fetchone()
    running = conn.execute(
        "SELECT started_at FROM demo_runs "
        "WHERE elder_id = %s AND kind = 'replay' AND status = 'running' "
        "ORDER BY started_at DESC LIMIT 1",
        (elder_id,),
    ).fetchone()
    candidates = [value for value in (row["last_at"] if row else None, running["started_at"] if running else None) if value]
    return max(candidates) if candidates else None


def _collection_snapshot_for_source(conn: Any, elder_id: int, source: str | None) -> dict[str, Any]:
    if not has_consent(conn, elder_id, "gait"):
        last_at = _slipper_last_received(conn, elder_id) or _replay_last_received(conn, elder_id)
        return {"status": "withdrawn", "last_received_at": last_at}

    if source is None:
        return {"status": "none", "last_received_at": None}
    if source == "virtual":
        return {"status": "virtual", "last_received_at": None}

    if source == "slipper":
        last_at = _slipper_last_received(conn, elder_id)
        if last_at is None:
            return {"status": "none", "last_received_at": None}
        fresh = (now_kst() - last_at) < STALE_AFTER
        return {"status": "ok" if fresh else "stale", "last_received_at": last_at}

    running = conn.execute(
        "SELECT started_at FROM demo_runs "
        "WHERE elder_id = %s AND kind = 'replay' AND status = 'running' "
        "ORDER BY started_at DESC LIMIT 1",
        (elder_id,),
    ).fetchone()
    if running is not None:
        return {"status": "ok", "last_received_at": running["started_at"]}
    last_at = _replay_last_received(conn, elder_id)
    if last_at is None:
        return {"status": "none", "last_received_at": None}
    fresh = (now_kst() - last_at) < STALE_AFTER
    return {"status": "ok" if fresh else "stale", "last_received_at": last_at}


def collection_status(conn: Any, elder_id: int) -> str:
    source = selected_source(conn, elder_id)
    return _collection_snapshot_for_source(conn, elder_id, source)["status"]


def _score_map(conn: Any, elder_ids: list[int]) -> dict[tuple[int, str], dict[str, Any]]:
    if not elder_ids:
        return {}
    rows = conn.execute(
        """
        SELECT DISTINCT ON (elder_id, source)
               elder_id, source, score, level, trend, computed_at
        FROM care_scores
        WHERE elder_id = ANY(%s)
        ORDER BY elder_id, source, computed_at DESC, id DESC
        """,
        (elder_ids,),
    ).fetchall()
    return {(row["elder_id"], row["source"]): row for row in rows}


def _open_case_map(conn: Any, elder_ids: list[int]) -> dict[int, int]:
    if not elder_ids:
        return {}
    rows = conn.execute(
        """
        SELECT DISTINCT ON (elder_id) elder_id, id
        FROM cases
        WHERE elder_id = ANY(%s) AND status <> 'closed'
        ORDER BY elder_id, opened_at DESC, id DESC
        """,
        (elder_ids,),
    ).fetchall()
    return {row["elder_id"]: row["id"] for row in rows}


def _reports_maps(conn: Any, elder_ids: list[int]) -> tuple[dict[int, dict], dict[int, dict]]:
    if not elder_ids:
        return {}, {}
    today_rows = conn.execute(
        """
        SELECT DISTINCT ON (elder_id) elder_id, kind, created_at
        FROM elder_reports
        WHERE elder_id = ANY(%s)
          AND (created_at AT TIME ZONE 'Asia/Seoul')::date = (now() AT TIME ZONE 'Asia/Seoul')::date
        ORDER BY elder_id, created_at DESC, id DESC
        """,
        (elder_ids,),
    ).fetchall()
    sos_rows = conn.execute(
        """
        SELECT DISTINCT ON (elder_id)
               elder_id, id, created_at, case_id,
               ((created_at AT TIME ZONE 'Asia/Seoul')::date = (now() AT TIME ZONE 'Asia/Seoul')::date) AS is_today
        FROM elder_reports
        WHERE elder_id = ANY(%s) AND kind = 'sos'
        ORDER BY elder_id, created_at DESC, id DESC
        """,
        (elder_ids,),
    ).fetchall()

    case_ids = [row["case_id"] for row in sos_rows if row["case_id"] is not None]
    statuses: dict[int, str] = {}
    if case_ids:
        for row in conn.execute("SELECT id, status FROM cases WHERE id = ANY(%s)", (case_ids,)).fetchall():
            statuses[row["id"]] = row["status"]

    sos_map: dict[int, dict[str, Any]] = {}
    for row in sos_rows:
        case_status = statuses.get(row["case_id"]) if row["case_id"] is not None else None
        seen = case_status in ("consulting", "closed")
        if seen and not row["is_today"]:
            continue
        sos_map[row["elder_id"]] = {"created_at": iso(row["created_at"]), "seen": seen}

    today_by_elder = {row["elder_id"]: row for row in today_rows}
    last_report_map: dict[int, dict[str, Any]] = {}
    for elder_id in elder_ids:
        if elder_id in today_by_elder:
            row = today_by_elder[elder_id]
            last_report_map[elder_id] = {"kind": row["kind"], "created_at": iso(row["created_at"])}
        elif elder_id in sos_map and not sos_map[elder_id]["seen"]:
            last_report_map[elder_id] = {"kind": "sos", "created_at": sos_map[elder_id]["created_at"]}
    return last_report_map, sos_map


def _elder_item(
    elder: dict[str, Any],
    source: str | None,
    snapshot: dict[str, Any],
    score_row: dict[str, Any] | None,
    open_case_id: int | None,
    last_report: dict[str, Any] | None,
    sos: dict[str, Any] | None,
) -> dict[str, Any]:
    birth_year = elder["birth_year"]
    age = now_kst().year - birth_year if birth_year is not None else None
    return {
        "id": elder["id"],
        "alias": elder["alias"],
        "age": age,
        "dong": elder["dong"],
        "care_score": score_row["score"] if score_row is not None else None,
        "level": score_row["level"] if score_row is not None else None,
        "trend": score_row["trend"] if score_row is not None else "forming",
        "open_case_id": open_case_id,
        "collection": {
            "status": snapshot["status"],
            "last_received_at": iso(snapshot["last_received_at"]),
        },
        "last_report": last_report,
        "sos": sos,
    }


def _encode_cursor(key: tuple[int, int, int, int]) -> str:
    raw = json.dumps({"k": list(key)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode_cursor(cursor: str) -> tuple[int, int, int, int]:
    try:
        raw = base64.urlsafe_b64decode((cursor + "=" * (-len(cursor) % 4)).encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        values = data["k"]
        if not isinstance(values, list) or len(values) != 4 or not all(isinstance(v, int) and not isinstance(v, bool) for v in values):
            raise ValueError
        return tuple(values)  # type: ignore[return-value]
    except Exception as exc:
        raise ApiError("VALIDATION", "cursor 값이 올바르지 않습니다", {"field": "cursor"}) from exc


def list_elders(
    conn: Any,
    user: dict[str, Any],
    *,
    region: str | None = None,
    sort: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    if sort not in (None, "", "care_score"):
        raise ApiError("VALIDATION", "sort 값이 올바르지 않습니다", {"field": "sort"})

    if user["role"] == "admin":
        query = "SELECT * FROM elders"
        params: list[Any] = []
    else:
        query = "SELECT * FROM elders WHERE worker_id = %s"
        params = [user["id"]]
    if region:
        query += (" AND " if params else " WHERE ") + "region_code = %s"
        params.append(region)
    query += " ORDER BY id"
    elder_rows = conn.execute(query, tuple(params)).fetchall()
    elder_ids = [row["id"] for row in elder_rows]

    scores = _score_map(conn, elder_ids)
    open_cases = _open_case_map(conn, elder_ids)
    last_reports, sos_map = _reports_maps(conn, elder_ids)

    pairs: list[tuple[tuple[int, int, int, int], dict[str, Any]]] = []
    for elder in elder_rows:
        elder_id = elder["id"]
        source = selected_source(conn, elder_id)
        snapshot = _collection_snapshot_for_source(conn, elder_id, source)
        score_row = scores.get((elder_id, source)) if source is not None else None
        sos = sos_map.get(elder_id)
        item = _elder_item(
            elder,
            source,
            snapshot,
            score_row,
            open_cases.get(elder_id),
            last_reports.get(elder_id),
            sos,
        )
        unseen = 1 if (sos is not None and not sos["seen"]) else 0
        score = item["care_score"]
        key = (
            -unseen,
            0 if score is not None else 1,
            -(score if score is not None else 0),
            elder_id,
        )
        pairs.append((key, item))

    pairs.sort(key=lambda pair: pair[0])
    if cursor:
        after = _decode_cursor(cursor)
        pairs = [pair for pair in pairs if pair[0] > after]
    page = pairs[:limit]
    next_cursor = _encode_cursor(page[-1][0]) if len(pairs) > limit and page else None
    return {"items": [pair[1] for pair in page], "next_cursor": next_cursor}


def get_elder_detail(conn: Any, user: dict[str, Any], elder_id: int) -> dict[str, Any]:
    elder = check_elder(conn, user, elder_id, log=True)
    source = selected_source(conn, elder_id)
    snapshot = _collection_snapshot_for_source(conn, elder_id, source)
    score_row = _score_map(conn, [elder_id]).get((elder_id, source)) if source is not None else None
    open_cases = _open_case_map(conn, [elder_id])
    last_reports, sos_map = _reports_maps(conn, [elder_id])

    detail = _elder_item(
        elder,
        source,
        snapshot,
        score_row,
        open_cases.get(elder_id),
        last_reports.get(elder_id),
        sos_map.get(elder_id),
    )
    guardian = conn.execute(
        "SELECT relation FROM guardians WHERE elder_id = %s "
        "ORDER BY priority ASC, user_id ASC LIMIT 1",
        (elder_id,),
    ).fetchone()
    detail["consent"] = {
        "gait": has_consent(conn, elder_id, "gait"),
        "guardian_alert": has_consent(conn, elder_id, "guardian_alert"),
    }
    detail["guardian"] = {"relation": guardian["relation"]} if guardian is not None else None
    virtual_history = elder["virtual_history"]
    detail["virtual_history"] = virtual_history if isinstance(virtual_history, list) else []
    return detail


@lru_cache(maxsize=1)
def _dong_centers() -> dict[str, dict[str, float]]:
    path = _PACKAGE_ROOT / "data" / "place-samples.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        centers = data.get("dong_centers", {})
        return {
            str(name): {"lat": float(value["lat"]), "lng": float(value["lng"])}
            for name, value in centers.items()
            if isinstance(value, dict) and value.get("lat") is not None and value.get("lng") is not None
        }
    except Exception:
        return {}


def map_risk(conn: Any, user: dict[str, Any], *, region: str | None = None) -> dict[str, Any]:
    query = "SELECT id, dong, lat, lng FROM elders WHERE worker_id = %s"
    params: list[Any] = [user["id"]]
    if region:
        query += " AND region_code = %s"
        params.append(region)
    rows = conn.execute(query, tuple(params)).fetchall()
    elder_ids = [row["id"] for row in rows]
    scores = _score_map(conn, elder_ids)

    buckets: dict[str, dict[str, Any]] = {}
    for elder in rows:
        dong = elder["dong"]
        bucket = buckets.setdefault(
            dong,
            {"dong": dong, "total": 0, "high": 0, "watch": 0, "low": 0, "unscored": 0, "lat": None, "lng": None},
        )
        bucket["total"] += 1
        if bucket["lat"] is None and elder["lat"] is not None and elder["lng"] is not None:
            bucket["lat"] = float(elder["lat"])
            bucket["lng"] = float(elder["lng"])

        source = selected_source(conn, elder["id"])
        snapshot = _collection_snapshot_for_source(conn, elder["id"], source)
        score_row = scores.get((elder["id"], source)) if source is not None else None
        can_classify = (
            snapshot["status"] in ("ok", "virtual")
            and score_row is not None
            and score_row["score"] is not None
            and score_row["level"] in ("high", "watch", "low")
        )
        if can_classify:
            bucket[score_row["level"]] += 1
        else:
            bucket["unscored"] += 1

    centers = _dong_centers()
    for dong, bucket in buckets.items():
        if bucket["lat"] is None and dong in centers:
            bucket["lat"] = centers[dong]["lat"]
            bucket["lng"] = centers[dong]["lng"]

    items = [buckets[dong] for dong in sorted(buckets)]
    return {"items": items}


def _slipper_today(conn: Any, elder_id: int) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT d.side,
               GREATEST(
                   d.last_seen_at,
                   (SELECT max(r.accepted_at) FROM ingest_receipts r WHERE r.device_id = d.device_id),
                   (SELECT max(b.received_at) FROM gait_batches b WHERE b.device_id = d.device_id)
               ) AS last_at
        FROM devices d
        WHERE d.elder_id = %s
        """,
        (elder_id,),
    ).fetchall()
    by_side = {row["side"]: row["last_at"] for row in rows}
    now = now_kst()
    result: dict[str, Any] = {}
    last_times: list[Any] = []
    for side in ("L", "R"):
        if side not in by_side:
            result[side] = None
        else:
            last_at = by_side[side]
            if last_at is not None:
                last_times.append(last_at)
            result[side] = bool(last_at is not None and (now - last_at) <= SLIPPER_ONLINE_WITHIN)
    result["last_received_at"] = iso(max(last_times)) if last_times else None
    return result


def _checkin_message(trigger: str, target: str) -> str:
    if trigger in ("posture", "edge_alert"):
        return "잠시 여쭤볼게요. 괜찮으세요?" if target == "elder" else "평소와 다른 움직임이 있었습니다. 지금 안부를 확인해 주세요."
    return "걸음이 조금 줄어서 여쭤봐요." if target == "elder" else "최근 보행 활동량이 줄었습니다. 안부를 확인해 주세요."


def _pending_checkin(conn: Any, user: dict[str, Any], elder: dict[str, Any]) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT ch.id, ch.case_id, ch.sent_at, ch.deadline_at, ch.answered_at, ch.result, ch.note,
               c.trigger AS case_trigger, u.role AS target_role
        FROM checkins ch
        JOIN cases c ON c.id = ch.case_id
        JOIN users u ON u.id = ch.target_user_id
        WHERE ch.elder_id = %s
          AND ch.target_user_id = %s
          AND ch.result IS NULL
          AND ch.deadline_at > now()
        ORDER BY ch.deadline_at ASC, ch.id ASC
        LIMIT 1
        """,
        (elder["id"], user["id"]),
    ).fetchone()
    if row is None:
        return None
    target = "elder" if row["target_role"] == "elder" else "guardian"
    return {
        "id": row["id"],
        "case_id": row["case_id"],
        "target": target,
        "alias": elder["alias"],
        "message": _checkin_message(row["case_trigger"], target),
        "sent_at": iso(row["sent_at"]),
        "deadline_at": iso(row["deadline_at"]),
        "answered_at": iso(row["answered_at"]),
        "result": row["result"],
        "note": row["note"],
    }


def me_today(conn: Any, user: dict[str, Any]) -> dict[str, Any]:
    elder = conn.execute(
        "SELECT * FROM elders WHERE user_id = %s ORDER BY id LIMIT 1",
        (user["id"],),
    ).fetchone()
    if elder is None:
        raise ApiError("NOT_FOUND", "대상자를 찾을 수 없습니다")

    source = selected_source(conn, elder["id"])
    daily = None
    if source is not None:
        daily = conn.execute(
            """
            SELECT steps, missing_reason
            FROM daily_metrics
            WHERE elder_id = %s AND source = %s
              AND date = (now() AT TIME ZONE 'Asia/Seoul')::date
            """,
            (elder["id"], source),
        ).fetchone()
    if daily is None:
        steps = None
        missing_reason: Any = {"all": "no_data"}
    else:
        steps = daily["steps"]
        missing_reason = daily["missing_reason"]

    last_reports, _ = _reports_maps(conn, [elder["id"]])
    return {
        "alias": elder["alias"],
        "steps": steps,
        "source": source,
        "missing_reason": missing_reason,
        "slipper": _slipper_today(conn, elder["id"]),
        "pending_checkin": _pending_checkin(conn, user, elder),
        "last_report": last_reports.get(elder["id"]),
    }


def me_elders(conn: Any, user: dict[str, Any]) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT e.*
        FROM elders e
        JOIN guardians g ON g.elder_id = e.id
        WHERE g.user_id = %s
        ORDER BY e.id
        """,
        (user["id"],),
    ).fetchall()
    visible = [row for row in rows if has_consent(conn, row["id"], "guardian_alert")]
    elder_ids = [row["id"] for row in visible]
    scores = _score_map(conn, elder_ids)
    last_reports, sos_map = _reports_maps(conn, elder_ids)

    items: list[dict[str, Any]] = []
    for elder in visible:
        elder_id = elder["id"]
        source = selected_source(conn, elder_id)
        snapshot = _collection_snapshot_for_source(conn, elder_id, source)
        status = snapshot["status"]
        if status in ("ok", "virtual"):
            score_row = scores.get((elder_id, source)) if source is not None else None
            trend = score_row["trend"] if score_row is not None else "forming"
            if trend == "forming":
                activity = "forming"
            elif trend == "stable":
                activity = "usual"
            elif trend in ("sudden_drop", "gradual_decline"):
                activity = "less"
            else:
                activity = "forming"
            out_source = source
            last_recorded_at = None if status == "virtual" else iso(snapshot["last_received_at"])
        else:
            activity = "unknown"
            out_source = None
            last_recorded_at = iso(snapshot["last_received_at"]) if snapshot["last_received_at"] is not None else None

        items.append(
            {
                "id": elder_id,
                "alias": elder["alias"],
                "activity": activity,
                "source": out_source,
                "last_recorded_at": last_recorded_at,
                "last_report": last_reports.get(elder_id),
                "sos": sos_map.get(elder_id),
            }
        )
    return {"items": items}

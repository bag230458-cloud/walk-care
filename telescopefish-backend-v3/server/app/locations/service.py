from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.access import check_elder
from app.core.consent import has_consent
from app.core.errors import ApiError
from app.core.time import KST, iso, now_kst


def _ttl_seconds() -> int:
    raw = os.environ.get("LOCATION_TTL_S", "1800").strip() or "1800"
    try:
        value = int(raw)
    except ValueError:
        value = 1800
    return max(1, value)


def _max_accuracy_m() -> int:
    raw = os.environ.get("LOCATION_MAX_ACCURACY_M", "200").strip() or "200"
    try:
        value = int(raw)
    except ValueError:
        value = 200
    return max(0, value)


def _require_location_actor(user: dict[str, Any], conn: Any, elder_id: int) -> dict[str, Any]:
    if user.get("role") not in ("elder", "admin"):
        raise ApiError("FORBIDDEN", "이 역할에서는 위치 정보를 관리할 수 없습니다")
    return check_elder(conn, user, elder_id, log=False)


def set_location_consent(conn: Any, user: dict[str, Any], elder_id: int, granted: bool) -> dict[str, Any]:
    _require_location_actor(user, conn, elder_id)
    if not isinstance(granted, bool):
        raise ApiError("VALIDATION", "granted는 true/false여야 합니다", {"field": "granted"})
    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
        "VALUES (%s, 'location', %s, %s, now())",
        (elder_id, granted, user["id"]),
    )
    if not granted:
        conn.execute("DELETE FROM elder_locations WHERE elder_id = %s", (elder_id,))
    return {
        "gait": has_consent(conn, elder_id, "gait"),
        "guardian_alert": has_consent(conn, elder_id, "guardian_alert"),
        "location": has_consent(conn, elder_id, "location"),
    }


def _normalize_captured_at(value: datetime | None) -> datetime:
    if value is None:
        return now_kst()
    if value.tzinfo is None:
        return value.replace(tzinfo=KST)
    return value.astimezone(timezone.utc)


def record_location(
    conn: Any,
    user: dict[str, Any],
    elder_id: int,
    *,
    lat: float,
    lng: float,
    accuracy_m: int | None = None,
    captured_at: datetime | None = None,
) -> dict[str, Any]:
    _require_location_actor(user, conn, elder_id)
    if not has_consent(conn, elder_id, "location"):
        raise ApiError("FORBIDDEN", "위치 정보 수집 동의가 없습니다")
    if not (-90 <= float(lat) <= 90) or not (-180 <= float(lng) <= 180):
        raise ApiError("VALIDATION", "위도/경도 값이 올바르지 않습니다", {"field": "lat"})
    if accuracy_m is not None and (accuracy_m < 0 or accuracy_m > 1000):
        raise ApiError("VALIDATION", "accuracy_m 값이 올바르지 않습니다", {"field": "accuracy_m"})
    captured = _normalize_captured_at(captured_at)
    now = now_kst()
    if captured > now + timedelta(minutes=5):
        raise ApiError("VALIDATION", "수집 시각이 미래입니다", {"field": "captured_at"})
    expires_at = captured + timedelta(seconds=_ttl_seconds())
    if expires_at <= now:
        raise ApiError("VALIDATION", "위치 정보 유효시간이 지났습니다", {"field": "captured_at"})
    consent_row = conn.execute(
        "SELECT id FROM consents WHERE elder_id = %s AND scope = 'location' AND granted = true "
        "ORDER BY changed_at DESC, id DESC LIMIT 1",
        (elder_id,),
    ).fetchone()
    if consent_row is None:
        raise ApiError("FORBIDDEN", "위치 정보 수집 동의가 없습니다")
    conn.execute("DELETE FROM elder_locations WHERE elder_id = %s AND expires_at <= now()", (elder_id,))
    conn.execute(
        "INSERT INTO elder_locations(elder_id, lat, lng, accuracy_m, source, consent_id, captured_at, expires_at) "
        "VALUES (%s, %s, %s, %s, 'phone', %s, %s, %s)",
        (elder_id, lat, lng, accuracy_m, consent_row["id"], captured, expires_at),
    )
    return {"ok": True, "source": "phone", "accuracy_m": accuracy_m, "captured_at": iso(captured), "expires_at": iso(expires_at)}


def latest_valid_location(conn: Any, elder_id: int, *, purge_expired: bool = True) -> dict[str, Any] | None:
    if not has_consent(conn, elder_id, "location"):
        return None
    if purge_expired:
        conn.execute("DELETE FROM elder_locations WHERE elder_id = %s AND expires_at <= now()", (elder_id,))
    row = conn.execute(
        "SELECT * FROM elder_locations WHERE elder_id = %s AND expires_at > now() "
        "AND (accuracy_m IS NULL OR accuracy_m <= %s) "
        "ORDER BY captured_at DESC, id DESC LIMIT 1",
        (elder_id, _max_accuracy_m()),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "elder_id": row["elder_id"],
        "lat": float(row["lat"]),
        "lng": float(row["lng"]),
        "accuracy_m": row["accuracy_m"],
        "source": row["source"],
        "captured_at": iso(row["captured_at"]),
        "expires_at": iso(row["expires_at"]),
    }


def effective_coordinates(conn: Any, elder_id: int) -> tuple[float, float] | None:
    location = latest_valid_location(conn, elder_id)
    if location is None:
        return None
    return location["lat"], location["lng"]


def location_metadata(conn: Any, user: dict[str, Any], elder_id: int) -> dict[str, Any]:
    _require_location_actor(user, conn, elder_id)
    consent = has_consent(conn, elder_id, "location")
    location = latest_valid_location(conn, elder_id) if consent else None
    return {
        "consent": consent,
        "has_location": location is not None,
        "source": location["source"] if location else None,
        "accuracy_m": location["accuracy_m"] if location else None,
        "captured_at": location["captured_at"] if location else None,
        "expires_at": location["expires_at"] if location else None,
    }


def delete_locations(conn: Any, user: dict[str, Any], elder_id: int) -> dict[str, Any]:
    _require_location_actor(user, conn, elder_id)
    result = conn.execute("DELETE FROM elder_locations WHERE elder_id = %s", (elder_id,))
    return {"deleted": result.rowcount}


def purge_expired(conn: Any, elder_id: int | None = None) -> int:
    if elder_id is None:
        result = conn.execute("DELETE FROM elder_locations WHERE expires_at <= now()")
    else:
        result = conn.execute("DELETE FROM elder_locations WHERE elder_id = %s AND expires_at <= now()", (elder_id,))
    return result.rowcount

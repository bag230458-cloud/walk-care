from __future__ import annotations

import math
from typing import Any

from psycopg.types.json import Jsonb

from app.core.errors import ApiError
from app.core.time import iso, now_kst
from app.welfare import config, fetch, parse

SOURCE_NAMES = {"central", "local", "provider", "facility", "meal", "weather"}
TS = config.SOURCE_FETCHED_AT


def _cache_rows(conn: Any, sources: list[str]) -> dict[str, dict[str, Any]]:
    if not sources:
        return {}
    rows = conn.execute(
        "SELECT source, cache, count, fetched_at, error FROM cache_status WHERE source = ANY(%s)",
        (sources,),
    ).fetchall()
    return {row["source"]: row for row in rows}


def cache_meta(conn: Any, sources: list[str]) -> dict[str, Any]:
    rows = _cache_rows(conn, sources)
    if not rows:
        return {"cache": "sample", "fetched_at": None}
    cache = "sample" if any(row["cache"] == "sample" for row in rows.values()) else "live"
    oldest = min((row["fetched_at"] for row in rows.values() if row["fetched_at"] is not None), default=None)
    return {"cache": cache, "fetched_at": iso(oldest)}


def _upsert_services(conn: Any, rows: list[dict[str, Any]], *, cache: str, fetched_at: Any) -> int:
    for row in rows:
        conn.execute(
            """
            INSERT INTO welfare_services(
                source, service_id, region_code, name, summary, target, detail, cache, fetched_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (source, service_id) DO UPDATE SET
                region_code = EXCLUDED.region_code,
                name = EXCLUDED.name,
                summary = EXCLUDED.summary,
                target = EXCLUDED.target,
                detail = EXCLUDED.detail,
                cache = EXCLUDED.cache,
                fetched_at = EXCLUDED.fetched_at
            """,
            (
                row["source"], row["service_id"], row.get("region_code"), row["name"],
                row.get("summary"), row.get("target"), Jsonb(row.get("detail") or {}),
                cache, fetched_at,
            ),
        )
    return len(rows)


def _upsert_places(conn: Any, rows: list[dict[str, Any]], *, cache: str, fetched_at: Any) -> int:
    for row in rows:
        conn.execute(
            """
            INSERT INTO places(kind, name, address, lat, lng, phone, source_id, extra, cache, fetched_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (kind, source_id) DO UPDATE SET
                name = EXCLUDED.name,
                address = EXCLUDED.address,
                lat = EXCLUDED.lat,
                lng = EXCLUDED.lng,
                phone = EXCLUDED.phone,
                extra = EXCLUDED.extra,
                cache = EXCLUDED.cache,
                fetched_at = EXCLUDED.fetched_at
            """,
            (
                row["kind"], row["name"], row.get("address"), row.get("lat"), row.get("lng"),
                row.get("phone"), row["source_id"], Jsonb(row.get("extra") or {}), cache, fetched_at,
            ),
        )
    return len(rows)


def _upsert_alerts(conn: Any, alerts: list[dict[str, Any]], *, region_code: str = "11140") -> int:
    conn.execute("DELETE FROM weather_alerts WHERE region_code = %s", (region_code,))
    for row in alerts:
        conn.execute(
            "INSERT INTO weather_alerts(region_code, kind, level, starts_at, ends_at, fetched_at, cache) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                row.get("region_code", region_code), row["kind"], row["level"],
                row["starts_at"], row.get("ends_at"), row["fetched_at"], "live" if row.get("fetched_at") != TS else "sample",
            ),
        )
    return len(alerts)


def _set_cache_status(conn: Any, source: str, *, cache: str, count: int, fetched_at: Any, error: str | None = None) -> None:
    conn.execute(
        """
        INSERT INTO cache_status(source, cache, count, fetched_at, error)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (source) DO UPDATE SET
            cache = EXCLUDED.cache,
            count = EXCLUDED.count,
            fetched_at = EXCLUDED.fetched_at,
            error = EXCLUDED.error
        """,
        (source, cache, count, fetched_at, error),
    )


def _load_central_samples(conn: Any) -> int:
    rows = parse.parse_central_list((config.SAMPLES_DIR / "national_welfare_list_elderly.xml").read_text(encoding="utf-8"))
    rows += parse.parse_central_list((config.SAMPLES_DIR / "national_welfare_list_elderly_p2.xml").read_text(encoding="utf-8"))
    return _upsert_services(conn, rows, cache="sample", fetched_at=TS)


def _load_local_samples(conn: Any) -> int:
    rows = parse.parse_local_list((config.SAMPLES_DIR / "local_welfare_list_junggu.xml").read_text(encoding="utf-8"))
    detail_text = (config.SAMPLES_DIR / "local_welfare_detail.xml").read_text(encoding="utf-8")
    detail_id = None
    import xml.etree.ElementTree as ET

    detail_id = ET.fromstring(detail_text).findtext("servId")
    merged: list[dict[str, Any]] = []
    for row in rows:
        if row["service_id"] == detail_id:
            row = parse.apply_local_detail(row, detail_text)
        merged.append(row)
    return _upsert_services(conn, merged, cache="sample", fetched_at=TS)


def _load_facility_samples(conn: Any) -> int:
    rows = parse.parse_facility_list((config.SAMPLES_DIR / "facility_list_junggu.xml").read_text(encoding="utf-8"))
    return _upsert_places(conn, rows, cache="sample", fetched_at=TS)


def _load_meal_samples(conn: Any) -> int:
    raw = (config.SAMPLES_DIR / "free_meal_all.csv").read_bytes()
    csv_rows = parse.parse_meal_csv(raw)
    nearby_rows = parse.parse_nearby_meal_csv(raw)
    sample_rows = parse.parse_place_samples_meals()
    merged: dict[str, dict[str, Any]] = {}
    for row in csv_rows + nearby_rows + sample_rows:
        merged.setdefault(row["name"], row)
    return _upsert_places(conn, list(merged.values()), cache="sample", fetched_at=config.PLACE_SAMPLES_FETCHED_AT)


def load_samples(conn: Any) -> dict[str, int]:
    existing = {row["source"] for row in conn.execute("SELECT source FROM cache_status").fetchall()}
    counts: dict[str, int] = {}
    if "central" not in existing:
        counts["central"] = _load_central_samples(conn)
        _set_cache_status(conn, "central", cache="sample", count=counts["central"], fetched_at=TS)
    if "local" not in existing:
        counts["local"] = _load_local_samples(conn)
        _set_cache_status(conn, "local", cache="sample", count=counts["local"], fetched_at=TS)
    if "facility" not in existing:
        counts["facility"] = _load_facility_samples(conn)
        _set_cache_status(conn, "facility", cache="sample", count=counts["facility"], fetched_at=TS)
    if "meal" not in existing:
        counts["meal"] = _load_meal_samples(conn)
        _set_cache_status(conn, "meal", cache="sample", count=counts["meal"], fetched_at=config.PLACE_SAMPLES_FETCHED_AT)
    if "provider" not in existing:
        counts["provider"] = 0
        _set_cache_status(conn, "provider", cache="sample", count=0, fetched_at=TS)
    if "weather" not in existing:
        counts["weather"] = _upsert_alerts(conn, [], region_code="11140")
        _set_cache_status(conn, "weather", cache="sample", count=0, fetched_at=TS)
    # Keep RAG documents/chunks synchronized with cache rows (idempotent).
    from app.rag import service as rag_service

    rag_service.sync_all(conn)
    return counts


def refresh_cache(conn: Any, source: str, client: Any = None) -> dict[str, Any]:
    if source not in SOURCE_NAMES:
        raise ApiError("VALIDATION", "source 값이 올바르지 않습니다", {"field": "source"})
    current = _cache_rows(conn, [source]).get(source)
    if current is None:
        load_samples(conn)
        current = _cache_rows(conn, [source]).get(source)
    current_cache = current["cache"] if current else "sample"
    current_count = current["count"] if current else 0
    current_fetched = current["fetched_at"] if current else None

    if source == "provider":
        _set_cache_status(conn, source, cache=current_cache, count=current_count, fetched_at=current_fetched, error="use_command")
        return {"source": source, "cache": current_cache, "count": current_count, "fetched_at": iso(current_fetched), "error": "use_command"}

    key = config.get_api_key()
    if not key:
        _set_cache_status(conn, source, cache=current_cache, count=current_count, fetched_at=current_fetched, error="no_key")
        return {"source": source, "cache": current_cache, "count": current_count, "fetched_at": iso(current_fetched), "error": "no_key"}

    try:
        fetched_at = now_kst()
        payload = fetch.fetch_live(source, key, client=client)
        if source in ("central", "local"):
            count = _upsert_services(conn, payload.get("services", []), cache="live", fetched_at=fetched_at)
        elif source in ("facility", "meal"):
            count = _upsert_places(conn, payload.get("places", []), cache="live", fetched_at=fetched_at)
        else:
            alerts = payload.get("alerts", [])
            for alert in alerts:
                alert.setdefault("fetched_at", fetched_at)
            count = _upsert_alerts(conn, alerts)
        _set_cache_status(conn, source, cache="live", count=count, fetched_at=fetched_at, error=None)
        from app.rag import service as rag_service

        rag_service.sync_all(conn)
        return {"source": source, "cache": "live", "count": count, "fetched_at": iso(fetched_at), "error": None}
    except fetch.FetchFailure as exc:
        _set_cache_status(conn, source, cache=current_cache, count=current_count, fetched_at=current_fetched, error=exc.code)
        return {"source": source, "cache": current_cache, "count": current_count, "fetched_at": iso(current_fetched), "error": exc.code}


def _row_to_service(row: dict[str, Any], detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": row["source"],
        "service_id": row["service_id"],
        "name": row["name"],
        "summary": row["summary"],
        "org": detail.get("org"),
        "region": detail.get("region"),
        "target": detail.get("target", row.get("target")),
        "criteria": detail.get("criteria"),
        "benefit": detail.get("benefit"),
        "apply": detail.get("apply") or [],
        "contacts": detail.get("contacts") or [],
        "link": detail.get("link"),
        "has_detail": bool(detail.get("has_detail", False)),
        "cache": row["cache"],
        "fetched_at": iso(row["fetched_at"]),
    }


def get_service(conn: Any, service_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM welfare_services WHERE service_id = %s "
        "ORDER BY CASE source WHEN 'central' THEN 0 ELSE 1 END, source LIMIT 1",
        (service_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_service(row, row.get("detail") or {})


def _matches_target(detail: dict[str, Any], row: dict[str, Any], target: str) -> bool:
    terms = [target]
    if target in ("노인", "어르신"):
        terms.append("노년")
    haystack = " ".join(
        part for part in [
            row.get("name") or "",
            row.get("summary") or "",
            " ".join(detail.get("life") or []),
        ] if part
    )
    return any(term in haystack for term in terms)


def search_services(
    conn: Any,
    region_code: str | None = None,
    target: str | None = None,
    keywords: list[str] | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM welfare_services ORDER BY source, service_id").fetchall()
    if isinstance(keywords, str):
        keywords = [keywords]
    keywords = [k for k in (keywords or []) if k]
    result: list[dict[str, Any]] = []
    for row in rows:
        if region_code:
            if row["source"] == "local" and row["region_code"] != region_code:
                continue
            if row["source"] not in ("central", "local"):
                continue
        detail = row.get("detail") or {}
        if target and not _matches_target(detail, row, target):
            continue
        if keywords:
            haystack = " ".join(
                part for part in [
                    row.get("name") or "",
                    row.get("summary") or "",
                    " ".join(detail.get("themes") or []),
                ] if part
            )
            if not any(keyword in haystack for keyword in keywords):
                continue
        result.append(
            {
                "source": row["source"],
                "service_id": row["service_id"],
                "name": row["name"],
                "summary": row["summary"],
                "has_detail": bool(detail.get("has_detail", False)),
                "cache": row["cache"],
                "fetched_at": iso(row["fetched_at"]),
            }
        )
    result.sort(key=lambda item: (0 if item["has_detail"] else 1, item["name"]))
    return result[: max(0, min(int(limit), 200))]


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def search_places(
    conn: Any,
    lat: float | None = None,
    lng: float | None = None,
    radius_m: int = 1500,
    types: list[str] | None = None,
) -> list[dict[str, Any]]:
    types = list(types) if types is not None else ["provider", "facility", "meal"]
    if "resource" in types:
        raise ApiError("VALIDATION", "resource는 사용하지 않습니다", {"field": "types"})
    invalid = [kind for kind in types if kind not in {"provider", "facility", "meal"}]
    if invalid:
        raise ApiError("VALIDATION", "types 값이 올바르지 않습니다", {"field": "types"})
    if not types:
        return []
    rows = conn.execute(
        "SELECT * FROM places WHERE kind = ANY(%s) ORDER BY kind, name",
        (types,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        extra = row.get("extra") or {}
        if row["kind"] == "meal" and extra.get("closed"):
            continue
        distance_m: int | None = None
        if lat is not None and lng is not None and row.get("lat") is not None and row.get("lng") is not None:
            distance = _haversine_m(float(lat), float(lng), float(row["lat"]), float(row["lng"]))
            if distance > radius_m:
                continue
            distance_m = int(round(distance))
        result.append(
            {
                "place_id": row["id"],
                "kind": row["kind"],
                "name": row["name"],
                "address": row["address"],
                "phone": row["phone"],
                "lat": float(row["lat"]) if row.get("lat") is not None else None,
                "lng": float(row["lng"]) if row.get("lng") is not None else None,
                "distance_m": distance_m,
                "extra": extra,
                "cache": row["cache"],
                "fetched_at": iso(row["fetched_at"]),
            }
        )
    result.sort(key=lambda item: (item["kind"], item["name"]))
    return result


def active_alerts(conn: Any, region_code: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT kind, level, starts_at, ends_at FROM weather_alerts "
        "WHERE region_code = %s ORDER BY starts_at, id",
        (region_code,),
    ).fetchall()
    return [
        {
            "kind": row["kind"],
            "level": row["level"],
            "starts_at": iso(row["starts_at"]),
            "ends_at": iso(row["ends_at"]),
        }
        for row in rows
    ]

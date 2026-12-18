from __future__ import annotations

import csv
import hashlib
import io
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from typing import Any


def _text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _split_csv_text(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _raw_record(element: ET.Element) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for child in element:
        if len(child) == 0:
            raw[child.tag] = _text(child.text)
        elif child.tag not in raw:
            raw[child.tag] = [_raw_record(sub) for sub in child]
    return raw


def _records(element: ET.Element, tag: str) -> list[ET.Element]:
    return list(element.iter(tag))


def parse_central_list(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    rows: list[dict[str, Any]] = []
    for el in _records(root, "servList"):
        r = {child.tag: _text(child.text) for child in el if len(child) == 0}
        service_id = r.get("servId")
        if not service_id:
            continue
        org = " ".join(part for part in (r.get("jurMnofNm"), r.get("jurOrgNm")) if part) or None
        contact = r.get("rprsCtadr")
        contacts = [{"name": "대표 문의처", "value": contact}] if contact else []
        detail = {
            "org": org,
            "region": "전국",
            "life": _split_csv_text(r.get("lifeArray")),
            "themes": _split_csv_text(r.get("intrsThemaArray")),
            "target": None,
            "criteria": None,
            "benefit": None,
            "apply": [],
            "contacts": contacts,
            "link": r.get("servDtlLink"),
            "has_detail": False,
            "raw": r,
        }
        rows.append(
            {
                "source": "central",
                "service_id": service_id,
                "region_code": None,
                "name": r.get("servNm") or service_id,
                "summary": r.get("servDgst"),
                "target": None,
                "detail": detail,
            }
        )
    return rows


def parse_local_list(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    rows: list[dict[str, Any]] = []
    for el in _records(root, "servList"):
        r = {child.tag: _text(child.text) for child in el if len(child) == 0}
        service_id = r.get("servId")
        if not service_id:
            continue
        ctpv, sgg = r.get("ctpvNm"), r.get("sggNm")
        region = " ".join(part for part in (ctpv, sgg) if part) or None
        apply_name = r.get("aplyMtdNm")
        detail = {
            "org": r.get("bizChrDeptNm"),
            "region": region,
            "life": _split_csv_text(r.get("lifeNmArray")),
            "themes": _split_csv_text(r.get("intrsThemaNmArray")),
            "target": None,
            "criteria": None,
            "benefit": None,
            "apply": [{"name": apply_name, "link": None}] if apply_name else [],
            "contacts": [],
            "link": r.get("servDtlLink"),
            "has_detail": False,
            "raw": r,
        }
        rows.append(
            {
                "source": "local",
                "service_id": service_id,
                "region_code": "11140",
                "name": r.get("servNm") or service_id,
                "summary": r.get("servDgst"),
                "target": None,
                "detail": detail,
            }
        )
    return rows


def _detail_list(root: ET.Element, tag: str, name_tag: str, value_tag: str) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for el in _records(root, tag):
        name = _text(el.findtext(name_tag))
        value = _text(el.findtext(value_tag))
        if name or value:
            result.append({"name": name or "", "value": value or ""})
    return result


def apply_central_detail(service: dict[str, Any], xml_text: str) -> dict[str, Any]:
    root = ET.fromstring(xml_text)
    r = {child.tag: _text(child.text) for child in root if len(child) == 0}
    detail = dict(service.get("detail") or {})
    detail.update(
        target=_text(root.findtext("tgtrDtlCn")),
        criteria=_text(root.findtext("slctCritCn")),
        benefit=_text(root.findtext("alwServCn")),
        apply=[
            {"name": item.get("name"), "link": item.get("value") or None}
            for item in _detail_list(root, "applmetList", "servSeDetailNm", "servSeDetailLink")
        ],
        has_detail=True,
    )
    contacts = [
        {"name": item.get("name"), "value": item.get("value")}
        for item in _detail_list(root, "inqplCtadrList", "servSeDetailNm", "servSeDetailLink")
    ]
    if contacts:
        detail["contacts"] = contacts
    raw = dict(detail.get("raw") or {})
    raw.update(r)
    detail["raw"] = raw
    updated = dict(service)
    updated["target"] = detail.get("target")
    updated["detail"] = detail
    return updated


def apply_local_detail(service: dict[str, Any], xml_text: str) -> dict[str, Any]:
    root = ET.fromstring(xml_text)
    r = {child.tag: _text(child.text) for child in root if len(child) == 0}
    detail = dict(service.get("detail") or {})
    apply_text = _text(root.findtext("aplyMtdCn"))
    detail.update(
        target=_text(root.findtext("sprtTrgtCn")),
        criteria=_text(root.findtext("slctCritCn")),
        benefit=_text(root.findtext("alwServCn")),
        apply=[{"name": apply_text, "link": None}] if apply_text else detail.get("apply") or [],
        contacts=_detail_list(root, "inqplCtadrList", "wlfareInfoReldNm", "wlfareInfoReldCn"),
        has_detail=True,
    )
    raw = dict(detail.get("raw") or {})
    raw.update(r)
    detail["raw"] = raw
    updated = dict(service)
    updated["target"] = detail.get("target")
    updated["detail"] = detail
    return updated


def _subtype(name: str) -> str | None:
    if re.search(r"데이케어|주야간", name):
        return "주야간보호"
    if re.search(r"방문|비지팅", name):
        return "방문요양"
    return None


def parse_facility_list(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    seen: set[tuple[str, str]] = set()
    rows: list[dict[str, Any]] = []
    for el in _records(root, "item"):
        r = {child.tag: _text(child.text) for child in el if len(child) == 0}
        kind_code = r.get("fcltKindCd") or ""
        if not (kind_code.startswith("01") or kind_code == "060101"):
            continue
        name = r.get("fcltNm")
        source_id = r.get("srvInstId")
        if not name or not source_id:
            continue
        dedup_key = (kind_code, re.sub(r"\s+", "", name))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        rows.append(
            {
                "kind": "facility",
                "name": name,
                "address": None,
                "lat": None,
                "lng": None,
                "phone": None,
                "source_id": source_id,
                "extra": {
                    "kind_code": kind_code,
                    "kind_name": r.get("fcltKindNm"),
                    "subtype": _subtype(name) if kind_code == "010401" else None,
                },
            }
        )
    return rows


def _meal_key(name: str, address: str) -> str:
    return hashlib.sha1((name + address).encode("utf-8")).hexdigest()[:16]


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10].replace(".", "-"))
    except ValueError:
        return None


def parse_meal_csv(raw: bytes, today: date | None = None) -> list[dict[str, Any]]:
    text = None
    for encoding in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return []
    today = today or datetime.now(timezone.utc).date()
    rows: list[dict[str, Any]] = []
    for rec in csv.DictReader(io.StringIO(text)):
        address = (rec.get("소재지도로명주소") or rec.get("소재지지번주소") or "").strip()
        if not any(address.startswith(prefix) for prefix in ("서울특별시 중구",)):
            continue
        name = (rec.get("시설명") or "").strip()
        if not name:
            continue
        phone = (rec.get("전화번호") or "").strip()
        if phone in ("", "000-0000"):
            phone = None
        try:
            lat = float(rec.get("위도")) if rec.get("위도") else None
            lng = float(rec.get("경도")) if rec.get("경도") else None
        except ValueError:
            lat = lng = None
        if lat == 0 or lng == 0:
            lat = lng = None
        end_date = _parse_date(rec.get("운영종료일자"))
        rows.append(
            {
                "kind": "meal",
                "name": name,
                "address": address or None,
                "lat": lat,
                "lng": lng,
                "phone": phone,
                "source_id": _meal_key(name, address),
                "extra": {
                    "place": (rec.get("급식장소") or "").strip() or None,
                    "target": (rec.get("급식대상") or "").strip() or None,
                    "days": (rec.get("급식요일") or "").strip() or None,
                    "time": (rec.get("급식시간") or "").strip() or None,
                    "closed": bool(end_date and end_date < today),
                },
            }
        )
    return rows


def _haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    import math

    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def parse_nearby_meal_csv(raw: bytes, radius_m: float = 3000.0) -> list[dict[str, Any]]:
    import json

    from . import config

    path = config.DATA_DIR / "place-samples.json"
    try:
        centers = list((json.loads(path.read_text(encoding="utf-8")).get("dong_centers") or {}).values())
    except Exception:
        centers = []
    if not centers:
        return []
    text = None
    for encoding in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return []
    today = datetime.now(timezone.utc).date()
    rows: list[dict[str, Any]] = []
    for rec in csv.DictReader(io.StringIO(text)):
        try:
            lat = float(rec.get("위도"))
            lng = float(rec.get("경도"))
        except (TypeError, ValueError):
            continue
        if lat == 0 or lng == 0:
            continue
        if min(_haversine(lat, lng, float(c["lat"]), float(c["lng"])) for c in centers) > radius_m:
            continue
        address = (rec.get("소재지도로명주소") or rec.get("소재지지번주소") or "").strip()
        name = (rec.get("시설명") or "").strip()
        if not name:
            continue
        phone = (rec.get("전화번호") or "").strip() or None
        if phone == "000-0000":
            phone = None
        end_date = _parse_date(rec.get("운영종료일자"))
        rows.append(
            {
                "kind": "meal",
                "name": name,
                "address": address or None,
                "lat": lat,
                "lng": lng,
                "phone": phone,
                "source_id": _meal_key(name, address),
                "extra": {
                    "place": (rec.get("급식장소") or "").strip() or None,
                    "target": (rec.get("급식대상") or "").strip() or None,
                    "days": (rec.get("급식요일") or "").strip() or None,
                    "time": (rec.get("급식시간") or "").strip() or None,
                    "closed": bool(end_date and end_date < today),
                    "other_district_notice": True,
                },
            }
        )
    return rows


def parse_place_samples_meals() -> list[dict[str, Any]]:
    import json
    from . import config

    path = config.DATA_DIR / "place-samples.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    for item in data.get("meals", []):
        name = item.get("name")
        address = item.get("address")
        if not name:
            continue
        lat = item.get("lat")
        lng = item.get("lng")
        rows.append(
            {
                "kind": "meal",
                "name": name,
                "address": address,
                "lat": float(lat) if lat is not None else None,
                "lng": float(lng) if lng is not None else None,
                "phone": item.get("phone"),
                "source_id": _meal_key(name, address or ""),
                "extra": {
                    "place": item.get("place"),
                    "target": item.get("target"),
                    "days": item.get("days"),
                    "time": item.get("time"),
                    "closed": False,
                    "other_district_notice": True,
                },
            }
        )
    return rows


def parse_weather_items(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    items: list[dict[str, Any]] = []
    for el in _records(root, "item"):
        rec = {child.tag: _text(child.text) for child in el if len(child) == 0}
        items.append(rec)
    return items


def compute_active_alerts(records: list[dict[str, Any]], *, fetched_at: str) -> list[dict[str, Any]]:
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in records:
        try:
            if str(rec.get("cancel", "0")) == "1":
                continue
            if str(rec.get("command")) == "6":
                continue
            area = rec.get("areaCode") or ""
            warn_var = str(rec.get("warnVar") or "")
            tm = rec.get("tmFc") or ""
            previous = latest.get((area, warn_var))
            command_priority = {"7": 1, "8": 0}.get(str(rec.get("command")), 0)
            prev_priority = {"7": 1, "8": 0}.get(str(previous.get("command")), 0) if previous else -1
            if previous is None or (tm, command_priority) >= (previous.get("tmFc") or "", prev_priority):
                latest[(area, warn_var)] = rec
        except Exception:
            continue

    active_by_var: dict[str, list[dict[str, Any]]] = {}
    for (area, warn_var), rec in latest.items():
        if area not in ("L1100400", "L1100000"):
            continue
        if str(rec.get("command")) not in ("1", "3", "7"):
            continue
        if warn_var not in ("3", "12"):
            continue
        active_by_var.setdefault(warn_var, []).append(rec)

    alerts: list[dict[str, Any]] = []
    for warn_var, recs in active_by_var.items():
        if len(recs) > 1:
            recs.sort(key=lambda r: (int(r.get("warnStress") or 0), 1 if r.get("areaCode") == "L1100400" else 0), reverse=True)
        rec = recs[0]
        kind = "cold" if warn_var == "3" else "heat"
        stress = str(rec.get("warnStress") or "0")
        level = ("한파" if kind == "cold" else "폭염") + ("경보" if stress == "1" else "주의보")
        starts_at = _parse_weather_time(rec.get("startTime")) or _parse_weather_time(rec.get("tmFc"))
        ends_at = _parse_weather_time(rec.get("endTime"))
        alerts.append(
            {
                "region_code": "11140",
                "kind": kind,
                "level": level,
                "starts_at": starts_at,
                "ends_at": ends_at,
                "fetched_at": fetched_at,
            }
        )
    return alerts


def _parse_weather_time(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y%m%d%H%M", "%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue
    return None

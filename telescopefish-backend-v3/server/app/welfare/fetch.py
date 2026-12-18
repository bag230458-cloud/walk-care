from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.welfare import config, parse


class FetchFailure(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _check_xml_error(xml_text: str) -> None:
    lowered = xml_text.lower()
    if "service_key_is_not_registered" in lowered or "service key is not registered" in lowered:
        raise FetchFailure("auth")
    if "limited_number_of_service_requests_exceeds" in lowered or "limited number" in lowered:
        raise FetchFailure("limit")
    if "no_openapi_service_error" in lowered:
        raise FetchFailure("upstream")
    code = _xml_result_code(xml_text)
    if code is not None and code not in ("0", "00", "03", "40"):
        raise FetchFailure("upstream")


def _xml_result_code(xml_text: str) -> str | None:
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return None
    node = root.find(".//resultCode")
    if node is None and root.tag == "resultCode":
        node = root
    if node is None or node.text is None:
        return None
    return node.text.strip()


def _params(**kwargs: Any) -> dict[str, Any]:
    return {key: value for key, value in kwargs.items() if value is not None and value != ""}


def _get(client: Any, url: str, params: dict[str, Any], *, xml_text: bool = True) -> httpx.Response:
    try:
        response = client.get(url, params=params, timeout=config.REQUEST_TIMEOUT_S)
        response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise FetchFailure("timeout") from exc
    except Exception as exc:
        raise FetchFailure("upstream") from exc
    if xml_text:
        try:
            _check_xml_error(response.text)
        except FetchFailure:
            raise
    return response


def _central_live(client: httpx.Client, key: str) -> dict[str, Any]:
    first = _get(
        client,
        config.CENTRAL_LIST_URL,
        _params(
            serviceKey=key, callTp="L", pageNo=1, numOfRows=100, lifeArray="006",
            srchKeyCode="003", orderBy="popular",
        ),
    )
    rows = parse.parse_central_list(first.text)
    import xml.etree.ElementTree as ET

    total = int(ET.fromstring(first.text).findtext("totalCount") or len(rows))
    page = 1
    while len(rows) < total and page < 10:
        page += 1
        resp = _get(
            client,
            config.CENTRAL_LIST_URL,
            _params(
                serviceKey=key, callTp="L", pageNo=page, numOfRows=100, lifeArray="006",
                srchKeyCode="003", orderBy="popular",
            ),
        )
        rows.extend(parse.parse_central_list(resp.text))
    by_id = {row["service_id"]: row for row in rows}
    detail_ids = list(dict.fromkeys([*config.CENTRAL_PRIORITY_IDS]))
    for service_id in detail_ids[:30]:
        if service_id not in by_id:
            continue
        resp = _get(
            client,
            config.CENTRAL_DETAIL_URL,
            _params(serviceKey=key, callTp="D", servId=service_id),
        )
        by_id[service_id] = parse.apply_central_detail(by_id[service_id], resp.text)
    return {"services": list(by_id.values())}


def _local_live(client: httpx.Client, key: str) -> dict[str, Any]:
    resp = _get(
        client,
        config.LOCAL_LIST_URL,
        _params(serviceKey=key, pageNo=1, numOfRows=100, lifeArray="006", ctpvNm="서울특별시", sggNm="중구"),
    )
    rows = parse.parse_local_list(resp.text)
    for row in rows:
        try:
            detail = _get(
                client,
                config.LOCAL_DETAIL_URL,
                _params(serviceKey=key, servId=row["service_id"]),
            )
            row.update(parse.apply_local_detail(row, detail.text))
        except FetchFailure:
            continue
    return {"services": rows}


def _facility_live(client: httpx.Client, key: str) -> dict[str, Any]:
    resp = _get(
        client,
        config.FACILITY_LIST_URL,
        _params(serviceKey=key, pageNo=1, numOfRows=200, jrsdSggCd="1114000000"),
    )
    rows = parse.parse_facility_list(resp.text)
    try:
        basic = _get(
            client,
            config.FACILITY_BASIC_URL,
            _params(serviceKey=key, pageNo=1, numOfRows=200, jrsdSggCd="1114000000"),
        )
        import xml.etree.ElementTree as ET

        by_name: dict[str, list[dict[str, Any]]] = {}
        for item in ET.fromstring(basic.text).iter("item"):
            rec = {child.tag: (child.text or "").strip() for child in item}
            if rec.get("fcltNm"):
                by_name.setdefault(rec["fcltNm"], []).append(rec)
        for row in rows:
            matches = by_name.get(row["name"], [])
            if len(matches) == 1:
                basic_rec = matches[0]
                address = (basic_rec.get("fcltAddr") or "").strip()
                detail = (basic_rec.get("fcltDtl_1Addr") or "").strip()
                row["address"] = (address + (" " + detail if detail else "")).strip() or None
                tel = (basic_rec.get("fcltTelNo") or "").strip()
                row["phone"] = tel if tel and tel != "000-0000" else None
    except FetchFailure:
        pass
    return {"places": rows}


def _meal_live(client: httpx.Client, key: str) -> dict[str, Any]:
    # The public meal API accepts up to 1000 rows per page and currently returns English tags.
    import xml.etree.ElementTree as ET

    rows: list[dict[str, Any]] = []
    fetched = 0
    total = None
    page = 1
    while page <= 20:
        resp = _get(
            client,
            config.MEAL_URL,
            _params(serviceKey=key, pageNo=page, numOfRows=1000, type="xml"),
        )
        root = ET.fromstring(resp.text)
        items = list(root.iter("item"))
        if total is None:
            try:
                total = int(root.findtext(".//totalCount") or 0) or None
            except ValueError:
                total = None
        fetched += len(items)
        for item in items:
            rec = {child.tag: (child.text or "").strip() for child in item}
            address = (
                rec.get("rdnmadr") or rec.get("lnmadr")
                or rec.get("소재지도로명주소") or rec.get("소재지지번주소") or ""
            )
            if not any(address.startswith(prefix) for prefix in config.MEAL_ADDRESS_PREFIXES):
                continue
            name = rec.get("fcltyNm") or rec.get("시설명") or ""
            if not name:
                continue
            phone = rec.get("phoneNumber") or rec.get("전화번호") or ""
            if phone in ("", "000-0000"):
                phone = None
            try:
                lat = float(rec.get("latitude") or rec.get("위도") or 0) or None
                lng = float(rec.get("longitude") or rec.get("경도") or 0) or None
            except ValueError:
                lat = lng = None
            end_date = rec.get("operCloseDate") or rec.get("운영종료일자")
            closed = False
            if end_date:
                try:
                    closed = datetime.fromisoformat(end_date[:10]).date() < datetime.now(timezone.utc).date()
                except ValueError:
                    closed = False
            rows.append(
                {
                    "kind": "meal",
                    "name": name,
                    "address": address or None,
                    "lat": lat,
                    "lng": lng,
                    "phone": phone,
                    "source_id": parse._meal_key(name, address),
                    "extra": {
                        "place": rec.get("mlsvPlace") or rec.get("급식장소") or None,
                        "target": rec.get("mlsvTrgt") or rec.get("급식대상") or None,
                        "days": rec.get("mlsvDate") or rec.get("급식요일") or None,
                        "time": rec.get("mlsvTime") or rec.get("급식시간") or None,
                        "closed": closed,
                    },
                }
            )
        if not items or len(items) < 1000 or (total is not None and fetched >= total):
            break
        page += 1
    return {"places": rows}


def _weather_live(client: httpx.Client, key: str) -> dict[str, Any]:
    today = datetime.now(timezone(timedelta(hours=9))).date()
    from_date = (today - timedelta(days=6)).strftime("%Y%m%d")
    to_date = today.strftime("%Y%m%d")
    records: list[dict[str, Any]] = []
    for area in ("L1100400", "L1100000"):
        for warning_type in ("3", "12"):
            try:
                resp = _get(
                    client,
                    config.WEATHER_URL,
                    _params(
                        serviceKey=key, pageNo=1, numOfRows=50, dataType="XML",
                        fromTmFc=from_date, toTmFc=to_date, areaCode=area, warningType=warning_type,
                    ),
                )
                records.extend(parse.parse_weather_items(resp.text))
            except FetchFailure as exc:
                if exc.code == "upstream" and "NO_DATA" in str(exc):
                    continue
                # empty/short body with result code 03 is normal; keep going
                continue
    fetched_at = datetime.now(timezone.utc).isoformat()
    return {"alerts": parse.compute_active_alerts(records, fetched_at=fetched_at)}


def fetch_live(source: str, key: str, client: httpx.Client | None = None) -> dict[str, Any]:
    if source == "provider":
        raise FetchFailure("use_command")
    own = client is None
    client = client or httpx.Client()
    try:
        if source == "central":
            return _central_live(client, key)
        if source == "local":
            return _local_live(client, key)
        if source == "facility":
            return _facility_live(client, key)
        if source == "meal":
            return _meal_live(client, key)
        if source == "weather":
            return _weather_live(client, key)
        raise FetchFailure("upstream")
    finally:
        if own:
            client.close()

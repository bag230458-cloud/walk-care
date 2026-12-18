from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx
import pytest

from app.core.errors import ApiError
from app.welfare import config, fetch, parse, service as welfare_service


def _assert_error(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"]["code"] == code


def test_sample_load_is_idempotent_and_serves_original_text(client, conn, login):
    first = welfare_service.load_samples(conn)
    conn.commit()
    counts_1 = conn.execute(
        "SELECT (SELECT count(*) AS n FROM welfare_services) AS services, "
        "(SELECT count(*) AS n FROM places) AS places, "
        "(SELECT count(*) AS n FROM cache_status) AS cache"
    ).fetchone()
    welfare_service.load_samples(conn)
    conn.commit()
    counts_2 = conn.execute(
        "SELECT (SELECT count(*) AS n FROM welfare_services) AS services, "
        "(SELECT count(*) AS n FROM places) AS places, "
        "(SELECT count(*) AS n FROM cache_status) AS cache"
    ).fetchone()
    assert counts_1 == counts_2
    assert counts_1["services"] == 134
    assert counts_1["cache"] == 6
    statuses = conn.execute("SELECT source, cache, count, fetched_at FROM cache_status ORDER BY source").fetchall()
    assert {row["source"]: row["cache"] for row in statuses} == {
        "central": "sample", "local": "sample", "provider": "sample",
        "facility": "sample", "meal": "sample", "weather": "sample",
    }

    headers = login("worker1")
    response = client.get("/api/v1/welfare/services?region=11140&target=노인", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["cache"] == "sample"
    assert data["fetched_at"] is not None
    assert data["next_cursor"] is None
    assert len(data["items"]) == 50

    all_matches = welfare_service.search_services(conn, "11140", target="노인", limit=200)
    ids = {item["service_id"] for item in all_matches}
    for expected in ("WLF00005567", "WLF00001155", "WLF00003191", "WLF00001093", "WLF00003248", "WLF00000103", "WLF00006237", "WLF00002518"):
        assert expected in ids

    detail = client.get("/api/v1/welfare/services/WLF00002518", headers=headers)
    assert detail.status_code == 200
    detail_json = detail.json()
    xml_root = ET.parse(config.SAMPLES_DIR / "local_welfare_detail.xml").getroot()
    assert detail_json["target"] == (xml_root.findtext("sprtTrgtCn") or "").strip()
    assert detail_json["has_detail"] is True
    assert isinstance(detail_json["apply"], list) and detail_json["apply"]
    assert isinstance(detail_json["contacts"], list) and detail_json["contacts"]

    no_detail = client.get("/api/v1/welfare/services/WLF00005567", headers=headers)
    assert no_detail.status_code == 200
    assert no_detail.json()["has_detail"] is False
    assert no_detail.json()["target"] is None
    assert client.get("/api/v1/welfare/services/NO_SUCH", headers=headers).status_code == 404

    alerts = client.get("/api/v1/weather/alerts?region=11140", headers=headers)
    assert alerts.status_code == 200
    alert_json = alerts.json()
    assert alert_json["items"] == []
    assert alert_json["cache"] == "sample"
    assert alert_json["fetched_at"] is not None

    # guardian cannot read worker/admin public-data endpoints
    _assert_error(client.get("/api/v1/welfare/services", headers=login("guardian1")), 403, "FORBIDDEN")
    _assert_error(client.get("/api/v1/places/nearby", headers=login("guardian1")), 403, "FORBIDDEN")
    assert client.get("/api/v1/welfare/services", headers=login("admin1")).status_code == 200


def test_places_nearby_filters_closed_and_keeps_coordinate_less(client, conn, login):
    welfare_service.load_samples(conn)
    conn.commit()
    headers = login("worker1")
    response = client.get("/api/v1/places/nearby?lat=37.56842&lng=127.0208&radius_m=1500&types=facility,meal", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["cache"] == "sample"
    items = data["items"]
    assert items
    assert all(item["kind"] in ("facility", "meal") for item in items)
    for item in items:
        if item["kind"] == "meal":
            assert not (item["extra"] or {}).get("closed")
            assert item["distance_m"] is not None and item["distance_m"] <= 1500
    # Coordinate-less facilities are not dropped; distance is null.
    coordinate_less = [item for item in items if item["kind"] == "facility" and item["lat"] is None]
    assert coordinate_less
    assert all(item["distance_m"] is None for item in coordinate_less)

    _assert_error(client.get("/api/v1/places/nearby?types=resource", headers=headers), 400, "VALIDATION")
    all_meals = welfare_service.search_places(conn, types=["meal"])
    assert all(not (item["extra"] or {}).get("closed") for item in all_meals)


def test_weather_alert_state_rules_are_parser_unit_tested():
    def rec(area, tm, command, stress=0, cancel="0", start="202612181200"):
        return {
            "areaCode": area, "warnVar": "3", "tmFc": tm, "command": command,
            "warnStress": str(stress), "cancel": cancel, "startTime": start,
        }

    assert parse.compute_active_alerts([rec("L1100400", "202612180600", "1"), rec("L1100400", "202612180900", "2")], fetched_at="x") == []
    active = parse.compute_active_alerts([rec("L1100400", "202612180600", "1", start="202612181200")], fetched_at="x")
    assert len(active) == 1 and active[0]["level"] == "한파주의보" and active[0]["kind"] == "cold"
    corrected = parse.compute_active_alerts([rec("L1100400", "202612180600", "1"), rec("L1100400", "202612180900", "6")], fetched_at="x")
    assert len(corrected) == 1
    cancelled = parse.compute_active_alerts([rec("L1100400", "202612180600", "1", cancel="1")], fetched_at="x")
    assert cancelled == []
    only_northwest = parse.compute_active_alerts([rec("L1100400", "202612180600", "1", stress=1)], fetched_at="x")
    assert only_northwest[0]["level"] == "한파경보"


def test_refresh_failures_preserve_existing_cache_and_never_leak_key(client, conn, login, monkeypatch):
    welfare_service.load_samples(conn)
    conn.commit()
    before = welfare_service.cache_meta(conn, ["central", "local"])
    count_before = conn.execute("SELECT count(*) AS n FROM welfare_services").fetchone()["n"]

    monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)
    admin_headers = login("admin1")
    response = client.post("/api/v1/admin/cache/refresh", json={"source": "central"}, headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["error"] == "no_key"
    assert data["count"] == 130
    assert data["cache"] == "sample"
    assert data["fetched_at"] == before["fetched_at"]
    assert conn.execute("SELECT count(*) AS n FROM welfare_services").fetchone()["n"] == count_before

    provider = client.post("/api/v1/admin/cache/refresh", json={"source": "provider"}, headers=admin_headers)
    assert provider.status_code == 200 and provider.json()["error"] == "use_command"
    _assert_error(client.post("/api/v1/admin/cache/refresh", json={"source": "bogus"}, headers=admin_headers), 400, "VALIDATION")
    _assert_error(client.post("/api/v1/admin/cache/refresh", json={"source": "central"}, headers=login("worker1")), 403, "FORBIDDEN")

    secret = "TESTKEY123"
    monkeypatch.setenv("DATA_GO_KR_KEY", secret)

    def fail_live(source, key, client=None):
        raise fetch.FetchFailure("timeout")

    monkeypatch.setattr(fetch, "fetch_live", fail_live)
    response = client.post("/api/v1/admin/cache/refresh", json={"source": "local"}, headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["error"] == "timeout"
    assert body["count"] == 4
    assert body["fetched_at"] == before["fetched_at"]
    assert secret not in response.text
    row = conn.execute("SELECT cache, count, fetched_at, error FROM cache_status WHERE source='local'").fetchone()
    conn.commit()
    assert row["cache"] == "sample" and row["error"] == "timeout"
    assert conn.execute("SELECT count(*) AS n FROM welfare_services").fetchone()["n"] == count_before


def test_live_collectors_validate_result_code_and_parse_english_meal_pages():
    seen = []

    def central_handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, text=(
            '<?xml version="1.0"?><wantedList><totalCount>1</totalCount><resultCode>0</resultCode>'
            '<servList><servId>WLF00003191</servId><servNm>노인맞춤돌봄서비스</servNm>'
            '<servDgst>요약</servDgst><lifeArray>노년</lifeArray></servList></wantedList>'
        ))

    with httpx.Client(transport=httpx.MockTransport(central_handler)) as client:
        data = fetch.fetch_live("central", "TESTKEY", client=client)
    assert len(data["services"]) == 1
    assert data["services"][0]["service_id"] == "WLF00003191"
    assert seen[0]["srchKeyCode"] == "003"
    assert seen[0]["callTp"] == "L"

    def error_handler(request):
        return httpx.Response(200, text='<wantedList><resultCode>10</resultCode><resultMessage>INVALID_REQUEST_PARAMETER_ERROR</resultMessage></wantedList>')

    with httpx.Client(transport=httpx.MockTransport(error_handler)) as client:
        with pytest.raises(fetch.FetchFailure) as exc:
            fetch.fetch_live("central", "TESTKEY", client=client)
    assert exc.value.code == "upstream"

    def meal_handler(request):
        page = int(request.url.params["pageNo"])
        assert request.url.params["numOfRows"] == "1000"
        items = []
        if page == 1:
            for i in range(1000):
                items.append(f"<item><fcltyNm>다른지역{i}</fcltyNm><rdnmadr>서울특별시 강남구 {i}</rdnmadr></item>")
        else:
            items.append(
                "<item><fcltyNm>참좋은친구들</fcltyNm><rdnmadr>서울특별시 중구 청파로427</rdnmadr>"
                "<phoneNumber></phoneNumber><mlsvPlace>1층식당</mlsvPlace><mlsvTrgt>어르신</mlsvTrgt>"
                "<mlsvTime>중식</mlsvTime><mlsvDate>월+화</mlsvDate><operCloseDate>2024-07-26</operCloseDate>"
                "<latitude>37.55</latitude><longitude>126.97</longitude></item>"
            )
        body = "".join(items)
        return httpx.Response(200, text=(
            '<response><header><resultCode>00</resultCode></header><body>'
            f'<totalCount>1281</totalCount><items>{body}</items></body></response>'
        ))

    with httpx.Client(transport=httpx.MockTransport(meal_handler)) as client:
        meals = fetch.fetch_live("meal", "TESTKEY", client=client)
    assert len(meals["places"]) == 1
    meal = meals["places"][0]
    assert meal["name"] == "참좋은친구들"
    assert meal["address"] == "서울특별시 중구 청파로427"
    assert meal["lat"] == 37.55 and meal["lng"] == 126.97
    assert meal["phone"] is None
    assert meal["extra"] == {"place": "1층식당", "target": "어르신", "days": "월+화", "time": "중식", "closed": True}

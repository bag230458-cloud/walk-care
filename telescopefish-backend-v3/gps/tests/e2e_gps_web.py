#!/usr/bin/env python3
"""스마트폰 크기 브라우저 E2E — 실제 iPhone/Android/핫스팟이 아니라 Chromium 모의 검증.

- Chromium(모바일 390×844, geolocation 권한·좌표 모의)에서 동의→전송→양발 연결→중단→재개→철회를 확인한다.
- HTTP(비보안 컨텍스트)로 접속한 경우 실제 GPS 대신 합성 위치 시험으로 연결되는지 확인한다.
- 실행: .venv/bin/python telescopefish-backend-v3/gps/tests/e2e_gps_web.py
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server.py"
SHOTS = ROOT / "verification"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
KEY = "local-test-key"
LAT, LNG, ACC = 37.5665, 126.9780, 12.0
checks = 0
failures: list[str] = []


def check(cond: bool, message: str) -> None:
    global checks
    checks += 1
    if cond:
        print("PASS", message)
    else:
        failures.append(message)
        print("FAIL", message)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            return ip if ip and not ip.startswith("127.") else None
    except Exception:
        return None


def now_ms() -> int:
    return int(time.time() * 1000)


def api(base: str, method: str, path: str, payload: dict | None = None, headers: dict | None = None) -> tuple[int, dict, str]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    h = {"Content-Type": "application/json"} if payload is not None else {}
    if headers:
        h.update(headers)
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            raw = res.read().decode("utf-8")
            return res.status, json.loads(raw), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return exc.code, json.loads(raw), raw


def post_sensor(base: str, dev: str, side: str, seq: int) -> None:
    rows = [[i * 20, 78, -21, 4052, 6, -20, 4, 1830, 240] for i in range(50)]
    body = {
        "device_id": dev, "side": side, "fw": "1.0.0", "boot": 424242, "hz": 50, "seq": seq,
        "t0_ms": now_ms() - 1000, "clock": "ntp", "rssi": -58, "samples": rows,
        "events": [{"type": "heel_strike", "t": 120}, {"type": "ball_load", "t": 260}, {"type": "toe_off", "t": 640}],
        "minute": None, "alert": None,
    }
    st, d, raw = api(base, "POST", "/api/v1/ingest/batch", body, {"X-Device-Key": KEY})
    if st != 200 or not d.get("stored"):
        raise RuntimeError(f"sensor post failed: {st} {raw[:120]}")


def wait_until(fn, timeout: float = 8.0, interval: float = 0.2, desc: str = "") -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(interval)
    print("WAIT TIMEOUT:", desc)
    return False


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    port = free_port()
    tmp = Path("/private/var/folders/cs/dn11w6ys0gd5r6vnbrj666d80000gn/T/opencode/gps")
    tmp.mkdir(parents=True, exist_ok=True)
    db = tmp / "e2e_gps.db"
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(str(db) + suffix).unlink()
        except FileNotFoundError:
            pass
    log_path = tmp / "e2e_gps_server.log"
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(SERVER), "--port", str(port), "--db", str(db), "--allow-synthetic", "--allow-insecure-phone-location",
         "--sensor-fresh-s", "15", "--location-live-fresh-s", "30", "--location-ttl-s", "300",
         "--min-send-interval-ms", "300"],
        stdout=log, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        if not wait_until(lambda: api(base, "GET", "/api/v1/health")[0] == 200, 8, 0.2, "server start"):
            raise RuntimeError("server did not start: " + log_path.read_text(encoding="utf-8", errors="replace"))

        with sync_playwright() as pw:
            launch_args = {"headless": True}
            if Path(CHROME).exists():
                launch_args["executable_path"] = CHROME
            browser = pw.chromium.launch(**launch_args)
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                locale="ko-KR", timezone_id="Asia/Seoul", permissions=["geolocation"],
                geolocation={"latitude": LAT, "longitude": LNG, "accuracy": ACC},
            )
            page = ctx.new_page()
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.goto(base + "/?elder=9", wait_until="domcontentloaded")
            check(wait_until(lambda: "확인 중" not in page.locator("#linkPill").inner_text(), 6, 0.2, "initial status"), "초기 상태 로드")
            check(page.locator("#notice").inner_text().find("보안 연결 확인됨") >= 0, "HTTPS/localhost 보안 컨텍스트 안내")
            check(page.locator("#syntheticBox").is_visible(), "테스트 서버에서 합성 위치 섹션 표시")
            check(page.locator("#startBtn").is_disabled(), "동의 체크 전 시작 버튼 비활성")
            check(not page.locator("#consentCheck").is_checked(), "초기 동의 체크 해제")
            check(not page.locator("#stopBtn").is_visible() and not page.locator("#withdrawBtn").is_visible(), "초기 중단·철회 버튼 숨김")
            check(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "390px 가로 넘침 없음(초기)")

            # 동의 체크 → 실제(모의) Geolocation 시작
            page.locator("#consentCheck").check()
            check(not page.locator("#startBtn").is_disabled(), "동의 체크 후 시작 버튼 활성")
            page.locator("#startBtn").click()
            check(wait_until(lambda: page.locator("#lastSentText").inner_text() != "—", 10, 0.2, "first location sent"), "모의 GPS 위치 첫 전송")
            st, status, raw = api(base, "GET", "/api/v1/gps/status?elder_id=9")
            check(st == 200 and status["consent"]["granted"] and status["collection"]["active"], "서버 동의·수집 활성")
            check(status["location"]["has_location"] and status["location"]["fresh"], "서버 위치 저장·최신")
            check("lat" not in status["location"] and "lng" not in status["location"], "상태 응답에 개인 좌표 없음")
            check(str(LAT) not in raw and str(LNG) not in raw and '"lat"' not in raw and '"lng"' not in raw, "상태 원문에 개인 좌표 없음")
            check("전송 중" in page.locator("#gpsPill").inner_text(), "GPS 상태 배지 ‘전송 중’")
            check(page.locator("#localCoordsText").inner_text() != "—", "현재 좌표 로컬 표시")

            # 양발 슬리퍼 50Hz·1초 묶음 수신 → 같은 대상자 연결
            post_sensor(base, "SL01-L", "L", 1)
            post_sensor(base, "SL01-R", "R", 1)
            check(wait_until(lambda: page.locator("#linkPill").inner_text() == "연결됨", 8, 0.25, "linked state"), "양발 센서 + 위치 연결됨")
            check(page.locator("#stateL").inner_text() == "정상" and page.locator("#stateR").inner_text() == "정상", "왼발·오른발 정상 표시")
            check(page.locator("#skewL").inner_text() != "—" and page.locator("#skewR").inner_text() != "—", "위치–양발 시각차 표시")
            check("50Hz 확인" in page.locator("#rateL").inner_text() and "50Hz 확인" in page.locator("#rateR").inner_text(), "50Hz·1초 묶음 확인 표시")
            check("SL01-L" in page.locator("#deviceL").inner_text() and "SL01-R" in page.locator("#deviceR").inner_text(), "좌우 기기 ID 표시")
            check(wait_until(lambda: page.locator("#nearbyList li").count() > 0, 8, 0.25, "nearby list"), "위치 기반 주변 시설 미리보기 표시")
            check("동의한 현재 위치 기준" in page.locator("#nearbyBasis").inner_text(), "주변 시설 기준 ‘동의한 현재 위치’")
            check("반경" in page.locator("#nearbyBasis").inner_text(), "주변 시설 반경 표시")
            check(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "390px 가로 넘침 없음(연결 상태)")
            page.screenshot(path=str(SHOTS / "e2e_mobile_connected.png"), full_page=True)

            # 일시 중단: 동의 유지, 수집만 중단, 위치는 TTL 내 추천에 사용 가능
            page.locator("#stopBtn").click()
            check(wait_until(lambda: "수집 중단" in page.locator("#collectionState").inner_text(), 6, 0.2, "collection stopped"), "전송 중단 → 서버 수집 중단 표시")
            st, status, _ = api(base, "GET", "/api/v1/gps/status?elder_id=9")
            check(not status["collection"]["active"] and status["consent"]["granted"], "중단 시 동의 유지·수집 비활성")
            check(status["link"]["state"] == "paused", "연결 상태 paused")
            check(page.locator("#startBtn").is_visible() and "재개" in page.locator("#startBtn").inner_text(), "일시 중단 후 ‘위치 전송 재개’ 버튼")

            # 재개
            page.locator("#startBtn").click()
            check(wait_until(lambda: api(base, "GET", "/api/v1/gps/status?elder_id=9")[1]["collection"]["active"], 6, 0.2, "collection resumed"), "위치 전송 재개")
            check(wait_until(lambda: page.locator("#linkPill").inner_text() == "연결됨", 8, 0.25, "linked after resume"), "재개 후 다시 연결됨")
            check("전송 중" in page.locator("#gpsPill").inner_text(), "재개 후 GPS 배지 ‘전송 중’")

            # 동의 철회: 저장 위치 삭제·동의 해제
            page.locator("#withdrawBtn").click()
            check(wait_until(lambda: "동의 전" in page.locator("#collectionState").inner_text(), 6, 0.2, "consent withdrawn"), "동의 철회 → 동의 전 상태")
            st, status, raw = api(base, "GET", "/api/v1/gps/status?elder_id=9")
            check(not status["consent"]["granted"] and not status["collection"]["active"], "철회 후 동의·수집 비활성")
            check(not status["location"]["has_location"], "철회 후 저장 위치 삭제")
            check(not page.locator("#consentCheck").is_checked() and page.locator("#localCoordsText").inner_text() == "—", "철회 후 체크 해제·로컬 좌표 지움")
            check(page.locator("#linkPill").inner_text() == "동의 전", "철회 후 연결 배지 ‘동의 전’")

            # 위치 정확도 저하(모의): 기준 초과 위치는 서버로 보내지 않고 안내
            page.locator("#consentCheck").check()
            page.locator("#startBtn").click()
            check(wait_until(lambda: page.locator("#lastSentText").inner_text() != "—", 10, 0.2, "restart for accuracy test"), "정확도 저하 시험용 재시작")
            ctx.set_geolocation({"latitude": LAT, "longitude": LNG + 0.0003, "accuracy": 250})
            # Playwright가 watcher를 깨우지 않으면 visibility 이벤트로 새 위치를 요청한다.
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            ok = wait_until(lambda: "정확도 낮음" in page.locator("#gpsMessage").inner_text(), 6, 0.25, "low accuracy message")
            if not ok:
                page.evaluate("window.dispatchEvent(new Event('focus'))")
                ok = wait_until(lambda: "정확도 낮음" in page.locator("#gpsMessage").inner_text(), 3, 0.25, "low accuracy message retry")
            check(ok, "정확도 저하(250m > 100m) 안내·전송 보류")
            page.locator("#withdrawBtn").click()
            wait_until(lambda: "동의 전" in page.locator("#collectionState").inner_text(), 6, 0.2, "withdraw after accuracy")

            check(len(page_errors) == 0, "페이지 예외 0건")
            if console_errors: print("CHROMIUM_CONSOLE_ERRORS:", console_errors[:3])
            check(len(console_errors) == 0, "콘솔 오류 0건")
            ctx.close()

            # 비보안 HTTP 접속(스마트폰이 http://<노트북 IP>:port 로 연 경우) → 실제 GPS 불가, 합성 위치로 시험
            ip = lan_ip()
            if ip:
                ctx2 = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, locale="ko-KR", timezone_id="Asia/Seoul")
                page2 = ctx2.new_page()
                errors2: list[str] = []
                page2.on("pageerror", lambda exc: errors2.append(str(exc)))
                page2.goto(f"http://{ip}:{port}/?elder=9", wait_until="domcontentloaded")
                check(wait_until(lambda: "확인 중" not in page2.locator("#linkPill").inner_text(), 6, 0.2, "insecure initial"), "HTTP(비보안) 페이지 로드")
                check(page2.evaluate("window.isSecureContext === false"), "LAN HTTP는 비보안 컨텍스트")
                check("실제 GPS를 사용할 수 없습니다" in page2.locator("#notice").inner_text(), "HTTP 접속 시 실제 GPS 불가 안내")
                page2.locator("#consentCheck").check()
                check(page2.locator("#startBtn").is_disabled(), "HTTP에서 실제 GPS 시작 버튼 비활성")
                check(not page2.locator("#synthSendBtn").is_disabled(), "HTTP에서 합성 위치 버튼 사용 가능")
                post_sensor(base, "SL01-L", "L", 2)
                post_sensor(base, "SL01-R", "R", 2)
                page2.locator("#synthSendBtn").click()
                check(wait_until(lambda: page2.locator("#locationBasis").inner_text() == "합성 위치(테스트)", 8, 0.25, "synthetic saved"), "합성 위치 전송·저장·테스트 전용 표시")
                st_syn, ctx_syn, _ = api(base, "GET", "/api/v1/gps/recommendation-context?elder_id=9")
                check(ctx_syn["location_basis"] == "none" and not ctx_syn["location_ready"] and ctx_syn.get("synthetic_location_excluded") is True, "합성 위치는 실제 추천 문맥에서 제외")
                check(wait_until(lambda: page2.locator("#linkPill").inner_text() == "연결됨", 8, 0.25, "synthetic linked"), "HTTP 합성 위치 + 양발 센서 연결됨")
                check("합성 테스트" in page2.locator("#gpsPill").inner_text(), "합성 테스트 배지")
                check(wait_until(lambda: page2.locator("#nearbyList li").count() > 0, 8, 0.25, "synthetic nearby"), "합성 위치로 주변 시설 미리보기")
                check("합성 위치 기준(테스트 전용)" in page2.locator("#nearbyBasis").inner_text(), "합성 위치 미리보기 기준 라벨")
                check("실제 추천 문맥에는 쓰지 않" in page2.locator("#nearbyMessage").inner_text(), "합성 위치 추천 제외 안내")
                check(page2.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "390px 가로 넘침 없음(합성 연결)")
                page2.screenshot(path=str(SHOTS / "e2e_http_synthetic.png"), full_page=True)
                check(len(errors2) == 0, "HTTP 합성 테스트 페이지 예외 0건")
                ctx2.close()
            else:
                print("SKIP LAN IP를 찾지 못해 HTTP 비보안 컨텍스트 시험을 건너뜀")
            browser.close()

        logs = log_path.read_text(encoding="utf-8", errors="replace")
        for forbidden in (str(LAT), str(LNG), KEY, "X-Device-Key"):
            check(forbidden not in logs, f"서버 로그에 민감값 없음({forbidden[:12]})")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        log.close()

    print(f"=== E2E: {checks} checks, {len(failures)} failures ===")
    for f in failures:
        print(" -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

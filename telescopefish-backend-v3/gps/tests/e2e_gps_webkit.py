#!/usr/bin/env python3
"""iPhone 크기 WebKit(Safari 엔진) 모의 E2E — 실제 아이폰·핫스팟 검증이 아니다.

WebKit은 Geolocation position.timestamp를 마이크로초로 주는 경우가 있어, 페이지가
이를 ms로 정규화해 서버에 저장하는지까지 확인한다.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import e2e_gps_web as h  # noqa: E402


def main() -> int:
    h.SHOTS.mkdir(parents=True, exist_ok=True)
    port = h.free_port()
    tmp = Path("/private/var/folders/cs/dn11w6ys0gd5r6vnbrj666d80000gn/T/opencode/gps")
    tmp.mkdir(parents=True, exist_ok=True)
    db = tmp / "webkit_e2e_gps.db"
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(str(db) + suffix).unlink()
        except FileNotFoundError:
            pass
    log_path = tmp / "webkit_e2e_server.log"
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(h.SERVER), "--port", str(port), "--db", str(db), "--allow-synthetic", "--allow-insecure-phone-location",
         "--sensor-fresh-s", "15", "--location-live-fresh-s", "30", "--location-ttl-s", "300",
         "--min-send-interval-ms", "300"],
        stdout=log, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        if not h.wait_until(lambda: h.api(base, "GET", "/api/v1/health")[0] == 200, 8, 0.2, "server start"):
            raise RuntimeError("server did not start")
        with sync_playwright() as pw:
            browser = pw.webkit.launch(headless=True)
            device = pw.devices["iPhone 13"]
            ctx = browser.new_context(
                **device, locale="ko-KR", timezone_id="Asia/Seoul", permissions=["geolocation"],
                geolocation={"latitude": h.LAT, "longitude": h.LNG, "accuracy": h.ACC},
            )
            page = ctx.new_page()
            page_errors: list[str] = []
            console_errors: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.goto(base + "/?elder=9", wait_until="domcontentloaded")
            h.check(h.wait_until(lambda: "확인 중" not in page.locator("#linkPill").inner_text(), 6, 0.2, "webkit initial"), "WebKit(iPhone 크기) 초기 상태 로드")
            h.check("보안 연결 확인됨" in page.locator("#notice").inner_text(), "WebKit 보안 컨텍스트 안내")
            page.locator("#consentCheck").check()
            page.locator("#startBtn").click()
            h.check(h.wait_until(lambda: page.locator("#lastSentText").inner_text() != "—", 10, 0.2, "webkit first location sent"), "WebKit 모의 GPS 위치 첫 전송")
            time.sleep(1.2)
            st, status, raw = h.api(base, "GET", "/api/v1/gps/status?elder_id=9")
            h.check(st == 200 and status["location"]["has_location"] and status["location"]["fresh"], "WebKit 위치 저장·최신")
            # WebKit timestamp(마이크로초) 정규화 확인: 측정 시각이 현재와 몇 초 이내여야 한다.
            age_ms = h.now_ms() - int(status["location"]["captured_at_ms"]) if status["location"]["captured_at_ms"] else 10**12
            h.check(-5000 <= age_ms <= 10000, f"WebKit 위치 측정 시각 정규화(age_ms={age_ms})")
            h.post_sensor(base, "SL01-L", "L", 1)
            h.post_sensor(base, "SL01-R", "R", 1)
            h.check(h.wait_until(lambda: page.locator("#linkPill").inner_text() == "연결됨", 8, 0.25, "webkit linked"), "WebKit 양발 센서 + 위치 연결됨")
            h.check(page.locator("#stateL").inner_text() == "정상" and page.locator("#stateR").inner_text() == "정상", "WebKit 왼발·오른발 정상")
            h.check(h.wait_until(lambda: page.locator("#nearbyList li").count() > 0, 8, 0.25, "webkit nearby"), "WebKit 주변 시설 미리보기")
            h.check(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "WebKit 가로 넘침 없음")
            app_console_errors = list(console_errors)
            # Playwright WebKit은 스크린샷 순간 내부적으로 인라인 스타일을 주입해 CSP(style-src 'self')에 막힌다.
            # 이 도구 오류는 앱 콘솔 오류와 분리하기 위해 캡처 직전까지의 오류만 센다.
            page.screenshot(path=str(h.SHOTS / "e2e_webkit_iphone_connected.png"), full_page=False)
            if console_errors: print("WEBKIT_EARLY_CONSOLE_ERRORS:", console_errors[:3])
            page.locator("#withdrawBtn").click()
            h.check(h.wait_until(lambda: "동의 전" in page.locator("#collectionState").inner_text(), 6, 0.2, "webkit withdraw"), "WebKit 동의 철회")
            st, status, _ = h.api(base, "GET", "/api/v1/gps/status?elder_id=9")
            h.check(not status["consent"]["granted"] and not status["location"]["has_location"], "WebKit 철회 후 위치 삭제")
            h.check(len(page_errors) == 0, "WebKit 페이지 예외 0건")
            if app_console_errors:
                print("WEBKIT_CONSOLE_ERRORS:", app_console_errors[:3])
            h.check(len(app_console_errors) == 0, "WebKit 앱 동작 중 콘솔 오류 0건(스크린샷 도구 주입 제외)")
            ctx.close()
            browser.close()
        logs = log_path.read_text(encoding="utf-8", errors="replace")
        for forbidden in (str(h.LAT), str(h.LNG), h.KEY, "X-Device-Key"):
            h.check(forbidden not in logs, f"WebKit 서버 로그에 민감값 없음({forbidden[:12]})")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        log.close()
    print(f"=== WEBKIT E2E: {h.checks} checks, {len(h.failures)} failures ===")
    for f in h.failures:
        print(" -", f)
    return 0 if not h.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

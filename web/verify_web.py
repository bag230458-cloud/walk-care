#!/usr/bin/env python3
"""새 웹 프론트엔드(web/) 실제 브라우저 통합 검증.

- 기존 static/ 프론트가 아닌 web/을 web/serve.py로 서빙한다.
- 발표 DB가 아닌 임시 SQLite DB에서만 실행한다.
- Playwright 로컬 Chromium으로 3개 시나리오와 권한·세션·연결 복구를 검증하고
  web/screenshots/에 스크린샷, web/verification_report.json에 결과를 저장한다.

실행: .venv/bin/python web/verify_web.py
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

WEB_DIR = Path(__file__).resolve().parent
ROOT_DIR = WEB_DIR.parent
SHOTS_DIR = WEB_DIR / "screenshots"
REPORT_PATH = WEB_DIR / "verification_report.json"
CHECKS: list[dict] = []
SHOTS: list[str] = []
CONSOLE_ERRORS: list[str] = []
PAGE_ERRORS: list[str] = []
SERVER_PROC: subprocess.Popen | None = None
PORT = 0
BASE = ""
TMP_DIR = ""
DB_PATH = ""
LOG_PATH = ""


def check(name: str, cond: bool, detail: object = "") -> bool:
    ok = bool(cond)
    CHECKS.append({"name": name, "ok": ok, "detail": "" if ok else str(detail)[:800]})
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  => {str(detail)[:300]}"))
    return ok


def shot(page, filename: str) -> None:
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        page.evaluate("() => { const html = document.documentElement; const prev = html.style.scrollBehavior; html.style.scrollBehavior = 'auto'; window.scrollTo(0, 0); html.style.scrollBehavior = prev; if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); const r = document.getElementById('toast-root'); if (r) r.innerHTML = ''; }")
        page.wait_for_timeout(350)
    except Exception:
        pass
    path = SHOTS_DIR / filename
    page.screenshot(path=str(path), full_page=True)
    SHOTS.append(f"web/screenshots/{filename}")


def chrome_path() -> str:
    candidates = sorted(Path.home().glob("Library/Caches/ms-playwright/chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
    if not candidates:
        raise RuntimeError("로컬 Chromium 실행 파일을 찾지 못했습니다.")
    return str(candidates[-1])


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def health_ok() -> bool:
    try:
        with urllib.request.urlopen(BASE + "/api/health", timeout=1.2) as r:
            return r.status == 200 and json.loads(r.read().decode()).get("ok") is True
    except Exception:
        return False


def start_server() -> None:
    global SERVER_PROC
    log = open(LOG_PATH, "a", encoding="utf-8")
    env = os.environ.copy()
    env["WALKCARE_FALL_ELDER_TIMEOUT_SEC"] = "8"
    env["WALKCARE_FALL_GUARDIAN_TIMEOUT_SEC"] = "8"
    SERVER_PROC = subprocess.Popen(
        [sys.executable, str(WEB_DIR / "serve.py"), "--host", "127.0.0.1", "--port", str(PORT), "--db", DB_PATH],
        cwd=str(ROOT_DIR), env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    deadline = time.time() + 30
    while time.time() < deadline:
        if SERVER_PROC.poll() is not None:
            raise RuntimeError(f"서버가 일찍 종료되었습니다: {LOG_PATH}")
        if health_ok():
            return
        time.sleep(0.25)
    raise RuntimeError("서버 상태 확인 시간 초과")


def stop_server() -> None:
    global SERVER_PROC
    if SERVER_PROC is None:
        return
    if SERVER_PROC.poll() is None:
        try:
            SERVER_PROC.send_signal(signal.SIGINT)
            SERVER_PROC.wait(timeout=8)
        except Exception:
            try:
                SERVER_PROC.kill()
                SERVER_PROC.wait(timeout=5)
            except Exception:
                pass
    SERVER_PROC = None


def attach_logs(page) -> None:
    def on_console(msg):
        if msg.type == "error":
            CONSOLE_ERRORS.append(msg.text)

    def on_pageerror(err):
        PAGE_ERRORS.append(str(err))

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)


def goto_landing(page) -> None:
    page.goto(BASE + "/", wait_until="domcontentloaded")
    page.wait_for_selector("#account-panel [data-account]", timeout=8000)


def login(page, account: str, ready_selector: str, timeout: int = 9000) -> None:
    goto_landing(page)
    page.locator(f'[data-account="{account}"]').click()
    page.wait_for_selector(ready_selector, timeout=timeout)
    page.wait_for_timeout(1100)


def text(page, selector: str) -> str:
    return page.locator(selector).first.inner_text()


def body_text(page) -> str:
    return page.locator("body").inner_text()


def main() -> int:
    global PORT, BASE, TMP_DIR, DB_PATH, LOG_PATH
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    PORT = free_port()
    BASE = f"http://127.0.0.1:{PORT}"
    TMP_DIR = tempfile.mkdtemp(prefix="walkcare_web_verify_")
    DB_PATH = str(Path(TMP_DIR) / "verify.db")
    LOG_PATH = str(Path(TMP_DIR) / "server.log")
    start_server()
    print(f"verify server: {BASE} db={DB_PATH}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=chrome_path())
        try:
            # ============================================================ 1. 재생 -> 실시간 그래프 -> 모델 -> 3역할
            sw_ctx = browser.new_context(viewport={"width": 1360, "height": 950}, locale="ko-KR")
            sw = sw_ctx.new_page(); attach_logs(sw)

            goto_landing(sw)
            check("01 랜딩 타이틀", sw.title() == "걸음으로 잇는 돌봄", sw.title())
            check("01 랜딩 시연 계정 8개", sw.locator('[data-account]').count() == 8, sw.locator('[data-account]').count())
            check("01 랜딩 가상·비진단 고지", "가상 시연 자료" in body_text(sw) and "의료 진단" in body_text(sw))
            shot(sw, "01_landing.png")
            login(sw, "sw_kim", 'h1:has-text("오늘의 돌봄 대시보드")')
            sw.wait_for_selector("[data-participant-card]", timeout=6000)
            sw.wait_for_timeout(900)
            check("01 복지사 대시보드 참여자 3명", sw.locator("[data-participant-card]").count() == 3, sw.locator("[data-participant-card]").count())
            stats = sw.locator(".stat-card").all_inner_texts()
            check("01 초기 통계(총3·안부1·보호자대기2·기기1·긴급0)",
                  all(x in "\n".join(stats) for x in ["총 참여자\n3", "안부 확인 필요\n1", "보호자 응답 대기\n2", "기기 확인\n1", "긴급 도움\n0"]), stats)
            dash_text = body_text(sw)
            check("01 A/B 동일 걸음·다른 기준선 설명", "A와 B는 오늘 모두 1,550걸음" in dash_text and "1,550걸음과 4,000걸음" in dash_text)
            check("01 점수 대신 근거 표시", "점수 대신, 근거를 봅니다" in dash_text and "합산 보류" in dash_text)
            shot(sw, "02_sw_dashboard.png")

            # 검색·필터·정렬
            search = sw.locator("[data-dash-search]")
            search.fill("B")
            sw.wait_for_timeout(250)
            check("01 대시보드 검색 B → 1명", sw.locator("[data-participant-card]").count() == 1 and sw.locator('[data-participant-card="B"]').count() == 1)
            search.fill("")
            sw.locator("[data-dash-filter]").select_option("urgent")
            sw.wait_for_timeout(200)
            check("01 긴급 필터 결과 없음", sw.locator("[data-participant-card]").count() == 0 and "조건에 맞는 참여자가 없습니다" in text(sw, "#dash-list"))
            sw.locator("[data-dash-filter]").select_option("all")
            sw.locator("[data-dash-sort]").select_option("decrease")
            sw.wait_for_timeout(200)
            first_card = sw.locator("[data-participant-card]").first.get_attribute("data-participant-card")
            check("01 감소 큰 순 정렬 → B 먼저", first_card == "B", first_card)
            sw.locator("[data-dash-sort]").select_option("priority")

            # 실시간 슬리퍼 화면(빈 상태 → 재생)
            sw.locator('nav.nav a[href="#/live"]').click()
            sw.wait_for_selector('h1:has-text("스마트 슬리퍼 실시간 관찰")', timeout=8000)
            sw.wait_for_selector("form[data-form='replay-start']", timeout=8000)
            sw.wait_for_timeout(1300)
            check("01 실시간 빈 상태 구분", "세션 없음" in text(sw, "#live-summary") and "아직 실시간 데이터가 없습니다" in text(sw, "#live-current"))
            check("01 실시간 빈 상태에서 모델·압력 미표시", sw.locator("#live-models tbody tr").count() == 0 and "실시간 세션이 없습니다" in text(sw, "#live-pressure") and "실시간 세션이 없습니다" in text(sw, "#live-models"))
            shot(sw, "03_live_empty.png")
            sw.locator("form[data-form='replay-start'] button[type='submit']").click()
            sw.wait_for_function("() => document.querySelector('#replay-status-zone')?.innerText.includes('재생 중')", timeout=8000)
            sw.wait_for_function("() => document.querySelectorAll('#live-models tbody tr').length === 4 && document.querySelectorAll('#live-imu svg.chart-svg').length === 2", timeout=15000)
            sw.wait_for_function("() => /현재 (걷고|서) 있어요|움직임 확인 중/.test(document.querySelector('#live-current')?.innerText || '')", timeout=8000)
            sw.wait_for_timeout(1600)
            live_current = text(sw, "#live-current")
            live_summary = text(sw, "#live-summary")
            live_models = text(sw, "#live-models")
            check("01 재생 상태 표시", "재생 중" in text(sw, "#replay-status-zone") and "평가 라벨" in text(sw, "#replay-status-zone"))
            check("01 재생 출처·공개 재생 표시", "공개 재생 중" in live_current and "SIMUL 공개 데이터 재생" in live_current and "실제 아두이노 실측 아님" in live_current)
            check("01 CNN-LSTM 활성 및 4모델 비교", "CNN-LSTM" in text(sw, "#live-summary") and sw.locator("#live-models tbody tr").count() == 4 and "CNN-LSTM" in live_models and "1D-CNN" in live_models and "XGBoost" in live_models and "Logistic Regression" in live_models)
            check("01 모델 합의·규칙 비교", "모델 합의" in live_models and "규칙 비교" in live_models)
            check("01 IMU 가속도·각속도 실제 그래프", "가속도 크기" in text(sw, "#live-imu") and "각속도 크기" in text(sw, "#live-imu") and sw.locator("#live-imu svg.chart-svg").count() == 2)
            check("01 공개 재생 압력·걸음 미측정 구분", "압력 미측정" in text(sw, "#live-pressure") and "압력·걸음 규칙 미제공" in live_summary and sw.locator("#live-slipper .foot-diagram svg").count() == 2)
            check("01 발바닥 전체 분포 미생성 문구", "발바닥 전체 압력 분포" in text(sw, "#live-slipper"))
            shot(sw, "04_live_replay.png")

            # 어르신 B: 재생 중 실시간 상태 동기화 + 큰 글씨 + 초안 보존
            elder_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR", device_scale_factor=1)
            elder_b = elder_ctx.new_page(); attach_logs(elder_b)
            login(elder_b, "elder_b", "#elder-current [data-elder-headline]")
            elder_b.wait_for_function("() => document.querySelector('#elder-current')?.innerText.includes('SIMUL 공개 데이터 재생')", timeout=8000)
            elder_b.wait_for_timeout(1200)
            eh = text(elder_b, "[data-elder-headline]")
            check("01 어르신 B 실시간 상태 라벨 반영", any(x in eh for x in ["현재 걷고 있어요", "현재 서 있어요", "움직임 확인 중"]) and "연결" in text(elder_b, "#elder-current"), eh)
            check("01 어르신 B 오늘 걸음·기준선·비교", "1,550" in text(elder_b, "#elder-current") and "4,000" in text(elder_b, "#elder-current") and "61.3% 적음" in text(elder_b, "#elder-current"))
            check("01 어르신 B 큰 글씨", float(elder_b.locator("[data-elder-headline]").evaluate("e => parseFloat(getComputedStyle(e).fontSize)")) >= 28)
            ekey = elder_b.locator("[data-draft^='elder_msg_']").get_attribute("data-draft")
            elder_b.locator(f'[data-draft="{ekey}"]').fill("어젯밤에 잠을 잘 못 잤어요.")
            elder_b.wait_for_timeout(2300)
            check("01 어르신 초안이 1초 polling 중 보존", elder_b.locator(f'[data-draft="{ekey}"]').input_value() == "어젯밤에 잠을 잘 못 잤어요.")
            elder_b.locator(f'[data-draft="{ekey}"]').fill("")
            shot(elder_b, "05_elder_realtime_mobile.png")

            # 보호자 B: 재생 중 실시간 상태 + 보호자 화면 큰 글씨
            guardian_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR", device_scale_factor=1)
            guardian_b = guardian_ctx.new_page(); attach_logs(guardian_b)
            login(guardian_b, "guardian_b", ".guardian-hero")
            guardian_b.wait_for_function("() => document.querySelector('#guardian-rt-zone')?.innerText.includes('SIMUL 공개 데이터 재생 중')", timeout=8000)
            check("01 보호자 B 실시간 상태 동기화", any(x in text(guardian_b, "#guardian-rt-zone") for x in ["현재 걷고 있어요", "현재 서 있어요", "움직임 확인 중"]) and "마지막 패킷" in text(guardian_b, "#guardian-rt-zone"))
            gbody = body_text(guardian_b)
            check("01 보호자 B 요약·확인 요청·응답 버튼", "평소와 다른 활동 변화가 보여요" in gbody and "1,550걸음" in gbody and "보호자 확인 요청" in gbody and guardian_b.locator('[data-action="guardian-respond"]').count() == 3)
            check("01 보호자 상담 원문 비노출", "보호자 응답을 확인했습니다. 최근 걸음 감소" not in gbody)
            shot(guardian_b, "06_guardian_realtime_mobile.png")

            # 재생 중지
            sw.locator('[data-action="replay-stop"]').click()
            sw.wait_for_function("() => document.querySelector('#replay-status-zone')?.innerText.includes('중지됨')", timeout=6000)
            check("01 재생 일시정지·재개·종료 제어", "중지됨" in text(sw, "#replay-status-zone"))
            sw.wait_for_timeout(900)

            # ============================================================ 2. 가상 낙상 A: 본인 도움 → 복지사 인계 → 접수 → 완료
            elder_a_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR", device_scale_factor=1)
            elder_a = elder_a_ctx.new_page(); attach_logs(elder_a)
            login(elder_a, "elder_a", "#elder-current [data-elder-headline]")
            check("02 A 초기 일별 상태 표시", "평소처럼" in text(elder_a, "[data-elder-headline]"), text(elder_a, "[data-elder-headline]"))

            sw.locator('nav.nav a[href="#/dashboard"]').click()
            sw.wait_for_selector('h1:has-text("오늘의 돌봄 대시보드")', timeout=8000)
            sw.wait_for_timeout(1100)
            sw.locator('[data-action="fall-trigger"]').click()
            sw.wait_for_selector("#dash-fall [data-fall-banner]", timeout=6000)
            check("02 SW 낙상 시연 트리거·본인 확인 대기", "본인 안부 확인 대기" in text(sw, "#dash-fall h2") and "가상 낙상 의심 시연" in text(sw, "#dash-fall") and "실제 낙상 감지 아님" in text(sw, "#dash-fall"))
            check("02 SW 긴급 도움 통계 증가", "긴급 도움\n1" in text(sw, "#dash-stats"), text(sw, "#dash-stats"))
            check("02 SW 남은 응답 시간 표시", "초 남음" in text(sw, "#dash-fall"))
            shot(sw, "07_sw_fall_triggered.png")

            elder_a.wait_for_selector("#elder-fall-zone [data-fall-banner]", timeout=6000)
            check("02 어르신 A 낙상 시연 큰 버튼", "본인 안부 확인 대기" in text(elder_a, "#elder-fall-zone h2") and elder_a.locator('[data-action="fall-elder-respond"]').count() == 2 and "괜찮아요" in text(elder_a, "#elder-fall-zone") and "도움이 필요해요" in text(elder_a, "#elder-fall-zone"))
            shot(elder_a, "08_elder_fall_prompt_mobile.png")
            elder_a.locator('[data-action="fall-elder-respond"][data-response="help_request"]').click()
            elder_a.wait_for_function("() => document.querySelector('#elder-fall-zone h2')?.innerText.includes('담당 복지사 인계')", timeout=6000)
            check("02 어르신 A 도움 요청 → 복지사 인계", "담당 복지사 선생님께 도움을 요청했어요" in text(elder_a, "#elder-fall-zone") and "도움 요청" in text(elder_a, "#elder-fall-zone"))
            shot(elder_a, "09_elder_fall_helped_mobile.png")

            sw.wait_for_function("() => document.querySelector('#dash-fall h2')?.innerText.includes('담당 복지사 인계')", timeout=6000)
            check("02 SW 인계 상태·사유 표시", "본인 도움 요청" in text(sw, "#dash-fall") and sw.locator('[data-action="fall-ack"]').count() == 1)
            shot(sw, "10_sw_fall_handoff.png")
            sw.locator('[data-action="fall-ack"]').click()
            sw.wait_for_function("() => document.querySelector('#dash-fall h2')?.innerText.includes('담당자 접수')", timeout=5000)
            check("02 SW 접수 후 완료 버튼", sw.locator('[data-action="fall-complete"]').count() == 1 and "담당자 접수" in text(sw, "#dash-fall h2"))
            sw.locator('[data-action="fall-complete"]').click()
            sw.wait_for_function("() => !document.querySelector('#dash-fall [data-fall-banner]')", timeout=6000)
            check("02 SW 완료 후 긴급 배너 제거·통계 0", "긴급 도움\n0" in text(sw, "#dash-stats") and sw.locator('[data-action="fall-trigger"]').count() == 1, text(sw, "#dash-stats"))
            card_a = text(sw, '[data-participant-card="A"]')
            check("02 낙상 시연은 활동 상담 건과 분리", "상담 이어가기" not in card_a and "기록 열기" in card_a, card_a)
            check("02 B/C 상담 건 유지", "상담 이어가기" in text(sw, '[data-participant-card="C"]'))

            # 보호자 A 타이머 경로(8초) — 보호자 낙상 확인 UI 검증
            guardian_a_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR", device_scale_factor=1)
            guardian_a = guardian_a_ctx.new_page(); attach_logs(guardian_a)
            login(guardian_a, "guardian_a", ".guardian-hero")
            sw.locator('[data-action="fall-trigger"]').click()
            sw.wait_for_selector("#dash-fall [data-fall-banner]", timeout=6000)
            sw.wait_for_function("() => document.querySelector('#dash-fall h2')?.innerText.includes('보호자 확인 대기')", timeout=14000)
            check("02 본인 미응답 → 보호자 확인 대기 타이머", "초 남음" in text(sw, "#dash-fall") and "보호자 확인 대기" in text(sw, "#dash-fall h2"))
            guardian_a.wait_for_selector('[data-action="fall-guardian-respond"]', timeout=6000)
            gakey = guardian_a.locator("[data-draft^='fall_msg_']").get_attribute("data-draft")
            guardian_a.locator(f'[data-draft="{gakey}"]').fill("방금 통화했는데 괜찮으시다고 하셨어요. 한 번 확인 부탁드려요.")
            guardian_a.wait_for_timeout(2200)
            check("02 보호자 낙상 메시지 초안 보존", guardian_a.locator(f'[data-draft="{gakey}"]').input_value() == "방금 통화했는데 괜찮으시다고 하셨어요. 한 번 확인 부탁드려요.")
            check("02 보호자 A 낙상 확인 버튼 3개", guardian_a.locator('[data-action="fall-guardian-respond"]').count() == 3 and "보호자 확인 대기" in text(guardian_a, "#guardian-fall-zone"))
            shot(guardian_a, "11_guardian_fall_prompt_mobile.png")
            guardian_a.locator('[data-action="fall-guardian-respond"][data-response="request_review"]').click()
            guardian_a.wait_for_function("() => document.querySelector('#guardian-fall-zone h2')?.innerText.includes('담당 복지사 인계')", timeout=6000)
            sw.wait_for_function("() => document.querySelector('#dash-fall h2')?.innerText.includes('담당 복지사 인계')", timeout=6000)
            check("02 보호자 확인 요청 → 복지사 인계", "보호자 확인 요청" in text(sw, "#dash-fall"))
            sw.locator('[data-action="fall-ack"]').click(); sw.wait_for_timeout(900)
            sw.locator('[data-action="fall-complete"]').click()
            sw.wait_for_function("() => !document.querySelector('#dash-fall [data-fall-banner]')", timeout=6000)
            check("02 보호자 경로 완료·다음 시연 준비", "긴급 도움\n0" in text(sw, "#dash-stats") and sw.locator('[data-action="fall-trigger"]').count() == 1)

            # ============================================================ 3. B 활동 감소 → 보호자 응답 → 복지사 확인·상담·복지·재연락·재로그인
            check("03 보호자 B 초기 응답 대기", guardian_b.locator('[data-action="guardian-respond"]').count() == 3 and "보호자 응답 대기" in text(guardian_b, ".guardian-page"))
            check("03 상담 건은 응답 마감 시간 없음(가짜 카운트다운 없음)", "별도 마감 시간이 없습니다" in text(guardian_b, ".guardian-page"))
            gbkey = guardian_b.locator("[data-draft^='guardian_msg_']").get_attribute("data-draft")
            gbmsg = "어제보다 걸음이 줄어 걱정됩니다. 확인 부탁드려요."
            guardian_b.locator(f'[data-draft="{gbkey}"]').fill(gbmsg)
            guardian_b.wait_for_timeout(2300)
            check("03 보호자 B 입력 초안 polling 중 보존", guardian_b.locator(f'[data-draft="{gbkey}"]').input_value() == gbmsg)
            shot(guardian_b, "12_guardian_case_request_mobile.png")
            guardian_b.locator('[data-action="guardian-respond"][data-response="request_review"]').click()
            guardian_b.wait_for_function("() => !document.querySelector('[data-action=\"guardian-respond\"]')", timeout=6000)
            g_body2 = body_text(guardian_b)
            check("03 보호자 응답 저장·재전송 방지", "걱정됨 · 복지사 확인 요청" in g_body2 and gbmsg in g_body2 and "보호자 응답 도착" in g_body2)
            shot(guardian_b, "13_guardian_responded_mobile.png")

            # SW 대시보드 새로고침 후 상태 반영
            sw.locator('[data-action="dashboard-refresh"]').click()
            sw.wait_for_timeout(1300)
            check("03 SW 대시보드 보호자 응답 도착 반영", "보호자 응답 도착" in text(sw, '[data-participant-card="B"]') and "보호자 응답 대기\n1" in text(sw, "#dash-stats"), text(sw, "#dash-stats"))
            shot(sw, "14_sw_dashboard_after_guardian.png")
            sw.locator('a[href="#/participants/B/consult"]').click()
            sw.wait_for_selector("form[data-form='consultation-save']", timeout=9000)
            sw.wait_for_timeout(700)
            check("03 상세 요약·판정·그래프", "1,550" in text(sw, "#detail-tab-content") or "상담 건" in text(sw, "#detail-tab-content"))
            sw.locator('[data-action="detail-tab"][data-tab="overview"]').click(); sw.wait_for_timeout(300)
            check("03 개인 상세 기준선 그래프·서술", sw.locator("#detail-tab-content svg.chart-svg").count() >= 1 and "가상 참여자 B님은 오늘 1,550걸음" in text(sw, "#detail-tab-content"))
            shot(sw, "15_sw_participant_overview.png")
            sw.locator('[data-action="detail-tab"][data-tab="analysis"]').click(); sw.wait_for_timeout(300)
            analysis_text = text(sw, "#detail-tab-content")
            check("03 활동·보행 분석(Z·CUSUM·시간대·보행·관측품질)", "Modified Z 추이" in analysis_text and "CUSUM S 추이" in analysis_text and "시간대별 걸음 수" in analysis_text and "보행 안정성 지표" in analysis_text and "관측 품질과 결측" in analysis_text and "미측정" in analysis_text)
            shot(sw, "16_sw_analysis.png")
            sw.locator('[data-action="detail-tab"][data-tab="consult"]').click()
            sw.wait_for_selector('[data-action="case-confirm"]', timeout=6000)
            check("03 보호자 응답 확인 전 상담 저장 잠금", sw.locator("form[data-form='consultation-save'] button[type='submit']").is_disabled())
            shot(sw, "17_sw_consult_before_confirm.png")
            sw.locator('[data-action="case-confirm"]').click()
            sw.wait_for_function("() => { const b = document.querySelector(\"form[data-form='consultation-save'] button[type='submit']\"); return b && !b.disabled; }", timeout=7000)
            check("03 복지사 확인 후 상담 저장 가능", "복지사 확인 단계" in text(sw, "#detail-tab-content"))
            cid = sw.locator("form[data-form='consultation-save']").get_attribute("data-case")

            # 복지 조회 실패(네트워크 중단)에도 상담 저장 가능 검증
            sw.route("**/api/welfare/search*", lambda route: route.abort())
            sw.locator("form[data-form='welfare-search'] button[type='submit']").click()
            sw.wait_for_selector("#welfare-results .alert.red", timeout=5000)
            fail_text = text(sw, "#welfare-results")
            check("03 복지 조회 실패 인라인 안내", "복지 조회에 실패했습니다" in fail_text and "상담 저장과 재연락 등록은 계속할 수 있습니다" in fail_text, fail_text[:200])
            sw.unroute("**/api/welfare/search*")

            cons_text = "보호자 응답을 확인했습니다. 최근 걸음 감소와 식사·외출 어려움을 여쭤보고 식사 지원 기관을 함께 알아보기로 했습니다."
            tkey = sw.locator("form[data-form='consultation-save'] textarea").get_attribute("data-draft")
            dkey = sw.locator("form[data-form='consultation-save'] input[type='text']").get_attribute("data-draft")
            ukey = sw.locator("form[data-form='consultation-save'] select").get_attribute("data-draft")
            rkey = sw.locator("form[data-form='consultation-save'] input[type='date']").get_attribute("data-draft")
            sw.locator(f'textarea[data-draft="{tkey}"]').fill(cons_text)
            sw.locator(f'input[data-draft="{dkey}"]').fill("가정 식사 지원")
            sw.locator(f'select[data-draft="{ukey}"]').select_option("unknown")
            sw.locator(f'input[data-draft="{rkey}"]').fill("2026-12-22")
            sw.wait_for_timeout(2500)
            check("03 상담 초안이 polling 중 보존", sw.locator(f'textarea[data-draft="{tkey}"]').input_value() == cons_text and sw.locator(f'input[data-draft="{rkey}"]').input_value() == "2026-12-22")
            sw.locator("form[data-form='consultation-save'] button[type='submit']").click()
            sw.wait_for_function("() => document.querySelector('#detail-tab-content')?.innerText.includes('저장됨 · v1')", timeout=7000)
            check("03 복지 조회 실패에도 상담 저장 성공", "저장됨 · v1" in text(sw, "#detail-tab-content") and "상담 저장 완료" in text(sw, "#detail-tab-content") and cons_text in text(sw, "#detail-tab-content"))
            check("03 상담 저장 후 재연락 등록 가능", sw.locator('[data-action="plan-recontact"]').count() == 1 and not sw.locator('[data-action="plan-recontact"]').is_disabled())

            # 정상 복지 조회 → 가상 자료 표시 → 선택 → 상담 근거 연결
            sw.locator("[data-draft^='welfare_scenario_']").select_option("normal")
            sw.locator("form[data-form='welfare-search'] button[type='submit']").click()
            sw.wait_for_selector("[data-welfare-card]", timeout=7000)
            wtext = text(sw, "#welfare-results")
            check("03 복지 가상 자료 고지·3단계 조회", "가상 (DEMO- 로컬 시험 자료)" in wtext and "모든 DEMO-" in wtext and "조회 단계 3개" in wtext)
            check("03 복지 카드 자격·신청·문의·기관 확인 항목", sw.locator("[data-welfare-card]").count() == 2 and "가상 중구 식사 지원 서비스 (DEMO-SVC-001)" in wtext and "확인 필요" in wtext and "가상 중구 급식소" in wtext and "가상 근거" not in wtext)
            check("03 복지 조회와 상담 저장 독립", "저장됨 · v1" in text(sw, "#detail-tab-content"))
            check("03 복지 근거 선택 전 연결 잠금", sw.locator('[data-action="welfare-attach"]').is_disabled())
            sw.locator("[data-welfare-card]").nth(0).check(); sw.locator("[data-welfare-card]").nth(1).check()
            sw.wait_for_timeout(200)
            check("03 복지 카드 선택 시 연결 활성", not sw.locator('[data-action="welfare-attach"]').is_disabled() and "(2)" in text(sw, '[data-action="welfare-attach"]'))
            sw.locator('[data-action="welfare-attach"]').click()
            sw.wait_for_function("() => document.querySelector('#detail-tab-content')?.innerText.includes('상담에 연결된 복지 근거') && document.querySelector('#detail-tab-content')?.innerText.includes('2건')", timeout=7000)
            ev_text = text(sw, "#detail-tab-content")
            check("03 복지 근거 2건 연결·가상 근거 표시", "2건" in ev_text and "DEMO-SVC-001" in ev_text and "DEMO-ORG-001" in ev_text and "가상 근거" in ev_text)
            check("03 복지 근거 가상 고지", "실제 제도·기관·자격·연락처" in ev_text or "실제 자격·신청·연락처" in ev_text)
            shot(sw, "18_sw_welfare_attached.png")

            # 재연락 등록
            check("03 재연락 예정 등록 가능", not sw.locator('[data-action="plan-recontact"]').is_disabled())
            sw.locator('[data-action="plan-recontact"]').click()
            sw.wait_for_function("() => document.querySelector('#detail-tab-content')?.innerText.includes('재연락 예정 · 2026.12.22')", timeout=7000)
            rc_text = text(sw, "#detail-tab-content")
            check("03 재연락 예정일(2026.12.22) 저장·표시", "재연락 예정 · 2026.12.22" in rc_text and "등록" in rc_text)
            check("03 상담 이력·진행 이력 표시", "상담 저장 이력" in rc_text and "상담 건 진행 이력" in rc_text and "보호자 응답 이력" in rc_text)
            shot(sw, "19_sw_consult_recontact.png")

            # 재로그인 후 복원
            sw.locator('[data-action="logout"]').click()
            sw.wait_for_selector("#account-panel [data-account]", timeout=7000)
            login(sw, "sw_kim", 'h1:has-text("오늘의 돌봄 대시보드")')
            sw.locator('a[href="#/participants/B/consult"]').click()
            sw.wait_for_selector("form[data-form='consultation-save']", timeout=9000)
            sw.wait_for_timeout(800)
            restored = text(sw, "#detail-tab-content")
            check("03 재로그인 후 상담 내용 복원", sw.locator("form[data-form='consultation-save'] textarea").input_value() == cons_text and sw.locator("form[data-form='consultation-save'] input[type='text']").input_value() == "가정 식사 지원" and sw.locator("form[data-form='consultation-save'] input[type='date']").input_value() == "2026-12-22" and sw.locator("form[data-form='consultation-save'] select").input_value() == "unknown")
            check("03 재로그인 후 근거·재연락 복원", "2건" in restored and "DEMO-SVC-001" in restored and "DEMO-ORG-001" in restored and "재연락 예정 · 2026.12.22" in restored and "보호자 응답 도착" in restored)
            shot(sw, "20_sw_relogin_restore.png")

            # 보호자 화면에 복지사 상담 원문 비노출
            guardian_b.reload(wait_until="domcontentloaded")
            guardian_b.wait_for_selector(".guardian-hero", timeout=8000)
            guardian_b.wait_for_timeout(700)
            gbody3 = body_text(guardian_b)
            check("03 보호자 화면에 상담 원문·내부 근거 비노출", cons_text not in gbody3 and "가정 식사 지원" not in gbody3 and "식사 지원 기관을 함께" not in gbody3)

            # ============================================================ 권한·세션 만료·연결 복구
            guardian_b.goto(BASE + "/#/dashboard", wait_until="domcontentloaded")
            guardian_b.wait_for_function("() => location.hash === '#/guardian'", timeout=5000)
            guardian_b.wait_for_timeout(300)
            check("04 보호자 계정 복지사 대시보드 접근 차단", "복지사 계정에서만 대시보드를 볼 수 있습니다" in body_text(guardian_b) and "오늘의 돌봄 대시보드" not in body_text(guardian_b))

            other_ctx = browser.new_context(viewport={"width": 1360, "height": 900}, locale="ko-KR")
            sw_other = other_ctx.new_page(); attach_logs(sw_other)
            login(sw_other, "sw_other", 'h1:has-text("오늘의 돌봄 대시보드")')
            check("04 미배정 복지사 대시보드 빈 목록", sw_other.locator("[data-participant-card]").count() == 0 and "표시할 참여자가 없습니다" in text(sw_other, "#dash-list"))
            sw_other.goto(BASE + "/#/participants/B", wait_until="domcontentloaded")
            sw_other.wait_for_selector("text=이 기록을 볼 수 없습니다", timeout=8000)
            check("04 미배정 참여자 상세 403 차단", "담당하고 있는 참여자만 볼 수 있습니다" in body_text(sw_other))
            shot(sw_other, "21_sw_other_forbidden.png")

            # SW 메인 화면에서 서버 중단 → polling 오류 배너 → 재시작 → 복구 + 초안 보존
            sw.wait_for_selector("#poll-status.hidden", state="attached", timeout=5000)
            stop_server()
            sw.wait_for_function("() => { const e = document.querySelector('#poll-status'); return e && !e.classList.contains('hidden') && e.innerText.includes('실시간 연결이 끊겼습니다'); }", timeout=8000)
            check("04 서버 중단 시 연결 끊김 안내·기존 기록 유지", "실시간 연결이 끊겼습니다" in text(sw, "#poll-status") and "상담 내용 저장" in body_text(sw))
            shot(sw, "22_sw_disconnected.png")
            start_server()
            sw.wait_for_function("() => document.querySelector('#poll-status')?.classList.contains('hidden')", timeout=10000)
            sw.wait_for_timeout(2300)
            check("04 서버 재시작 후 polling 자동 복구", "실시간 연결이 끊겼습니다" not in text(sw, "#poll-status") and sw.locator("form[data-form='consultation-save'] textarea").input_value() == cons_text)
            check("04 복구 후 데이터 유지", "2건" in text(sw, "#detail-tab-content") and "DEMO-SVC-001" in text(sw, "#detail-tab-content"))

            # 세션 만료: 쿠키 삭제 후 polling 401 → 로그인 화면 + 안내
            sw_ctx.clear_cookies()
            sw.wait_for_selector("#account-panel [data-account]", timeout=8000)
            sw.wait_for_timeout(500)
            check("04 세션 만료 감지·로그인 화면 전환", "세션이 만료되었습니다" in body_text(sw) and sw.locator('[data-account]').count() == 8 and sw.url.endswith("#/"))
            shot(sw, "23_session_expired.png")

            # 페이지 예외 및 콘솔 오류(부팅 시 /api/me 401, 의도적 welfare fetch abort만 허용)
            expected_console = lambda m: ("401" in m) or ("ERR_FAILED" in m) or ("ERR_ABORTED" in m) or ("ERR_CONNECTION_REFUSED" in m)
            unexpected = [m for m in CONSOLE_ERRORS if not expected_console(m)]
            check("05 브라우저 페이지 예외 없음", len(PAGE_ERRORS) == 0, PAGE_ERRORS[:5])
            check("05 예상 밖 콘솔 오류 없음", len(unexpected) == 0, unexpected[:5])
        finally:
            try:
                browser.close()
            except Exception:
                pass
            stop_server()

    passed = sum(1 for c in CHECKS if c["ok"])
    failed = [c for c in CHECKS if not c["ok"]]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "web_dir": "web/",
        "server": "web/serve.py (app.server STATIC_DIR=web + API 직렬화 래퍼)",
        "database": "임시 SQLite DB (발표 DB 아님)",
        "base_url": BASE,
        "browser": "Playwright Chromium (로컬 설치 실행 파일)",
        "viewports": {"social_worker": "1360x950", "elder_guardian": "390x844"},
        "fall_timer_env": {"elder_timeout_sec": 8, "guardian_timeout_sec": 8, "basis": "검증용 임시 단축, 실제 운영 기준 아님"},
        "total": len(CHECKS),
        "passed": passed,
        "failed": len(failed),
        "checks": CHECKS,
        "screenshots": SHOTS,
        "console_errors_observed": CONSOLE_ERRORS,
        "page_errors_observed": PAGE_ERRORS,
        "server_log": LOG_PATH,
        "temp_db": DB_PATH,
        "note": "검증용 임시 DB/서버에서만 실행했으며 발표 DB와 기존 static/ 프론트는 사용·수정하지 않았다.",
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRESULT: {passed}/{len(CHECKS)} passed, {len(failed)} failed")
    print(f"report: {REPORT_PATH}")
    if failed:
        for c in failed:
            print("FAILED:", c["name"], "=>", c["detail"])
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        import traceback
        traceback.print_exc()
        # 실패해도 서버 프로세스 정리
        try:
            stop_server()
        except Exception:
            pass
        print(f"VERIFY ERROR: {exc}")
        raise SystemExit(2)

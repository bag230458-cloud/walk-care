"""효자신 웹 E2E 검증 — 자체 서버 기동 + Playwright (v2 디자인 기준).

사용:
  .venv/bin/python ml/experiments/e2e/verify_hyojasin_web.py
  .venv/bin/python ml/experiments/e2e/verify_hyojasin_web.py --base-url http://127.0.0.1:8000

--base-url을 주지 않으면 임시 DB로 새 서버를 띄워 검증하고 종료한다.
(기존 DB를 사용하는 서버에 붙이려면 --base-url을 지정하되, 초기 상태가 바뀐 DB에서는 일부 검사가 실패할 수 있다.)
결과: ml/reports/screenshots/hyojasin/after/web_verification.json, 스크린샷 동일 폴더
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
SHOTS = ROOT / "ml" / "reports" / "screenshots" / "hyojasin" / "after"
SHOTS.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8000"
TOKEN = "demo-device-token"

checks: list[tuple[str, bool, str]] = []
errors: list[tuple[str, str]] = []


def chrome_path() -> str:
    candidates = sorted(Path.home().glob("Library/Caches/ms-playwright/chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
    if not candidates:
        raise RuntimeError("로컬 Chromium 실행 파일을 찾지 못했습니다.")
    return str(candidates[-1])


CHROME = chrome_path()


def start_server() -> tuple[subprocess.Popen, str]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    tmp = tempfile.mkdtemp(prefix="hyojasin_e2e_")
    db = os.path.join(tmp, "e2e.db")
    env = dict(os.environ, WALKCARE_DEVICE_TOKEN=TOKEN)
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.server", "--host", "127.0.0.1", "--port", str(port), "--db", db],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/api/health", timeout=2) as resp:
                if resp.status == 200:
                    return proc, base
        except Exception:
            time.sleep(0.4)
    proc.terminate()
    raise RuntimeError("검증용 서버를 시작하지 못했습니다.")


def check(name: str, cond: bool, detail: str = "") -> bool:
    checks.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail else ""), flush=True)
    return bool(cond)


def attach(page, tag: str) -> None:
    page.on("pageerror", lambda e: errors.append((tag, f"pageerror: {e}")))
    page.on(
        "console",
        lambda m: errors.append((tag, f"console.{m.type}: {m.text}"))
        if m.type == "error" and "401 (Unauthorized)" not in m.text
        else None,
    )


def new_context(browser, width: int, height: int, mobile: bool = False):
    if mobile:
        return browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2, is_mobile=True, has_touch=True)
    return browser.new_context(viewport={"width": width, "height": height})


def login(browser, role: str, account: str, mobile: bool, tag: str, width: int = 390, height: int = 844):
    ctx = new_context(browser, width, height, mobile)
    page = ctx.new_page()
    attach(page, tag)
    page.goto(BASE + "/", wait_until="networkidle")
    page.wait_for_timeout(350)
    page.locator(f'[data-role="{role}"]').click()
    page.wait_for_timeout(150)
    page.locator(f'[data-account="{account}"]').click()
    page.wait_for_timeout(1400)
    return ctx, page


def wait_text(page, selector: str, needle: str, timeout: float = 12.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if needle in page.locator(selector).first.inner_text():
                return True
        except Exception:
            pass
        page.wait_for_timeout(250)
    return False


def wait_until(fn, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def body_text(page) -> str:
    return page.locator("body").inner_text()


def overflow_x(page) -> int:
    return page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")


def main() -> int:
    global BASE
    parser = argparse.ArgumentParser(description="효자신 웹 E2E 검증")
    parser.add_argument("--base-url", default=None, help="이미 실행 중인 서버 주소 (생략 시 임시 DB 서버 자동 시작)")
    args = parser.parse_args()
    server_proc = None
    if args.base_url:
        BASE = args.base_url.rstrip("/")
    else:
        server_proc, BASE = start_server()
    print(f"[verify] base={BASE}", flush=True)
    try:
        return run_checks()
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=10)
            except Exception:
                server_proc.kill()


def run_checks() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=str(CHROME))

        # ------------------------------------------------------- login screens
        ctx = new_context(browser, 1440, 900)
        lp = ctx.new_page(); attach(lp, "login_desktop")
        lp.goto(BASE + "/", wait_until="networkidle"); lp.wait_for_timeout(600)
        lp.screenshot(path=str(SHOTS / "01_login_desktop_1440.png"), full_page=True)
        check("login_brand_and_roles", "효자신" in body_text(lp) and "신기만 하면 안부를 챙기는 효자" in body_text(lp) and lp.locator(".role-card").count() == 3 and lp.locator(".demo-account").count() == 3)
        check("login_role_descriptions", all(t in body_text(lp) for t in ["오늘 걸음을 보고 안부에 답해요", "안부 요청을 받고 답해요", "먼저 연락할 분을 확인해요"]))
        ctx.close()

        ctx = new_context(browser, 390, 844, True)
        lm = ctx.new_page(); attach(lm, "login_mobile")
        lm.goto(BASE + "/", wait_until="networkidle"); lm.wait_for_timeout(600)
        lm.screenshot(path=str(SHOTS / "02_login_mobile_390.png"), full_page=True)
        check("login_mobile_no_overflow", overflow_x(lm) <= 2, f"overflow={overflow_x(lm)}px")
        ctx.close()

        # --------------------------------------------------------- viewports
        for vw, vh, mobile in [(360, 780, True), (390, 844, True), (768, 1024, False), (1280, 800, False), (1440, 900, False)]:
            c = new_context(browser, vw, vh, mobile)
            pg = c.new_page(); attach(pg, f"vp_login_{vw}")
            pg.goto(BASE + "/", wait_until="networkidle"); pg.wait_for_timeout(500)
            pg.screenshot(path=str(SHOTS / f"vp_{vw}_login.png"), full_page=True)
            check(f"vp_{vw}_login_no_overflow", overflow_x(pg) <= 2, f"overflow={overflow_x(pg)}px")
            c.close()
            for role, account, label in [("elder", "elder_b", "elder"), ("guardian", "guardian_b", "guardian"), ("social_worker", "sw_kim", "worker_today")]:
                c, pg = login(browser, role, account, mobile, f"vp_{vw}_{label}", vw, vh)
                if label == "worker_today":
                    pg.wait_for_timeout(800)
                pg.screenshot(path=str(SHOTS / f"vp_{vw}_{label}.png"), full_page=True)
                check(f"vp_{vw}_{label}_no_overflow", overflow_x(pg) <= 2, f"overflow={overflow_x(pg)}px")
                if label == "worker_today":
                    pg.goto(BASE + "/#/worker/trends", wait_until="domcontentloaded"); pg.wait_for_timeout(1300)
                    pg.screenshot(path=str(SHOTS / f"vp_{vw}_worker_trends.png"), full_page=True)
                    check(f"vp_{vw}_trends_no_overflow", overflow_x(pg) <= 2, f"overflow={overflow_x(pg)}px")
                c.close()

        # ------------------------------------------------------ main contexts
        ctx_sw, sw = login(browser, "social_worker", "sw_kim", False, "sw", 1440, 900)
        ctx_eb, eb = login(browser, "elder", "elder_b", True, "elder_b")
        ctx_gb, gb = login(browser, "guardian", "guardian_b", True, "guardian_b")
        ctx_ea, ea = login(browser, "elder", "elder_a", True, "elder_a")
        ctx_ga, ga = login(browser, "guardian", "guardian_a", True, "guardian_a")
        ctx_ec, ec = login(browser, "elder", "elder_c", True, "elder_c")
        ctx_gc, gc = login(browser, "guardian", "guardian_c", True, "guardian_c")

        # ------------------------------------------------------ elder screen
        eb.screenshot(path=str(SHOTS / "10_elder_b_initial_390.png"), full_page=True)
        eb_text = body_text(eb)
        check("elder_priority_checkin", eb.locator("#elder-priority .checkin-card").count() == 1 and "오늘 식사나 외출에 불편함이 있으셨나요?" in eb.locator("#elder-priority").inner_text())
        check("elder_steps_big", eb.locator("#elder-steps-big strong").inner_text().strip() == "1,550" and "평소 4,000걸음보다" in eb.locator("#elder-steps-compare").inner_text())
        check("elder_status_grid_6", eb.locator("[data-status-key]").count() == 6 and all(t in eb_text for t in ["괜찮아요", "몸이 아파요", "밥을 못 먹었어요", "잠을 못 잤어요", "적적해요", "병원에 가야 해요"]))
        check("elder_no_technical_info", all(t not in eb_text for t in ["CNN-LSTM", "CNN", "모델", "확률", "Z=", "CUSUM", "센서 채널", "API", "Modified"]))
        check("elder_b_fits_390x844", eb.evaluate("() => document.documentElement.scrollHeight <= window.innerHeight + 2"), str(eb.evaluate("() => [document.documentElement.scrollHeight, window.innerHeight]")))
        ea.screenshot(path=str(SHOTS / "11_elder_a_initial_390.png"), full_page=True)
        check("elder_a_no_request", ea.locator("#elder-priority .checkin-card").count() == 0 and ea.locator("#elder-greeting").is_visible())
        check("elder_a_fits_390x844", ea.evaluate("() => document.documentElement.scrollHeight <= window.innerHeight + 2"), str(ea.evaluate("() => [document.documentElement.scrollHeight, window.innerHeight]")))

        # ---------------------------------------------------- guardian screen
        gb.screenshot(path=str(SHOTS / "12_guardian_b_initial_390.png"), full_page=True)
        gb_text = body_text(gb)
        check("guardian_request_top", gb.locator("#guardian-priority .request-card").count() == 1 and "오늘 어르신의 식사나 외출에" in gb.locator("#guardian-priority").inner_text())
        check("guardian_plain_status", "평소보다 활동이 줄었어요" in gb.locator("#guardian-status").inner_text() and "평소 4,000걸음보다 61% 적게" in gb.locator("#guardian-status").inner_text())
        check("guardian_activity_change", "1,550" in gb.locator("#guardian-activity").inner_text() and "4,000" in gb.locator("#guardian-activity").inner_text() and "평소보다 61% 적어요" in gb.locator("#guardian-activity").inner_text())
        check("guardian_no_technical_info", all(t not in gb_text for t in ["CNN-LSTM", "CNN", "모델", "확률", "Z=", "CUSUM", "Modified", "필요도", "상담 원문"]))
        ga.screenshot(path=str(SHOTS / "13_guardian_a_initial_390.png"), full_page=True)
        check("guardian_a_plain_normal", "평소와 비슷해요" in ga.locator("#guardian-status").inner_text() and ga.locator("#guardian-priority .request-card").count() == 0)

        # ------------------------------------------------------ worker today
        sw.screenshot(path=str(SHOTS / "20_worker_today_1440.png"), full_page=True)
        today_text = sw.locator("#worker-main").inner_text()
        kpis = sw.locator(".kpi").all_inner_texts()
        check("worker_kpi_three", len(kpis) == 3 and "확인 필요" in kpis[0] and "1" in kpis[0] and "답변 기다리는 중" in kpis[1] and "2" in kpis[1] and "수집 끊김" in kpis[2] and "1" in kpis[2], " | ".join(k.replace("\n", " ") for k in kpis))
        check("worker_rows_three", sw.locator(".person-row").count() == 3)
        b_row = sw.locator('.person-row[data-pid="B"]').inner_text()
        c_row = sw.locator('.person-row[data-pid="C"]').inner_text()
        check("worker_human_reason_b", "평소보다 걸음 수가 61.3% 감소했어요" in b_row and "2일 연속 활동량이 크게 줄었어요" in b_row, b_row.replace("\n", " | ")[:180])
        check("worker_human_reason_c", "2일 동안 슬리퍼 기록이 없어요" in c_row, c_row.replace("\n", " | ")[:160])
        check("worker_today_no_formula", all(t not in today_text for t in ["Z=", "CUSUM", "Modified", "Z-score", "z_streak", "S=10"]))
        check("worker_today_fits_1440x900", sw.evaluate("() => document.documentElement.scrollHeight <= window.innerHeight + 2"), str(sw.evaluate("() => [document.documentElement.scrollHeight, window.innerHeight]")))
        sw.locator('[data-filter="decline"]').click(); sw.wait_for_timeout(300)
        check("worker_filter_decline", sw.locator(".person-row").count() == 1 and sw.locator('.person-row[data-pid="B"]').count() == 1)
        sw.locator('[data-filter="device"]').click(); sw.wait_for_timeout(300)
        check("worker_filter_device", sw.locator(".person-row").count() == 1 and sw.locator('.person-row[data-pid="C"]').count() == 1)
        sw.locator('[data-filter="need"]').click(); sw.wait_for_timeout(300)
        check("worker_filter_need", sw.locator(".person-row").count() == 1 and sw.locator('.person-row[data-pid="B"]').count() == 1)
        sw.locator('[data-filter="all"]').click(); sw.wait_for_timeout(300)
        sw.locator("#today-search").fill("C"); sw.wait_for_timeout(400)
        check("worker_search", sw.locator(".person-row").count() == 1 and sw.locator('.person-row[data-pid="C"]').count() == 1)
        sw.locator("#today-search").fill(""); sw.wait_for_timeout(400)
        check("worker_search_reset", sw.locator(".person-row").count() == 3)

        # ---------------------------------------------------------- trends
        sw.goto(BASE + "/#/worker/trends", wait_until="domcontentloaded"); sw.wait_for_timeout(1500)
        sw.screenshot(path=str(SHOTS / "21_worker_trends_7d_1440.png"), full_page=True)
        check("trends_three_cards", sw.locator(".trend-card-lg").count() == 3)
        t_text = sw.locator("#worker-main").inner_text()
        check("trends_labels", "급격한 감소 · 점진적 감소" in t_text and "기록 없음" in t_text and "기록 없음 2일" in t_text)
        missing_marks = sw.locator('.trend-card-lg [data-missing="1"]').count()
        check("trends_missing_not_zero", missing_marks >= 2 and "기록 없음 2일" in t_text, f"missing marks={missing_marks}")
        sw.locator('[data-window="28"]').click(); sw.wait_for_timeout(700)
        sw.screenshot(path=str(SHOTS / "22_worker_trends_28d_1440.png"), full_page=True)
        check("trends_28d_toggle", "최근 28일 마지막" in sw.locator("#worker-main").inner_text() and sw.locator(".trend-card-lg").count() == 3)
        sw.locator('[data-window="7"]').click(); sw.wait_for_timeout(500)

        # ------------------------------------------- participant detail
        sw.goto(BASE + "/#/worker/participant/B", wait_until="domcontentloaded"); sw.wait_for_timeout(1800)
        sw.screenshot(path=str(SHOTS / "23_worker_detail_summary_1440.png"), full_page=True)
        d_text = sw.locator("#detail-tab-body").inner_text()
        check("detail_first_check", "가장 먼저 확인할 내용" in d_text and "평소보다 걸음 수가 61.3% 감소했어요" in d_text)
        check("detail_summary_sections", all(t in d_text for t in ["최근 활동량", "보행 안정성 변화", "보호자 응답 상태", "돌봄 필요도 근거", "최근 상담 기록"]))
        check("detail_summary_no_formula", all(t not in d_text for t in ["Modified Z", "CUSUM", "Z-score", "S=10"]))
        check("detail_unmeasured_shown", "미측정" in d_text and "합산 보류" in d_text)
        sw.locator('[data-detail-view="analysis"]').click(); sw.wait_for_timeout(1800)
        sw.screenshot(path=str(SHOTS / "24_worker_detail_analysis_1440.png"), full_page=True)
        a_text = sw.locator("#detail-tab-body").inner_text()
        check("detail_analysis_technical", all(t in a_text for t in ["개인별 기준선 지표", "이상 탐지 상세", "보행 안정성 상세", "Modified Z", "실시간 센서 원시 데이터"]))
        check("detail_analysis_source_selector", sw.locator("#detail-source").count() == 1)

        # ------------------------------------------------------------ cases
        sw.goto(BASE + "/#/worker/cases", wait_until="domcontentloaded"); sw.wait_for_timeout(1300)
        sw.screenshot(path=str(SHOTS / "25_worker_cases_1440.png"), full_page=True)
        check("cases_list", sw.locator(".case-row").count() == 3 and sw.locator(".case-row.no-case").count() == 1 and "보호자 응답 대기" in sw.locator(".case-row").first.inner_text())
        sw.locator('[data-open-case="B"]').click(); sw.wait_for_timeout(1800)
        sw.screenshot(path=str(SHOTS / "26_worker_case_b_initial_1440.png"), full_page=True)
        check("case_six_steps", sw.locator(".flow-step").count() == 6 and all(t in sw.locator(".case-flow").inner_text() for t in ["왜 연락해야 하는지", "보호자 응답 확인", "어르신의 희망 지원 확인", "맞춤형 복지서비스 찾기", "상담 내용 저장", "재연락 일정 등록"]))
        check("case_b_waiting_guardian", "보호자님의 응답을 기다리고 있어요" in sw.locator(".flow-step[data-step='2']").inner_text() and sw.locator("#case-save").is_disabled())
        check("case_stale_banner_hidden", not sw.locator("#case-stale-banner").is_visible())

        # ------------------------------------------- simulator realtime
        sim = subprocess.Popen(
            [sys.executable, str(ROOT / "simulator.py"), "--base-url", BASE, "--token", TOKEN, "--participant", "B", "--scenario", "normal", "--seconds", "30"],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def elder_live_text() -> str:
            try:
                return eb.locator("#elder-live-pill").inner_text()
            except Exception:
                return ""

        def guardian_live_text() -> str:
            try:
                return gb.locator("#guardian-live").inner_text()
            except Exception:
                return ""

        # 시뮬레이터 기동·첫 패킷 처리 시간을 기다린 뒤 확인한다(고정 대기 시간에 의존하지 않음).
        wait_until(lambda: ("현재 걷고 있어요" in elder_live_text()) or ("현재 서 있어요" in elder_live_text()), 14)
        wait_until(lambda: ("현재 걷고 있어요" in guardian_live_text()) or ("현재 서 있어요" in guardian_live_text()), 6)
        eb_live = elder_live_text()
        gb_live = guardian_live_text()
        check("elder_realtime_live_pill", ("현재 걷고 있어요" in eb_live or "현재 서 있어요" in eb_live) and "센서" not in eb_live, eb_live)
        check("guardian_realtime_live_line", ("현재 걷고 있어요" in gb_live or "현재 서 있어요" in gb_live), gb_live)
        eb.screenshot(path=str(SHOTS / "14_elder_b_realtime_390.png"), full_page=True)
        gb.screenshot(path=str(SHOTS / "15_guardian_b_realtime_390.png"), full_page=True)
        sw.goto(BASE + "/#/worker", wait_until="domcontentloaded"); sw.wait_for_timeout(2200)
        sw.screenshot(path=str(SHOTS / "27_worker_today_realtime_1440.png"), full_page=True)
        b_row_live = sw.locator('.person-row[data-pid="B"]').inner_text()
        check("sw_today_realtime_row", "현재 걷고 있어요" in b_row_live or "현재 서 있어요" in b_row_live, b_row_live.replace("\n", " | ")[:160])

        sw.goto(BASE + "/#/worker/realtime?participant=B", wait_until="domcontentloaded"); sw.wait_for_timeout(2600)
        sw.screenshot(path=str(SHOTS / "28_worker_realtime_simulator_1440.png"), full_page=True)
        feet_text = sw.locator("#rt-feet").inner_text()
        state_text = sw.locator("#rt-state").inner_text()
        ai_text = sw.locator("#rt-ai").inner_text()
        check("realtime_feet_svg", sw.locator("#rt-feet svg.foot-svg").count() == 2 and all(t in feet_text for t in ["왼발", "오른발", "뒤꿈치", "발볼"]))
        active_sensors = sw.evaluate("() => Array.from(document.querySelectorAll('#rt-feet circle.sensor-active')).length")
        check("realtime_feet_pressure_active", active_sensors >= 1, f"active sensors={active_sensors}")
        check("realtime_state_steps", ("현재 걷고 있어요" in state_text or "현재 서 있어요" in state_text) and "누적 걸음" in state_text and "미측정" not in state_text, state_text.replace("\n", " | "))
        check("realtime_ai_result", ("걷기" in ai_text or "서 있기" in ai_text) and "확신도" in ai_text, ai_text.replace("\n", " | "))
        check("realtime_charts_two", sw.locator("#rt-charts svg.chart-svg").count() == 2 and "가속도 크기 시계열" in sw.locator("#rt-charts").inner_text() and "각속도 크기 시계열" in sw.locator("#rt-charts").inner_text())
        sw.locator("details.tech-details summary").first.click(); sw.wait_for_timeout(900)
        tech_text = sw.locator("#rt-tech-panel").inner_text()
        check("realtime_tech_collapsible", "모델별 실시간 추론 비교" in tech_text and sw.locator("#rt-tech-panel .model-table tbody tr").count() == 4 and "가속도 크기 시계열" in tech_text)
        sw.screenshot(path=str(SHOTS / "29_worker_realtime_tech_1440.png"), full_page=True)
        # three-role state match
        def role_states_match():
            e = eb.locator("#elder-live-pill").inner_text()
            g = gb.locator("#guardian-live").inner_text()
            s = sw.locator("#rt-state").inner_text()
            for label in ("현재 걷고 있어요", "현재 서 있어요"):
                if label in e and label in g and label in s:
                    return True
            return False
        check("three_roles_realtime_state_match", wait_until(role_states_match, 6))
        sim.wait(timeout=45)
        lost_elder = wait_text(eb, "#elder-connect-note", "슬리퍼 연결이 끊겼어요", timeout=12)
        lost_sw = wait_text(sw, "#rt-state", "연결 끊김", timeout=8)
        check("realtime_connection_lost_elder", lost_elder, eb.locator("#elder-connect-note").inner_text()[:120])
        check("realtime_connection_lost_sw", lost_sw, sw.locator("#rt-state").inner_text().replace("\n", " | ")[:140])
        eb.screenshot(path=str(SHOTS / "16_elder_b_connection_lost_390.png"), full_page=True)

        # ---------------------------------------------------------- replay
        sw.locator("#replay-start").click(); sw.wait_for_timeout(3200)
        sw.screenshot(path=str(SHOTS / "30_worker_realtime_replay_1440.png"), full_page=True)
        replay_text = sw.locator("[data-replay-panel]").inner_text()
        feet_replay = sw.locator("#rt-feet").inner_text()
        check("replay_running", "재생 중" in replay_text and "SIMUL 공개 데이터 재생" in sw.locator("#rt-source").inner_text(), replay_text.replace("\n", " | ")[:140])
        check("replay_pressure_unavailable", "압력 측정 불가" in feet_replay and "IMU 전용" in feet_replay, feet_replay.replace("\n", " | ")[:140])
        check("replay_three_screens", wait_text(eb, "#elder-live-pill", "공개 데이터", timeout=6) and wait_text(gb, "#guardian-live", "공개 데이터", timeout=6))
        eb.screenshot(path=str(SHOTS / "17_elder_b_replay_390.png"), full_page=True)
        sw.locator('[data-replay-action="stop"]').click(); sw.wait_for_timeout(1300)
        check("replay_stopped", "종료됨" in sw.locator("[data-replay-panel]").inner_text())

        # ------------------------------------ guardian B responds -> SW case
        gb.goto(BASE + "/#/guardian", wait_until="domcontentloaded"); gb.wait_for_timeout(1400)
        gb.locator('[data-choice="request_review"]').click()
        gb.locator("#guardian-checkin-msg").fill("요즘 식사를 거르시고 밖에 잘 안 나오세요.")
        gb.locator("#guardian-checkin-submit").click(); gb.wait_for_timeout(1800)
        gb_text = body_text(gb)
        check("guardian_response_sent", "담당 복지사에게 전달됐어요" in gb.locator("#guardian-progress").inner_text() and "걱정돼요" in gb.locator("#guardian-progress").inner_text() and "요즘 식사를 거르시고" in gb.locator("#guardian-progress").inner_text(), gb.locator("#guardian-progress").inner_text().replace("\n", " | ")[:200])
        check("guardian_request_card_cleared", gb.locator("#guardian-priority .request-card").count() == 0)
        gb.screenshot(path=str(SHOTS / "18_guardian_b_responded_390.png"), full_page=True)

        sw.goto(BASE + "/#/worker", wait_until="domcontentloaded"); sw.wait_for_timeout(2400)
        sw.screenshot(path=str(SHOTS / "31_worker_today_guardian_responded_1440.png"), full_page=True)
        check("sw_today_guardian_responded", "보호자님이 걱정된다고 답하셨어요" in sw.locator('.person-row[data-pid="B"]').inner_text(), sw.locator('.person-row[data-pid="B"]').inner_text().replace("\n", " | ")[:180])
        sw.locator("#notif-btn").click(); sw.wait_for_timeout(400)
        check("sw_notification_guardian", "보호자 응답이 도착했습니다" in sw.locator("#notif-panel").inner_text(), sw.locator("#notif-panel").inner_text().replace("\n", " | ")[:160])
        sw.locator("#notif-btn").click(); sw.wait_for_timeout(200)

        sw.locator('[data-open-case="B"]').click(); sw.wait_for_timeout(2200)
        case_text = sw.locator(".case-flow").inner_text()
        check("sw_case_guardian_response", "요즘 식사를 거르시고" in case_text and ("걱정됨" in case_text or "걱정돼요" in case_text), case_text.replace("\n", " | ")[:220])
        check("sw_case_auto_refreshed", sw.locator("#case-confirm").count() == 1 and "복지사 확인" in sw.locator(".case-stepper-card .step-current").inner_text(), sw.locator(".case-stepper-card").inner_text().replace("\n", " | ")[:160])
        sw.locator("#case-confirm").click(); sw.wait_for_timeout(1900)
        check("sw_confirm_guardian", "복지사 확인" in sw.locator(".case-stepper-card .step-current").inner_text() and not sw.locator("#case-save").is_disabled() and sw.locator("#case-confirm").count() == 0, sw.locator(".case-stepper-card").inner_text().replace("\n", " | ")[:160])
        # draft preservation during realtime polling
        sw.locator("#case-desired").fill("가정 식사 지원")
        sw.locator("#case-usage").select_option("not_using")
        sw.locator("#case-consult-text").fill("보호자 통화 완료. 어머니께서 최근 식사를 거르고 외출이 줄었다고 하심. 가정 식사 지원 필요.")
        sw.wait_for_timeout(3200)
        check("case_draft_preserved_during_polling", sw.locator("#case-consult-text").input_value() == "보호자 통화 완료. 어머니께서 최근 식사를 거르고 외출이 줄었다고 하심. 가정 식사 지원 필요." and sw.locator("#case-desired").input_value() == "가정 식사 지원" and sw.locator("#case-usage").input_value() == "not_using")
        sw.locator("#case-save").click(); sw.wait_for_timeout(1900)
        case_text = sw.locator(".case-flow").inner_text()
        check("sw_consultation_saved", "저장됨 · v1" in case_text and "보호자 통화 완료" in sw.locator("#case-consult-text").input_value(), case_text.replace("\n", " | ")[:160])
        sw.screenshot(path=str(SHOTS / "32_worker_case_saved_1440.png"), full_page=True)
        sw.locator("#case-recontact-date").fill("2026-12-22")
        sw.locator("#case-recontact").click(); sw.wait_for_timeout(1900)
        check("sw_recontact_planned", "등록 완료" in sw.locator(".flow-step[data-step='6']").inner_text() and "2026년 12월 22일" in sw.locator(".flow-step[data-step='6']").inner_text(), sw.locator(".flow-step[data-step='6']").inner_text().replace("\n", " | ")[:160])
        sw.screenshot(path=str(SHOTS / "33_worker_case_recontact_1440.png"), full_page=True)

        # guardian sees updated status via realtime
        gb.wait_for_timeout(2600)
        gb_prog = gb.locator("#guardian-progress").inner_text()
        check("guardian_sees_processing_status", "재연락 일정이 잡혔어요" in gb_prog and "보호자 응답" in gb_prog and gb.locator("#guardian-progress .step-done").count() >= 4, gb_prog.replace("\n", " | ")[:160])
        gb.screenshot(path=str(SHOTS / "19_guardian_b_status_updated_390.png"), full_page=True)

        # welfare search + detail + attach
        sw.locator("#wf-search-btn").click(); sw.wait_for_timeout(1700)
        check("sw_welfare_search", sw.locator(".welfare-card").count() == 2 and "가상 DEMO 자료만" in sw.locator("#wf-results").inner_text(), f"cards={sw.locator('.welfare-card').count()}")
        card_text = sw.locator(".welfare-card").first.inner_text()
        check("sw_welfare_card_compact", all(t in card_text for t in ["지원 대상", "신청 방법", "출처", "확인이 필요한 내용"]) and "상세보기" in card_text and "추천 근거" not in card_text)
        sw.locator("[data-welfare-toggle]").first.click(); sw.wait_for_timeout(500)
        check("sw_welfare_detail_toggle", "추천 근거" in sw.locator(".welfare-card").first.inner_text() and "상세보기 접기" in sw.locator(".welfare-card").first.inner_text())
        sw.locator("[data-welfare-check]").first.check(); sw.wait_for_timeout(250)
        sw.locator("#wf-attach").click(); sw.wait_for_timeout(1900)
        check("sw_welfare_attached", "1" in sw.locator("#wf-attached-count").inner_text() and "DEMO-SVC-001" in sw.locator("#wf-attached").inner_text(), sw.locator("#wf-attached").inner_text().replace("\n", " | ")[:140])
        sw.screenshot(path=str(SHOTS / "34_worker_case_welfare_attached_1440.png"), full_page=True)

        # re-login restoration
        sw.locator('[data-action="logout"]').click(); sw.wait_for_timeout(1200)
        sw.locator('[data-role="social_worker"]').click(); sw.wait_for_timeout(150)
        sw.locator('[data-account="sw_kim"]').click(); sw.wait_for_timeout(1400)
        sw.goto(BASE + "/#/worker/cases/B", wait_until="domcontentloaded"); sw.wait_for_timeout(2000)
        restored_text = sw.locator("#case-consult-text").input_value()
        restored_desired = sw.locator("#case-desired").input_value()
        restored_usage = sw.locator("#case-usage").input_value()
        check("consultation_restored_after_relogin", restored_text == "보호자 통화 완료. 어머니께서 최근 식사를 거르고 외출이 줄었다고 하심. 가정 식사 지원 필요." and restored_desired == "가정 식사 지원" and restored_usage == "not_using", f"text={restored_text[:30]}.. desired={restored_desired} usage={restored_usage}")
        check("welfare_evidence_restored_after_relogin", "DEMO-SVC-001" in sw.locator("#wf-attached").inner_text())
        check("recontact_restored_after_relogin", "2026년 12월 22일" in sw.locator(".flow-step[data-step='6']").inner_text())
        sw.screenshot(path=str(SHOTS / "35_worker_case_after_relogin_1440.png"), full_page=True)

        # -------------------------------------- elder B status buttons
        eb.goto(BASE + "/#/elder", wait_until="domcontentloaded"); eb.wait_for_timeout(1400)
        eb.locator('[data-status-key="ok"]').click(); eb.wait_for_timeout(1500)
        check("elder_status_ok", "괜찮다고 알려주셨어요" in eb.locator("#elder-feedback").inner_text() and "괜찮아요" in eb.locator("#elder-last-response").inner_text(), eb.locator("#elder-feedback").inner_text())
        eb.locator('[data-status-key="sick"]').click(); eb.wait_for_timeout(450)
        check("elder_status_non_ok_confirm_sheet", eb.locator(".sheet-card").count() == 1 and "몸이 아파요" in eb.locator(".sheet-title").inner_text() and "도움을 요청할까요" in eb.locator(".sheet-body").inner_text(), eb.locator(".sheet-card").inner_text().replace("\n", " | ")[:160])
        eb.screenshot(path=str(SHOTS / "36_elder_b_status_sheet_390.png"), full_page=False)
        eb.locator("[data-sheet-confirm]").click(); eb.wait_for_timeout(1700)
        check("elder_status_sick_need_help", "도움 요청을 전달했어요" in eb.locator("#elder-feedback").inner_text() and "몸이 아파요" in eb.locator("#elder-feedback").inner_text() and "몸이 아파요" in eb.locator("#elder-last-response").inner_text(), eb.locator("#elder-feedback").inner_text().replace("\n", " | ")[:180])
        eb.screenshot(path=str(SHOTS / "37_elder_b_status_feedback_390.png"), full_page=True)

        # ------------------------- elder C help -> SW case skipped guardian step
        ec.goto(BASE + "/#/elder", wait_until="domcontentloaded"); ec.wait_for_timeout(1400)
        ec.locator('[data-status-key="sick"]').click(); ec.wait_for_timeout(450)
        ec.locator("[data-sheet-confirm]").click(); ec.wait_for_timeout(1700)
        check("elder_c_help_sent", "몸이 아파요" in ec.locator("#elder-feedback").inner_text(), ec.locator("#elder-feedback").inner_text().replace("\n", " | ")[:160])
        sw.goto(BASE + "/#/worker/cases/C", wait_until="domcontentloaded"); sw.wait_for_timeout(2000)
        sw.screenshot(path=str(SHOTS / "37_worker_case_c_elder_help_1440.png"), full_page=True)
        c_case_text = sw.locator(".case-flow").inner_text()
        skipped_steps = sw.locator(".case-stepper-card .step-skipped").count()
        check("sw_case_c_elder_help_message", "어르신이 “몸이 아파요”라고 도움을 요청했어요" in c_case_text and "보호자 확인 없이 바로 전달된 건이에요" in c_case_text, c_case_text.replace("\n", " | ")[:180])
        check("sw_case_c_guardian_step_skipped", skipped_steps == 1 and "생략" in sw.locator(".case-stepper-card").inner_text() and "보호자 응답" in sw.locator(".case-stepper-card .step-skipped").inner_text(), sw.locator(".case-stepper-card").inner_text().replace("\n", " | "))
        check("sw_case_c_consult_enabled", not sw.locator("#case-save").is_disabled())
        gc.wait_for_timeout(2600)
        gc_text = gc.locator("#guardian-progress").inner_text()
        check("guardian_c_skipped_note", "보호자 확인 없이 담당 복지사에게 전달됐어요" in gc_text and gc.locator("#guardian-progress .step-skipped").count() == 1, gc_text.replace("\n", " | ")[:180])
        gc.screenshot(path=str(SHOTS / "38_guardian_c_skipped_390.png"), full_page=True)

        # ---------------------------------- elder A emergency help (confirm)
        ea.goto(BASE + "/#/elder", wait_until="domcontentloaded"); ea.wait_for_timeout(1400)
        ea.locator("#elder-emergency").click(); ea.wait_for_timeout(450)
        check("elder_emergency_confirm_modal", ea.locator(".sheet-card").count() == 1 and "긴급 도움을 요청할까요?" in ea.locator(".sheet-card").inner_text() and "119 신고가 아니에요" in ea.locator(".sheet-card").inner_text(), ea.locator(".sheet-card").inner_text().replace("\n", " | ")[:180])
        ea.screenshot(path=str(SHOTS / "39_elder_a_emergency_confirm_390.png"), full_page=False)
        ea.locator("[data-sheet-cancel]").click(); ea.wait_for_timeout(500)
        check("elder_emergency_cancel_no_request", ea.locator(".sheet-card").count() == 0 and "보내지 않았어요" in ea.locator("#elder-feedback").inner_text(), ea.locator("#elder-feedback").inner_text().replace("\n", " | ")[:140])
        ea.locator("#elder-emergency").click(); ea.wait_for_timeout(350)
        ea.locator("[data-sheet-confirm]").click(); ea.wait_for_timeout(1800)
        check("elder_emergency_confirmed", "긴급 도움 요청을 전달했어요" in ea.locator("#elder-feedback").inner_text() and "전달 완료" in ea.locator("#elder-feedback").inner_text(), ea.locator("#elder-feedback").inner_text().replace("\n", " | ")[:160])
        ea.screenshot(path=str(SHOTS / "40_elder_a_emergency_sent_390.png"), full_page=True)
        sw.goto(BASE + "/#/worker", wait_until="domcontentloaded"); sw.wait_for_timeout(2400)
        sw.locator("#notif-btn").click(); sw.wait_for_timeout(400)
        check("sw_notification_elder_help", "본인 도움 요청" in sw.locator("#notif-panel").inner_text(), sw.locator("#notif-panel").inner_text().replace("\n", " | ")[:160])
        sw.locator("#notif-btn").click(); sw.wait_for_timeout(200)

        # ------------------------------------------- fall demo: timeout path
        sw.goto(BASE + "/#/worker/fall", wait_until="domcontentloaded"); sw.wait_for_timeout(1500)
        sw.locator("#fall-trigger").click(); sw.wait_for_timeout(1800)
        fp = sw.locator("#fall-event-panel").inner_text()
        check("fall_triggered", "본인 안부 확인 대기" in fp and "가상 시연 · 실제 낙상 감지 아님" in fp and "남은 응답 시간" in fp, fp.replace("\n", " | ")[:180])
        check("fall_steps_elder_current", sw.locator("#fall-event-panel .step-current").count() == 1 and "본인 확인" in sw.locator("#fall-event-panel .step-current").inner_text())
        sw.screenshot(path=str(SHOTS / "41_worker_fall_triggered_1440.png"), full_page=True)
        ea_urgent = wait_text(ea, "#elder-priority", "괜찮으신가요?", timeout=6)
        check("elder_fall_urgent_card", ea_urgent and "가상 낙상 의심 시연" in ea.locator("#elder-priority").inner_text() and "실제 낙상 감지가 아니에요" in ea.locator("#elder-priority").inner_text(), ea.locator("#elder-priority").inner_text().replace("\n", " | ")[:160])
        ea.screenshot(path=str(SHOTS / "42_elder_a_fall_check_390.png"), full_page=True)
        check("guardian_fall_waiting", wait_text(ga, "#guardian-priority", "어르신께 안부를 여쭙고 있어요", timeout=6), ga.locator("#guardian-priority").inner_text().replace("\n", " | ")[:140])
        ga_urgent = wait_text(ga, "#guardian-priority", "어르신의 안부 확인이 필요해요", timeout=24)
        check("guardian_fall_urgent_after_timeout", ga_urgent and "남은 시간" in ga.locator("#guardian-priority").inner_text(), ga.locator("#guardian-priority").inner_text().replace("\n", " | ")[:160])
        ea_wait = wait_text(ea, "#elder-priority", "보호자에게 확인을 요청했어요", timeout=6)
        check("elder_fall_waiting_guardian", ea_wait, ea.locator("#elder-priority").inner_text().replace("\n", " | ")[:140])
        check("elder_fall_timeout_step_skipped", ea.locator("#elder-priority .step-skipped").count() >= 1 and "생략" in ea.locator("#elder-priority").inner_text(), ea.locator("#elder-priority").inner_text().replace("\n", " | ")[:200])
        ga.screenshot(path=str(SHOTS / "43_guardian_a_fall_check_390.png"), full_page=True)
        ea.screenshot(path=str(SHOTS / "44_elder_a_fall_waiting_guardian_390.png"), full_page=True)

        ga.locator("#guardian-fall-msg").fill("방금 전화드렸는데 받지 않으세요. 확인 부탁드려요.")
        ga.locator('[data-fall-response="request_review"]').click(); ga.wait_for_timeout(1800)
        ga_after = ga.locator("#guardian-priority").inner_text()
        check("guardian_fall_handoff", "담당 복지사에게 전달했어요" in ga_after and "보호자가 복지사 확인 요청" in ga_after, ga_after.replace("\n", " | ")[:180])
        ga.screenshot(path=str(SHOTS / "45_guardian_a_fall_handoff_390.png"), full_page=True)
        sw.wait_for_timeout(2200)
        fp = sw.locator("#fall-event-panel").inner_text()
        check("sw_fall_handed_off", "담당 복지사 인계" in fp and "접수하기" in fp and "보호자가 복지사 확인 요청" in fp, fp.replace("\n", " | ")[:180])
        done_texts = sw.locator("#fall-event-panel .step-done").all_inner_texts()
        check("sw_fall_steps_handoff_done_ack_current", "접수" in sw.locator("#fall-event-panel .step-current").inner_text() and any("보호자 확인" in t for t in done_texts) and any("복지사 인계" in t for t in done_texts), sw.locator("#fall-event-panel .steps").inner_text().replace("\n", " | "))
        sw.screenshot(path=str(SHOTS / "46_worker_fall_handed_off_1440.png"), full_page=True)
        sw.locator('[data-fall-action="acknowledge"]').click(); sw.wait_for_timeout(1800)
        fp = sw.locator("#fall-event-panel").inner_text()
        check("sw_fall_acknowledged", "담당자 접수" in fp and "처리 완료" in fp and "접수 완료" in fp, fp.replace("\n", " | ")[:160])
        sw.screenshot(path=str(SHOTS / "47_worker_fall_acknowledged_1440.png"), full_page=True)
        sw.locator('[data-fall-action="complete"]').click(); sw.wait_for_timeout(1800)
        fp = sw.locator("#fall-event-panel").inner_text()
        check("sw_fall_completed", "복지사가 처리 완료함" in fp and "다음 시연 준비" in fp and sw.locator("#fall-event-panel .step-done").count() == 5 and sw.locator("#fall-event-panel .step-skipped").count() == 1, f"done={sw.locator('#fall-event-panel .step-done').count()} skipped={sw.locator('#fall-event-panel .step-skipped').count()} :: {fp.replace(chr(10), ' | ')[:140]}")
        sw.screenshot(path=str(SHOTS / "48_worker_fall_completed_1440.png"), full_page=True)
        check("elder_guardian_fall_completed", wait_text(ea, "#elder-priority", "안부 확인이 끝났어요", timeout=6) and wait_text(ga, "#guardian-priority", "안부 확인이 끝났어요", timeout=6))
        ea.screenshot(path=str(SHOTS / "49_elder_a_fall_completed_390.png"), full_page=True)
        ga.screenshot(path=str(SHOTS / "50_guardian_a_fall_completed_390.png"), full_page=True)
        sw.locator('[data-fall-action="reset"]').click(); sw.wait_for_timeout(1600)
        check("sw_fall_reset", "진행 중인 가상 낙상 시연이 없어요" in sw.locator("#fall-event-panel").inner_text())
        time.sleep(2.2)
        check("elder_fall_cleared_after_reset", ea.locator("#elder-priority").inner_text().strip() == "")

        # ------------------------------------------- fall demo: elder ok path
        sw.locator("#fall-trigger").click(); sw.wait_for_timeout(1500)
        wait_text(ea, "#elder-priority", "괜찮으신가요?", timeout=6)
        ea.locator('[data-fall-response="ok"]').click(); ea.wait_for_timeout(1800)
        check("elder_fall_ok_path", "괜찮다고 알려주셨어요" in ea.locator("#elder-priority").inner_text(), ea.locator("#elder-priority").inner_text().replace("\n", " | ")[:140])
        sw.wait_for_timeout(2200)
        fp = sw.locator("#fall-event-panel").inner_text()
        skipped = sw.locator("#fall-event-panel .step-skipped").count()
        check("sw_fall_elder_ok", "본인 괜찮음 응답" in fp and "처리 완료" in fp and skipped == 3, f"skipped={skipped} :: {fp.replace(chr(10), ' | ')[:160]}")
        sw.screenshot(path=str(SHOTS / "51_worker_fall_elder_ok_1440.png"), full_page=True)
        sw.locator('[data-fall-action="complete"]').click(); sw.wait_for_timeout(1500)
        sw.locator('[data-fall-action="reset"]').click(); sw.wait_for_timeout(1500)

        # --------------------------------------- fall demo: elder need_help
        sw.locator("#fall-trigger").click(); sw.wait_for_timeout(1500)
        wait_text(ea, "#elder-priority", "괜찮으신가요?", timeout=6)
        ea.locator('[data-fall-response="need_help"]').click(); ea.wait_for_timeout(1800)
        check("elder_fall_need_help_path", "도움 요청을 전달했어요" in ea.locator("#elder-priority").inner_text(), ea.locator("#elder-priority").inner_text().replace("\n", " | ")[:140])
        sw.wait_for_timeout(2200)
        fp = sw.locator("#fall-event-panel").inner_text()
        check("sw_fall_elder_need_help", "담당 복지사 인계" in fp and "본인이 도움을 요청함" in fp and "접수하기" in fp and sw.locator("#fall-event-panel .step-skipped").count() == 1, f"skipped={sw.locator('#fall-event-panel .step-skipped').count()} :: {fp.replace(chr(10), ' | ')[:180]}")
        sw.screenshot(path=str(SHOTS / "52_worker_fall_elder_need_help_1440.png"), full_page=True)
        sw.locator('[data-fall-action="acknowledge"]').click(); sw.wait_for_timeout(1500)
        sw.locator('[data-fall-action="complete"]').click(); sw.wait_for_timeout(1500)
        sw.locator('[data-fall-action="reset"]').click(); sw.wait_for_timeout(1500)

        # ------------------------------------------- detail sensor source
        sw.goto(BASE + "/#/worker/participant/B?view=analysis", wait_until="domcontentloaded"); sw.wait_for_timeout(2000)
        sw.locator("#detail-source").select_option("sensor_simulator"); sw.wait_for_timeout(2200)
        a_text = sw.locator("#detail-tab-body").inner_text()
        check("detail_sensor_source", "센서 일별 데이터" in a_text and "센서 시뮬레이터" in a_text and "관측 불충분" in a_text, a_text.replace("\n", " | ")[:180])
        sw.screenshot(path=str(SHOTS / "53_worker_detail_sensor_source_1440.png"), full_page=True)

        for c in (ctx_sw, ctx_eb, ctx_gb, ctx_ea, ctx_ga, ctx_ec, ctx_gc):
            c.close()
        browser.close()

    failed = [c for c in checks if not c[1]]
    print("\n==== SUMMARY ====")
    print(f"checks: {len(checks)} passed: {len(checks) - len(failed)} failed: {len(failed)}")
    for name, ok, detail in failed:
        print("FAILED:", name, "::", detail)
    print("JS ERRORS:", json.dumps(errors, ensure_ascii=False, indent=1))
    (SHOTS / "web_verification.json").write_text(
        json.dumps({"base_url": BASE, "total": len(checks), "passed": len(checks) - len(failed), "failed": len(failed), "checks": checks, "errors": errors}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 1 if failed or errors else 0


if __name__ == "__main__":
    sys.exit(main())

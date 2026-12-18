"""효자신 — 어르신 상태/긴급 요청 안전성·알림·공유 중단 검증.

검증 항목:
  1. 어르신 상태 버튼 6개 각각: 괜찮아요(즉시 ok 기록), 나머지 5개(확인 시트 → 취소 시 미전송, 확인 시 need_help+메시지)
  2. 긴급 도움 요청: 확인 시트 취소(미전송) / 확인(전달) / 10초 내 중복 요청 차단
  3. 안부 확인 카드의 '도움이 필요해요' 확인 단계 및 복지사 인계
  4. 대상자별 알림 전달(A/B/C 복지사 알림, 낙상 보호자 알림이 해당 보호자에게만 전달)
  5. 보호자 공유 중단: 확인 모달 → 공유 중단, 보호자 API 403, 복지사 인계·알림

실행:
  .venv/bin/python ml/experiments/e2e/verify_hyojasin_elder_safety.py
결과: ml/reports/screenshots/hyojasin/after_safety/
"""
from __future__ import annotations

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
SHOTS = ROOT / "ml" / "reports" / "screenshots" / "hyojasin" / "after_safety"
SHOTS.mkdir(parents=True, exist_ok=True)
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
    tmp = tempfile.mkdtemp(prefix="hyojasin_safety_")
    db = os.path.join(tmp, "safety.db")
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
        if m.type == "error" and "401 (Unauthorized)" not in m.text and "403 (Forbidden)" not in m.text
        else None,
    )


def login(browser, role: str, account: str, mobile: bool, tag: str, width: int = 390, height: int = 844):
    if mobile:
        ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2, is_mobile=True, has_touch=True)
    else:
        ctx = browser.new_context(viewport={"width": width, "height": height})
    page = ctx.new_page()
    attach(page, tag)
    page.goto(BASE + "/", wait_until="networkidle")
    page.wait_for_timeout(350)
    page.locator(f'[data-role="{role}"]').click()
    page.wait_for_timeout(150)
    page.locator(f'[data-account="{account}"]').click()
    page.wait_for_timeout(1400)
    return ctx, page


def fetch_json(page, path: str):
    return page.evaluate("async (p) => { const r = await fetch(p); let d = null; try { d = await r.json(); } catch (e) {} return {status: r.status, data: d}; }", path)


def responses(page):
    res = fetch_json(page, "/api/elder/overview")
    return (res.get("data") or {}).get("my_responses") or []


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


def main() -> int:
    global BASE
    server_proc, BASE = start_server()
    print(f"[safety] base={BASE}", flush=True)
    try:
        return run_checks()
    finally:
        server_proc.terminate()
        try:
            server_proc.wait(timeout=10)
        except Exception:
            server_proc.kill()


def run_checks() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=str(CHROME))
        ctx_sw, sw = login(browser, "social_worker", "sw_kim", False, "sw", 1440, 900)
        ctx_ea, ea = login(browser, "elder", "elder_a", True, "elder_a")
        ctx_eb, eb = login(browser, "elder", "elder_b", True, "elder_b")
        ctx_ec, ec = login(browser, "elder", "elder_c", True, "elder_c")
        ctx_ga, ga = login(browser, "guardian", "guardian_a", True, "guardian_a")
        ctx_gb, gb = login(browser, "guardian", "guardian_b", True, "guardian_b")
        ctx_gc, gc = login(browser, "guardian", "guardian_c", True, "guardian_c")

        dash = fetch_json(sw, "/api/dashboard")["data"]
        case_by_pid = {p["participant"]["id"]: (p["case"]["id"] if p["case"] else None) for p in dash["participants"]}
        print("[safety] cases:", case_by_pid, flush=True)

        # ================================================= 1. 상태 버튼 6개
        check("initial_elder_a_no_responses", len(responses(ea)) == 0)
        non_ok = [
            ("sick", "몸이 아파요"),
            ("meal", "밥을 못 먹었어요"),
            ("sleep", "잠을 못 잤어요"),
            ("lonely", "적적해요"),
            ("hospital", "병원에 가야 해요"),
        ]
        for key, label in non_ok:
            before = len(responses(ea))
            ea.locator(f'[data-status-key="{key}"]').click()
            ea.wait_for_timeout(450)
            title = ea.locator(".sheet-title").inner_text() if ea.locator(".sheet-card").count() else ""
            body = ea.locator(".sheet-body").inner_text() if ea.locator(".sheet-card").count() else ""
            focused_cancel = ea.evaluate("() => document.activeElement && document.activeElement.hasAttribute('data-sheet-cancel')")
            check(f"status_{key}_opens_confirm_sheet", ea.locator(".sheet-card").count() == 1 and label in title and "도움을 요청할까요" in body and focused_cancel, title.replace("\n", " "))
            if key == "sick":
                ea.screenshot(path=str(SHOTS / "01_sheet_sick_390.png"), full_page=False)
            # 취소 → 아무것도 전송되지 않음
            ea.locator("[data-sheet-cancel]").click()
            ea.wait_for_timeout(550)
            fb = ea.locator("#elder-feedback").inner_text()
            check(f"status_{key}_cancel_sends_nothing", len(responses(ea)) == before and "요청을 보내지 않았어요" in fb and label in fb and ea.locator(".sheet-card").count() == 0, fb.replace("\n", " | ")[:120])
            # 다시 선택 → 확인 → need_help + 메시지
            ea.locator(f'[data-status-key="{key}"]').click()
            ea.wait_for_timeout(350)
            ea.locator("[data-sheet-confirm]").click()
            ea.wait_for_timeout(1700)
            rows = responses(ea)
            fb = ea.locator("#elder-feedback").inner_text()
            last_line = ea.locator("#elder-last-response").inner_text()
            ok = len(rows) == before + 1 and rows[0].get("response_type") == "need_help" and rows[0].get("message") == label and "도움 요청을 전달했어요" in fb and "전달 완료" in fb and label in fb and label in last_line
            check(f"status_{key}_confirm_sends_need_help", ok, f"rows={len(rows)} last={rows[0] if rows else None} fb={fb.replace(chr(10), ' | ')[:100]}")
            if key == "lonely":
                ea.screenshot(path=str(SHOTS / "02_sent_lonely_390.png"), full_page=True)

        # 괜찮아요: 시트 없이 바로 ok 기록
        before = len(responses(ea))
        ea.locator('[data-status-key="ok"]').click()
        ea.wait_for_timeout(1500)
        rows = responses(ea)
        fb = ea.locator("#elder-feedback").inner_text()
        check("status_ok_direct_no_sheet", ea.locator(".sheet-card").count() == 0 and len(rows) == before + 1 and rows[0].get("response_type") == "ok" and rows[0].get("message") == "" and "괜찮다고 알려주셨어요" in fb and "전달 완료" in fb, f"rows={len(rows)} fb={fb.replace(chr(10), ' | ')[:100]}")
        check("status_ok_last_response_line", "괜찮아요" in ea.locator("#elder-last-response").inner_text(), ea.locator("#elder-last-response").inner_text())
        ea.screenshot(path=str(SHOTS / "03_sent_ok_390.png"), full_page=True)

        # A는 케이스가 생기지 않고 복지사 알림 1건만 생성(일 단위 중복 방지)
        dash_a = fetch_json(sw, "/api/dashboard")["data"]
        a_entry = next(x for x in dash_a["participants"] if x["participant"]["id"] == "A")
        sw_notes_a = [n for n in dash_a["notifications"] if "본인 도움 요청" in n["message"]]
        check("elder_a_no_case_created", a_entry["case"] is None, str(a_entry["case"]))
        check("elder_a_sw_notification", len(sw_notes_a) >= 1, f"count={len(sw_notes_a)}")

        # ============================================ 2. 긴급 도움 요청 + 중복
        before = len(responses(ea))
        ea.locator("#elder-emergency").click()
        ea.wait_for_timeout(450)
        sheet_text = ea.locator(".sheet-card").inner_text() if ea.locator(".sheet-card").count() else ""
        check("emergency_sheet_text", "긴급 도움을 요청할까요?" in sheet_text and "119 신고가 아니에요" in sheet_text and "취소" in sheet_text, sheet_text.replace("\n", " | ")[:160])
        ea.screenshot(path=str(SHOTS / "04_emergency_sheet_390.png"), full_page=False)
        ea.locator("[data-sheet-cancel]").click()
        ea.wait_for_timeout(550)
        fb = ea.locator("#elder-feedback").inner_text()
        check("emergency_cancel_sends_nothing", len(responses(ea)) == before and "긴급 도움 요청을 보내지 않았어요" in fb, fb.replace("\n", " | ")[:120])
        ea.locator("#elder-emergency").click()
        ea.wait_for_timeout(350)
        ea.locator("[data-sheet-confirm]").click()
        ea.wait_for_timeout(1700)
        rows = responses(ea)
        fb = ea.locator("#elder-feedback").inner_text()
        check("emergency_confirm_sends_help_request", len(rows) == before + 1 and rows[0].get("response_type") == "help_request" and rows[0].get("message") == "긴급 도움 요청" and "긴급 도움 요청을 전달했어요" in fb and "전달 완료" in fb, f"rows={len(rows)} last={rows[0] if rows else None} fb={fb.replace(chr(10), ' | ')[:100]}")
        ea.screenshot(path=str(SHOTS / "05_emergency_sent_390.png"), full_page=True)
        # 10초 내 같은 긴급 요청 중복 → 새 응답 없음
        count_after_first = len(rows)
        notes_before = len(fetch_json(sw, "/api/notifications")["data"]["notifications"])
        ea.locator("#elder-emergency").click()
        ea.wait_for_timeout(350)
        ea.locator("[data-sheet-confirm]").click()
        ea.wait_for_timeout(1500)
        rows2 = responses(ea)
        fb = ea.locator("#elder-feedback").inner_text()
        notes_after = len(fetch_json(sw, "/api/notifications")["data"]["notifications"])
        check("emergency_duplicate_blocked", len(rows2) == count_after_first and "방금 전달한 요청" in fb and notes_after == notes_before, f"rows {count_after_first}->{len(rows2)} notes {notes_before}->{notes_after} fb={fb.replace(chr(10), ' | ')[:100]}")

        # ============================== 3. 안부 확인 카드 '도움이 필요해요' + B 인계
        eb_before = len(responses(eb))
        eb.locator('[data-checkin-response="need_help"]').click()
        eb.wait_for_timeout(450)
        check("checkin_need_help_opens_sheet", eb.locator(".sheet-card").count() == 1 and "도움을 요청할까요?" in eb.locator(".sheet-title").inner_text(), eb.locator(".sheet-card").inner_text().replace("\n", " | ")[:120])
        eb.locator("[data-sheet-cancel]").click()
        eb.wait_for_timeout(550)
        check("checkin_need_help_cancel_sends_nothing", len(responses(eb)) == eb_before and "요청을 보내지 않았어요" in eb.locator("#elder-feedback").inner_text())
        eb.locator('[data-checkin-response="need_help"]').click()
        eb.wait_for_timeout(350)
        eb.locator("[data-sheet-confirm]").click()
        eb.wait_for_timeout(1700)
        rows_b = responses(eb)
        check("checkin_need_help_confirm", len(rows_b) == eb_before + 1 and rows_b[0].get("response_type") == "need_help" and rows_b[0].get("message") == "도움이 필요해요" and "도움 요청을 전달했어요" in eb.locator("#elder-feedback").inner_text(), f"last={rows_b[0] if rows_b else None}")
        # 복지사: B 케이스 인계 + 전이 메시지 + 알림
        case_b = fetch_json(sw, f"/api/cases/{case_by_pid['B']}")["data"]
        trans_b = case_b.get("transitions") or []
        handoff_b = [t for t in trans_b if str(t.get("event", "")).startswith("handoff:")]
        check("sw_case_b_handoff_from_elder", case_b["case"]["status"] == "social_worker_confirmed" and len(handoff_b) == 1 and handoff_b[0]["detail"].get("message") == "도움이 필요해요", f"status={case_b['case']['status']} handoff={handoff_b[:1]}")
        sw_notes = fetch_json(sw, "/api/notifications")["data"]["notifications"]
        b_notes = [n for n in sw_notes if n.get("case_id") == case_by_pid["B"] and n.get("kind") == "handoff"]
        check("sw_notification_for_b_case", len(b_notes) == 1, f"count={len(b_notes)}")
        # 다른 상태(적적해요)를 추가로 보내도 B 케이스 인계 알림은 중복되지 않음
        eb.locator('[data-status-key="lonely"]').click()
        eb.wait_for_timeout(350)
        eb.locator("[data-sheet-confirm]").click()
        eb.wait_for_timeout(1700)
        rows_b2 = responses(eb)
        sw_notes2 = fetch_json(sw, "/api/notifications")["data"]["notifications"]
        b_notes2 = [n for n in sw_notes2 if n.get("case_id") == case_by_pid["B"] and n.get("kind") == "handoff"]
        case_b2 = fetch_json(sw, f"/api/cases/{case_by_pid['B']}")["data"]
        check("server_duplicate_handoff_no_extra_notification", len(rows_b2) == len(rows_b) + 1 and rows_b2[0].get("message") == "적적해요" and len(b_notes2) == 1 and case_b2["case"]["status"] == "social_worker_confirmed", f"rows={len(rows_b2)} b_notes={len(b_notes2)} status={case_b2['case']['status']}")
        # 보호자 B: 보호자 확인 없이 전달됨 + 생략 단계 표시
        gb_ok = wait_until(lambda: "보호자 확인 없이 담당 복지사에게 전달됐어요" in gb.locator("#guardian-progress").inner_text(), 6)
        check("guardian_b_skipped_step_display", gb_ok and gb.locator("#guardian-progress .step-skipped").count() == 1, gb.locator("#guardian-progress").inner_text().replace("\n", " | ")[:160])
        gb.screenshot(path=str(SHOTS / "06_guardian_b_skipped_390.png"), full_page=True)

        # ============================ 4. 낙상 보호자 알림: 대상자별 전달
        sw.goto(BASE + "/#/worker/fall", wait_until="domcontentloaded")
        sw.wait_for_timeout(1400)
        sw.locator("#fall-trigger").click()
        sw.wait_for_timeout(1500)
        ea_urgent = wait_until(lambda: "괜찮으신가요?" in ea.locator("#elder-priority").inner_text(), 6)
        check("fall_triggered_for_a", ea_urgent)
        ea.screenshot(path=str(SHOTS / "07_elder_a_fall_urgent_390.png"), full_page=True)
        ga_urgent = wait_until(lambda: "어르신의 안부 확인이 필요해요" in ga.locator("#guardian-priority").inner_text(), 24)
        check("guardian_a_fall_request_after_timeout", ga_urgent, ga.locator("#guardian-priority").inner_text().replace("\n", " | ")[:140])
        ga_notes = fetch_json(ga, "/api/notifications")["data"]["notifications"]
        gb_notes = fetch_json(gb, "/api/notifications")["data"]["notifications"]
        gc_notes = fetch_json(gc, "/api/notifications")["data"]["notifications"]
        check("guardian_a_receives_fall_notification", any("보호자 확인 요청" in n.get("message", "") for n in ga_notes), f"count={len(ga_notes)}")
        check("other_guardians_no_fall_notification", not any("보호자 확인 요청" in n.get("message", "") for n in gb_notes + gc_notes), f"gb={len(gb_notes)} gc={len(gc_notes)}")
        ga.screenshot(path=str(SHOTS / "08_guardian_a_fall_request_390.png"), full_page=True)
        # 시연 종료(초기화)
        sw.locator('[data-fall-action="reset"]').click()
        sw.wait_for_timeout(1500)
        check("fall_reset_after_notification_check", "진행 중인 가상 낙상 시연이 없어요" in sw.locator("#fall-event-panel").inner_text())

        # ==================================== 5. 보호자 공유 중단 (참여자 C)
        check("guardian_c_request_card_before", gc.locator("#guardian-priority .request-card").count() == 1)
        gc.locator("#guardian-decline").click()
        gc.wait_for_timeout(450)
        modal_text = gc.locator(".modal-card").inner_text() if gc.locator(".modal-card").count() else ""
        check("sharing_decline_confirm_modal", "공유를 중단할까요?" in modal_text, modal_text.replace("\n", " | ")[:120])
        gc.locator("[data-modal-ok]").click()
        gc.wait_for_timeout(2000)
        gc.screenshot(path=str(SHOTS / "09_guardian_c_sharing_stopped_390.png"), full_page=True)
        check("guardian_c_sharing_stopped_ui", "공유가 중단됐어요" in gc.locator("#guardian-status").inner_text() and gc.locator("#guardian-priority .request-card").count() == 0 and "공유 중단" in gc.locator("#guardian-progress").inner_text(), gc.locator("#guardian-status").inner_text().replace("\n", " | ")[:100] + " || " + gc.locator("#guardian-progress").inner_text().replace("\n", " | ")[:140])
        check("guardian_c_no_error_toast", gc.locator(".toast-error").count() == 0)
        gc_sum = fetch_json(gc, "/api/guardian/summary")
        gc_rt = fetch_json(gc, "/api/realtime")
        check("guardian_c_api_forbidden_after_decline", gc_sum["status"] == 403 and gc_rt["status"] == 403, f"summary={gc_sum['status']} realtime={gc_rt['status']}")
        case_c = fetch_json(sw, f"/api/cases/{case_by_pid['C']}")["data"]
        trans_c = case_c.get("transitions") or []
        handoff_c = [t for t in trans_c if str(t.get("event", "")).startswith("handoff:")]
        check("sw_case_c_handoff_sharing_declined", case_c["case"]["status"] == "social_worker_confirmed" and len(handoff_c) == 1 and handoff_c[0]["detail"].get("event_type") == "sharing_declined", f"status={case_c['case']['status']} handoff={handoff_c[:1]}")
        sw_notes_c = fetch_json(sw, "/api/notifications")["data"]["notifications"]
        c_notes = [n for n in sw_notes_c if n.get("case_id") == case_by_pid["C"] and n.get("kind") == "handoff"]
        check("sw_notification_for_c_sharing_declined", len(c_notes) == 1, f"count={len(c_notes)}")

        for c in (ctx_sw, ctx_ea, ctx_eb, ctx_ec, ctx_ga, ctx_gb, ctx_gc):
            c.close()
        browser.close()

    failed = [c for c in checks if not c[1]]
    print("\n==== SUMMARY ====")
    print(f"checks: {len(checks)} passed: {len(checks) - len(failed)} failed: {len(failed)}")
    for name, ok, detail in failed:
        print("FAILED:", name, "::", detail)
    print("JS ERRORS:", json.dumps(errors, ensure_ascii=False, indent=1))
    (SHOTS / "elder_safety_verification.json").write_text(
        json.dumps({"total": len(checks), "passed": len(checks) - len(failed), "failed": len(failed), "checks": checks, "errors": errors}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 1 if failed or errors else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Browser E2E for real v3 backend flow (isolated schema/server only).

Verifies: worker login -> real AI review list -> approve 1 / reject 1 / rest held
-> guardian login (separate browser context) sees only the approved 1 -> guardian
request help -> worker sees request and advances stage. Also verifies live sensor
chart with a synthetic batch sent only to the isolated test server.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8109")
BACKEND = os.environ.get("E2E_BACKEND", "http://127.0.0.1:8198")
PASSWORD = os.environ.get("DEMO_PASSWORD", "")
CHROME_CANDIDATES = sorted(Path.home().glob("Library/Caches/ms-playwright/chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
CHROME = str(CHROME_CANDIDATES[-1]) if CHROME_CANDIDATES else None
checks = []


def check(name, cond, detail=""):
    checks.append({"name": name, "ok": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail else ""), flush=True)
    return bool(cond)


def post_batch(device_id, side, seq, boot, peak=1800):
    key = dict(item.split(":", 1) for item in os.environ.get("DEVICE_KEYS", "").split(",") if ":" in item)[device_id]
    now = int(time.time() * 1000) - 980
    samples = [[i * 20, 0, 0, 4096, 0, 0, 0, 200, 100] for i in range(50)]
    samples[-1][7] = peak
    payload = {
        "device_id": device_id, "side": side, "fw": "synthetic-browser-test", "boot": boot,
        "hz": 50, "seq": seq, "t0_ms": now, "clock": "ntp", "rssi": -50, "samples": samples,
        "events": [{"type": "heel_strike", "t": 100}, {"type": "ball_load", "t": 200}, {"type": "toe_off", "t": 700}],
        "minute": None, "alert": None,
    }
    req = urllib.request.Request(
        BACKEND + "/api/v1/ingest/batch", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "X-Device-Key": key},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode())


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True) if CHROME else p.chromium.launch(headless=True)
        worker_ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        guardian_ctx = browser.new_context(viewport={"width": 390, "height": 844})
        wp = worker_ctx.new_page()
        gp = guardian_ctx.new_page()
        js_errors = []
        wp.on("pageerror", lambda e: js_errors.append(("worker", str(e))))
        gp.on("pageerror", lambda e: js_errors.append(("guardian", str(e))))

        # Worker login (real /auth/login)
        wp.goto(BASE + "/#/login")
        wp.fill("#login-username", "worker1")
        wp.fill("#login-password", PASSWORD)
        wp.click("#login-submit")
        wp.wait_for_selector(".worker-shell", timeout=15000)
        wp.wait_for_timeout(800)
        check("worker_login_real_server", "/#/worker" in wp.url, wp.url)

        # Live sensor chart on elder 9 (synthetic batches isolated server only)
        status, body = post_batch("SL01-L", "L", 1, 880001, peak=1700)
        check("synthetic_left_stored_isolated", status == 200 and body.get("stored") is True, str(body))
        time.sleep(0.2)
        status, body = post_batch("SL01-R", "R", 1, 880002, peak=1900)
        check("synthetic_right_stored_isolated", status == 200 and body.get("stored") is True, str(body))
        wp.goto(BASE + "/#/worker/elder/9")
        wp.wait_for_selector(".live-grid", timeout=10000)
        wp.wait_for_timeout(700)
        lgrid = wp.locator(".live-grid").inner_text()
        check("live_sensor_chart_rendered", "수신 중" in lgrid and "1,700" in lgrid, lgrid[:160])
        before_live = wp.locator(".pressure-foot").first.inner_text()
        status, body = post_batch("SL01-L", "L", 2, 880001, peak=3200)
        wp.wait_for_timeout(5600)
        after_live = wp.locator(".pressure-foot").first.inner_text()
        check("live_sensor_1s_polling_updates", before_live != after_live and "3,200" in after_live, after_live[:120])

        # Worker review page (real recommendations)
        wp.goto(BASE + "/#/worker/review/6")
        wp.wait_for_selector(".review-detail", timeout=15000)
        wp.wait_for_timeout(700)
        body_text = wp.locator("body").inner_text()
        check("real_review_shows_elder_b", "어르신 B" in body_text, "")
        check("real_review_has_candidates", wp.locator(".real-candidate").count() >= 3, f"candidates={wp.locator('.real-candidate').count()}")
        check("no_example_mode_banner", "예시 모드" not in body_text, "")
        check("real_review_has_rag_evidence", "공공데이터 원문" in body_text, "")
        desired = [("노인일자리 및 사회활동 지원사업", "approved", "suitable"), ("안부살핌 우편서비스 사업", "rejected", "inappropriate"), ("정신건강 심리상담 바우처사업", "held", "no_need"), ("노인맞춤돌봄서비스", "held", "no_need")]
        for name, decision, code in desired:
            card = wp.locator(".real-candidate", has_text=name).first
            card.locator(f'[data-decision="{decision}"]').click()
            wp.wait_for_timeout(300)
            card = wp.locator(".real-candidate", has_text=name).first
            card.locator("[data-reason-code]").select_option(code)
            wp.wait_for_timeout(300)
            if decision == "approved":
                card = wp.locator(".real-candidate", has_text=name).first
                card.locator("[data-guardian-message]").fill("최근 외출이 줄어 사회활동 지원을 안내드려요.")
                wp.wait_for_timeout(200)
        approve_btn = wp.locator('[data-action="approve"]')
        check("approve_button_enabled_after_review_decisions", not approve_btn.is_disabled(), approve_btn.get_attribute("title") or "")
        approve_btn.click()
        wp.wait_for_selector("#modal-root .modal-card", timeout=5000)
        wp.locator("#modal-root [data-modal-ok]").click()
        wp.wait_for_timeout(1800)
        detail_text = wp.locator("body").inner_text()
        check("worker_approval_saved_to_server", "승인 완료" in detail_text, detail_text[:200])
        check("worker_no_fake_notification_sent", "보호자에게 전달됐어요" not in detail_text and "알림 전송됨" not in detail_text, "")

        # Guardian separate browser context
        gp.goto(BASE + "/#/login")
        gp.fill("#login-username", "guardian1")
        gp.fill("#login-password", PASSWORD)
        gp.click("#login-submit")
        gp.wait_for_selector(".guardian-app", timeout=15000)
        gp.wait_for_timeout(1200)
        gtext = gp.locator("body").inner_text()
        check("guardian_sees_only_approved_service", "노인일자리 및 사회활동 지원사업" in gtext, "")
        check("guardian_not_sees_unapproved", "안부살핌 우편서비스 사업" not in gtext and "정신건강 심리상담" not in gtext and "노인맞춤돌봄서비스" not in gtext, "")
        check("guardian_sees_approved_one_card", gp.locator(".service-card").count() == 1, f"cards={gp.locator('.service-card').count()}")
        gp.locator(".service-card").first.click()
        gp.wait_for_selector("[data-request-help]", timeout=8000)
        gp.wait_for_timeout(300)
        gp.locator("[data-request-help]").click()
        gp.wait_for_timeout(1400)
        gdetail = gp.locator("body").inner_text()
        check("guardian_help_request_saved", "도움 요청 완료" in gdetail or "신청 도움을 요청했어요" in gdetail, "")
        gp.reload()
        gp.wait_for_selector("[data-request-help]", timeout=10000)
        gp.wait_for_timeout(800)
        check("guardian_request_persists_after_reload", gp.locator("[data-request-help]").is_disabled(), "")

        # Worker request list + advance
        wp.goto(BASE + "/#/worker/requests")
        wp.wait_for_timeout(1200)
        wreq = wp.locator("body").inner_text()
        check("worker_sees_guardian_request", "어르신 B" in wreq and "노인일자리 및 사회활동 지원사업" in wreq and "신청 도움 요청" in wreq, "")
        adv = wp.locator("[data-advance-request]").first
        check("worker_advance_button_visible", adv.count() > 0, "")
        if adv.count() > 0:
            adv.click()
            wp.wait_for_timeout(1200)
            check("worker_advance_stage_saved", "신청 진행 중" in wp.locator("body").inner_text(), "")

        # Elder page sensor is separate from real elder 9 (no fabricated data in demo DB); done on isolated clone only.
        check("no_js_errors", len(js_errors) == 0, str(js_errors))
        browser.close()
    out = {"ok": all(c["ok"] for c in checks), "checks": checks, "synthetic_sensor_only_isolated": True}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    Path("/Users/<user>/Lee/대외활동/Farming/v3_runtime/verification_real_flow.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

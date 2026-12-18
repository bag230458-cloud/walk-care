from playwright.sync_api import sync_playwright
import os
from pathlib import Path
import json
EXE=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
BASE=os.environ.get("PRESENTATION_WEB_URL", "http://127.0.0.1:8100")
def check(cond,msg):
    print(("PASS " if cond else "FAIL ")+msg)
    if not cond: raise AssertionError(msg)
with sync_playwright() as p:
    b=p.chromium.launch(headless=True, executable_path=EXE)
    errs=[]
    def mk():
        c=b.new_context(viewport={"width":1440,"height":1000}); pg=c.new_page()
        pg.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type in ("error","warning") else None)
        pg.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        return c,pg
    c,pg=mk(); pg.goto(BASE+"/", wait_until="networkidle")
    pg.locator('.role-card[data-role="worker"]').click(); pg.locator('.demo-account[data-username="worker1"]').click(); pg.wait_for_selector(".worker-shell"); pg.wait_for_timeout(1800)
    check("어르신 B" in pg.locator(".elder-row-v3").first.inner_text() and "50~65점" in pg.locator(".elder-row-v3").first.inner_text(), "presentation worker today: elder B first, 50~65 range")
    pg.locator('[data-nav="review"]').click(); pg.wait_for_timeout(1800)
    check(pg.locator(".real-candidate").count()==4, "presentation review: 4 service candidates")
    check(pg.locator(".real-candidate", has_text="검토 대기").count()==4, "presentation review: all 4 services pending")
    check(pg.locator('[data-action="approve"]').is_disabled(), "presentation review: approve disabled before selection")
    pg.screenshot(path="/Users/<user>/Lee/대외활동/Farming/v3_runtime/screenshots/final_00_presentation_review_pending.png", full_page=True)
    c.close()
    c,pg=mk(); pg.goto(BASE+"/", wait_until="networkidle")
    pg.locator('.role-card[data-role="guardian"]').click(); pg.locator('.demo-account[data-username="guardian1"]').click(); pg.wait_for_selector(".guardian-v3"); pg.wait_for_timeout(1500)
    check(pg.locator(".service-card").count()==0, "presentation guardian1: 0 approved services before approval")
    check("어르신 B" in pg.locator("#guardian-main").inner_text(), "presentation guardian1: connected elder B shown")
    c.close()
    print("ERRORS:", errs)
    check(len(errs)==0, "no console/page errors")
    b.close()

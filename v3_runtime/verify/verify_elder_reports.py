from playwright.sync_api import sync_playwright
import os
from pathlib import Path
import json
EXE=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
BASE=os.environ.get("VERIFY_WEB_URL", "http://127.0.0.1:8110")
OUT=str(Path(__file__).resolve().parents[2] / "v3_runtime" / "screenshots")
def check(cond,msg):
    print(("PASS " if cond else "FAIL ")+msg)
    if not cond: raise AssertionError(msg)
def login(page, role, username, sel):
    page.goto(BASE+"/", wait_until="networkidle")
    page.locator(f'.role-card[data-role="{role}"]').click()
    page.locator(f'.demo-account[data-username="{username}"]').click()
    page.wait_for_selector(sel, timeout=10000); page.wait_for_timeout(1200)
with sync_playwright() as p:
    b=p.chromium.launch(headless=True, executable_path=EXE)
    errs=[]
    def mk():
        c=b.new_context(viewport={"width":390,"height":844}); pg=c.new_page()
        pg.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type in ("error","warning") else None)
        pg.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        return c,pg
    c,pg=mk(); login(pg,"elder","elder2",".elder-app")
    check(pg.locator('[data-report-kind]').count()==7, "elder2: 6 status buttons + SOS button enabled")
    pg.locator('[data-report-kind="sick"]').click(); pg.wait_for_selector(".modal-card")
    check("몸이 아파요" in pg.locator(".modal-card").inner_text(), "elder2: sick confirmation modal")
    pg.locator("[data-modal-ok]").click(); pg.wait_for_timeout(1200)
    t=pg.locator(".elder-main").inner_text()
    check("‘몸이 아파요’ 상태를 전달했어요" in t, "elder2: sick report success message")
    check("최근에 전한 상태" in t and "몸이 아파요" in t, "elder2: last report card updated")
    pg.screenshot(path=OUT+"/final_20_elder2_status_sick.png", full_page=True)
    pg.locator('[data-report-kind="ok"]').click(); pg.wait_for_timeout(1200)
    t=pg.locator(".elder-main").inner_text()
    check("‘괜찮아요’ 상태를 전달했어요" in t, "elder2: ok report success without modal")
    c.close()
    c,pg=mk(); login(pg,"elder","elder1",".elder-app")
    pg.locator('[data-report-kind="sos"]').click(); pg.wait_for_selector(".modal-card")
    mt=pg.locator(".modal-card").inner_text()
    check("긴급 도움을 요청할까요" in mt and "119" in mt, "elder1: SOS confirmation modal with 119 guidance")
    pg.locator("[data-modal-ok]").click(); pg.wait_for_timeout(1400)
    t=pg.locator(".elder-main").inner_text()
    check("긴급 도움 요청을 전달했어요" in t, "elder1: SOS report success")
    check("케이스 #" in t, "elder1: SOS case id shown")
    pg.screenshot(path=OUT+"/final_21_elder1_sos.png", full_page=True)
    c.close()
    print("ERRORS:", errs)
    check(len(errs)==0, "no console/page errors")
    b.close()

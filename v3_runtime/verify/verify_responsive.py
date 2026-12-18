from playwright.sync_api import sync_playwright
import os
from pathlib import Path
import json
EXE=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
BASE=os.environ.get("VERIFY_WEB_URL", "http://127.0.0.1:8110")
OUT=str(Path(__file__).resolve().parents[2] / "v3_runtime" / "screenshots")
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: raise AssertionError(msg)
def login(page, role, username, sel):
    page.goto(BASE+"/", wait_until="networkidle")
    page.locator(f'.role-card[data-role="{role}"]').click()
    page.locator(f'.demo-account[data-username="{username}"]').click()
    page.wait_for_selector(sel, timeout=10000); page.wait_for_timeout(1200)
def overflow(page): return page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
def btn_heights(page, sel): return page.eval_on_selector_all(sel, "els => els.map(e => ({h: e.getBoundingClientRect().height, sw: e.scrollWidth, cw: e.clientWidth, text: e.innerText.slice(0,20)}))")
with sync_playwright() as p:
    b=p.chromium.launch(headless=True, executable_path=EXE)
    errs=[]
    def mk(viewport):
        ctx=b.new_context(viewport=viewport); page=ctx.new_page()
        page.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type in ("error","warning") else None)
        page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        return ctx, page
    wctx, wp = mk({"width":1440,"height":1000}); login(wp,"worker","worker1",".worker-shell")
    gctx, gp = mk({"width":430,"height":932}); login(gp,"guardian","guardian1",".guardian-v3")
    ectx, ep = mk({"width":390,"height":844}); login(ep,"elder","elder2",".elder-app")
    actx, ap = mk({"width":1280,"height":900}); login(ap,"admin","admin1",".admin-v3")
    for w in [360, 390, 768, 1280, 1440]:
        print(f"--- width {w}")
        wp.set_viewport_size({"width":w,"height":900})
        wp.goto(BASE+"/#/worker"); wp.wait_for_timeout(1300)
        check(overflow(wp)<=1, f"{w}px worker today no overflow ({overflow(wp)})")
        wp.goto(BASE+"/#/worker/review"); wp.wait_for_timeout(1500)
        check(overflow(wp)<=1, f"{w}px worker review list no overflow ({overflow(wp)})")
        if w < 1100:
            check(wp.locator(".review-list-pane").is_visible() and not wp.locator(".review-detail-pane").is_visible(), f"{w}px review list only before selection")
            wp.locator(".review-item").first.click(); wp.wait_for_timeout(1400)
            check(wp.locator(".review-detail-pane").is_visible() and not wp.locator(".review-list-pane").is_visible(), f"{w}px review detail only after selection")
            check(wp.locator(".mobile-only").first.is_visible(), f"{w}px review back button visible")
        else:
            check(wp.locator(".review-list-pane").is_visible() and wp.locator(".review-detail-pane").is_visible(), f"{w}px review list+detail side by side")
            lb=wp.locator(".review-list-pane").bounding_box(); db=wp.locator(".review-detail-pane").bounding_box()
            check(db["x"] > lb["x"]+lb["width"]-2, f"{w}px review detail right of list")
        check(overflow(wp)<=1, f"{w}px worker review detail no overflow ({overflow(wp)})")
        for sel, minh, label in [('[data-action="approve"]',58,"approve"), ('.decision-btn',44,"decision"), ('.filter-chip',44,"filter")]:
            hs=btn_heights(wp, sel)
            if hs:
                check(all(x["h"]>=minh-0.5 for x in hs), f"{w}px worker {label} buttons >= {minh}px (min {min(x['h'] for x in hs):.1f})")
                check(all(x["sw"]<=x["cw"]+1 for x in hs), f"{w}px worker {label} buttons no text clipping")
        if w in (360,390,768,1440): wp.screenshot(path=OUT+f"/final_resp_worker_review_{w}.png", full_page=True)
        # worker elder B detail
        wp.goto(BASE+"/#/worker/elder/2"); wp.wait_for_timeout(1500)
        check(overflow(wp)<=1, f"{w}px worker elder detail no overflow ({overflow(wp)})")
        if w in (360,1440): wp.screenshot(path=OUT+f"/final_resp_worker_elder_{w}.png", full_page=True)
        # guardian list/detail
        gp.set_viewport_size({"width":w,"height":900})
        gp.goto(BASE+"/#/guardian"); gp.wait_for_timeout(1300)
        check(overflow(gp)<=1, f"{w}px guardian list no overflow ({overflow(gp)})")
        gw=gp.evaluate("document.querySelector('.guardian-v3').getBoundingClientRect().width")
        check(gw<=480.5, f"{w}px guardian max-width <= 480 ({gw:.1f})")
        pad=gp.evaluate("getComputedStyle(document.querySelector('.guardian-main')).paddingLeft")
        check(abs(float(pad.replace('px',''))-20)<0.6, f"{w}px guardian side padding 20px ({pad})")
        fs=gp.evaluate("parseFloat(getComputedStyle(document.querySelector('.guardian-v3 .service-card-desc, .guardian-v3 .v3-body-text')).fontSize)")
        check(fs>=17, f"{w}px guardian body font >= 17px ({fs})")
        if gp.locator(".service-card").count():
            gp.locator(".service-card").first.click(); gp.wait_for_timeout(1200)
            check(overflow(gp)<=1, f"{w}px guardian detail no overflow ({overflow(gp)})")
            hs=btn_heights(gp, ".guardian-v3 .btn")
            check(all(x["h"]>=44-0.5 for x in hs), f"{w}px guardian buttons >= 44px (min {min(x['h'] for x in hs):.1f})")
            prim=btn_heights(gp, ".guardian-v3 .btn-primary")
            check(all(x["h"]>=58-0.5 for x in prim), f"{w}px guardian primary buttons >= 58px (min {min(x['h'] for x in prim):.1f})")
            check(all(x["sw"]<=x["cw"]+1 for x in hs), f"{w}px guardian buttons no text clipping")
            if w in (360,390,768,1440): gp.screenshot(path=OUT+f"/final_resp_guardian_detail_{w}.png", full_page=True)
        # elder
        ep.set_viewport_size({"width":w,"height":900}); ep.goto(BASE+"/#/elder"); ep.wait_for_timeout(1200)
        check(overflow(ep)<=1, f"{w}px elder no overflow ({overflow(ep)})")
        if w in (360,390,1440): ep.screenshot(path=OUT+f"/final_resp_elder_{w}.png", full_page=True)
        # admin
        ap.set_viewport_size({"width":w,"height":900}); ap.goto(BASE+"/#/admin"); ap.wait_for_timeout(1200)
        check(overflow(ap)<=1, f"{w}px admin no overflow ({overflow(ap)})")
    print("ERRORS:", json.dumps(errs, ensure_ascii=False, indent=1))
    check(len(errs)==0, "no console/page errors")
    b.close()

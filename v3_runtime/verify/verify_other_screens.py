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
with sync_playwright() as p:
    b=p.chromium.launch(headless=True, executable_path=EXE)
    errs=[]
    def mk(viewport=None):
        ctx=b.new_context(viewport=viewport or {"width":1440,"height":1000}); page=ctx.new_page()
        page.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type in ("error","warning") else None)
        page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        return ctx, page
    # worker elder 9 + tools
    wctx, wp = mk(); login(wp,"worker","worker1",".worker-shell")
    wp.goto(BASE+"/#/worker/elder/9"); wp.wait_for_timeout(1600)
    d=wp.locator("#worker-main").inner_text()
    check("미수신" in d and "0걸음이나 활동 감소로 해석하지 않아요" in d, "elder 9: live 미수신 guidance")
    check("자이로센서 변화" in d and "미제공" in d, "elder 9: gyro not provided")
    parts=wp.locator(".pressure-part strong").all_inner_texts()
    check(len(parts)==4 and all(x.strip()=="미수신" for x in parts), f"elder 9: pressure values all 미수신 (got {parts})")
    check("실측 수신 데이터가 없어요" in d, "elder 9: no fake values")
    wp.screenshot(path=OUT+"/final_13_worker_elder_9_sensor_down.png", full_page=True)
    wp.locator('[data-nav="tools"]').click(); wp.wait_for_timeout(1600)
    t=wp.locator("#worker-main").inner_text()
    check("핵심 시나리오" in t and "추가 시나리오" in t and "reset_demo_state.sh" in t, "tools: scenario + reset command")
    check("어르신 B · 케이스 #6" in t and "미수신" in t, "tools: real case + live9 status")
    for key, expect in [("cases","실서버 GET /cases"),("score","돌봄 필요도"),("live9","received_at:null"),("welfare","실서버 GET /welfare/services"),("places","실서버 GET /places/nearby"),("weather","실서버 GET /weather/alerts")]:
        wp.locator(f'[data-real-api="{key}"]').click(); wp.wait_for_timeout(800)
        tt=wp.locator("#worker-main").inner_text()
        check(expect in tt, f"tools API check {key}: {expect}")
    wp.screenshot(path=OUT+"/final_14_worker_tools.png", full_page=True)
    # elder2
    ectx, ep = mk({"width":390,"height":844}); login(ep,"elder","elder2",".elder-app")
    et=ep.locator(".elder-main").inner_text()
    check("현재 상태" in et and ("오늘 걸음 기록 있음" in et or "아직 수신 전" in et), "elder2: current state shown")
    check("1,850" in et, "elder2: today steps 1,850 shown")
    check("슬리퍼 상태 미측정" in et, "elder2: slipper connection state shown")
    check("평소 대비 활동량 변화" in et and ("평소 기준선 정보가 아직 없어" in et or "비교할 수 없어요" in et), "elder2: activity comparison honest")
    check("오늘의 상태 선택" in et and "실서버 전달" in et, "elder2: status selection connected to real server")
    check(ep.locator(".elder-preview-grid .status-btn").count()==6 and all(ep.locator(".elder-preview-grid .status-btn").nth(i).is_enabled() for i in range(6)), "elder2: 6 status buttons enabled")
    check("긴급 도움 요청" in et and "119" in et, "elder2: emergency guidance")
    ep.screenshot(path=OUT+"/final_15_elder2_real.png", full_page=True)
    # elder1
    e1ctx, e1p = mk({"width":390,"height":844}); login(e1p,"elder","elder1",".elder-app")
    e1t=e1p.locator(".elder-main").inner_text()
    check("미수신 (슬리퍼 신호 없음)" in e1t and "슬리퍼 신호 없음" in e1t, "elder1: slipper no signal / 미수신")
    check("공유 안 함" in e1t, "elder1: location consent off")
    e1p.screenshot(path=OUT+"/final_16_elder1_real.png", full_page=True)
    # admin
    actx, ap = mk(); login(ap,"admin","admin1",".admin-v3")
    check(ap.locator(".elder-row-v3").count()==9, "admin: 9 elders")
    ap.locator('.elder-row-v3', has_text="어르신 B").click(); ap.wait_for_timeout(1500)
    at=ap.locator("#admin-main").inner_text()
    check("실시간 센서 수신 상태 (실서버)" in at and "없음(미수신)" in at, "admin: live sensor status")
    check("스마트폰 위치 정보 (실서버)" in at, "admin: location metadata")
    ap.screenshot(path=OUT+"/final_17_admin_elder_B.png", full_page=True)
    ap.goto(BASE+"/#/admin/tools"); ap.wait_for_timeout(1500)
    at=ap.locator("#admin-main").inner_text()
    check("reset_demo_state.sh" in at and "어르신 B · 케이스 #6" in at, "admin tools: real status + reset guidance")
    ap.screenshot(path=OUT+"/final_18_admin_tools.png", full_page=True)
    # guardian1 with approved service + request institution_confirmed
    gctx, gp = mk({"width":430,"height":932}); login(gp,"guardian","guardian1",".guardian-v3")
    gt=gp.locator("#guardian-main").inner_text()
    check(gp.locator(".service-card").count()==1 and "기관 접수 확인" in gt, "guardian1: approved service + institution_confirmed status")
    check("어르신 B" in gt and "평소보다 활동이 줄었어요" in gt, "guardian1: connected elder current state")
    gp.screenshot(path=OUT+"/final_19_guardian1_after_flow.png", full_page=True)
    print("ERRORS:", json.dumps(errs, ensure_ascii=False, indent=1))
    check(len(errs)==0, "no console/page errors")
    b.close()

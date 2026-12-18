from playwright.sync_api import sync_playwright
import os
from pathlib import Path
import json, re, time, urllib.request
EXE=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
BASE=os.environ.get("VERIFY_WEB_URL", "http://127.0.0.1:8110")
if not os.environ.get("DEMO_PASSWORD"):
    raise SystemExit("DEMO_PASSWORD is required (set the local demo password in the environment)")
OUT=str(Path(__file__).resolve().parents[2] / "v3_runtime" / "screenshots")
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: raise AssertionError(msg)
def login(page, role, username, sel):
    page.goto(BASE+"/", wait_until="networkidle")
    page.locator(f'.role-card[data-role="{role}"]').click()
    page.locator(f'.demo-account[data-username="{username}"]').click()
    page.wait_for_selector(sel, timeout=10000)
    page.wait_for_timeout(1200)
def api(path, token):
    req=urllib.request.Request(os.environ.get("VERIFY_BACKEND_URL", "http://127.0.0.1:8111") + "/api/v1"+path, headers={"Authorization":"Bearer "+token})
    with urllib.request.urlopen(req, timeout=10) as r: return json.loads(r.read().decode())
def token(username):
    req=urllib.request.Request("http://127.0.0.1:8111/api/v1/auth/login", data=json.dumps({"username":username,"password":os.environ.get("DEMO_PASSWORD", "")}).encode(), headers={"Content-Type":"application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r: return json.loads(r.read().decode())["token"]
with sync_playwright() as p:
    b=p.chromium.launch(headless=True, executable_path=EXE)
    errs=[]
    def mk(viewport=None):
        ctx=b.new_context(viewport=viewport or {"width":1440,"height":1000})
        page=ctx.new_page()
        page.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type in ("error","warning") else None)
        page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        return ctx, page
    # ---------- Worker context
    wctx, wp = mk()
    login(wp,"worker","worker1",".worker-shell")
    check("어르신 B" in wp.locator(".elder-row-v3").first.inner_text(), "worker today: elder B is first priority")
    check("50~65점" in wp.locator(".elder-row-v3").first.inner_text(), "worker today: partial score range 50~65 shown")
    check("미해결 이관" in wp.locator(".elder-row-v3").first.inner_text(), "worker today: unresolved escalation label shown")
    wp.screenshot(path=OUT+"/final_01_worker_today.png", full_page=True)
    # elder B detail
    wp.locator(".elder-row-v3").first.click(); wp.wait_for_timeout(1400)
    d=wp.locator("#worker-main").inner_text()
    check("50~65점" in d and "일부 정보 부족" in d, "elder detail: partial score range + reason")
    check("복지서비스 이용 여부" in d and "보폭(걸음 길이) 데이터" in d, "elder detail: missing items listed")
    check("평소 4,000걸음에서 최근 1,875걸음으로 53.1% 줄었어요" in d, "elder detail: activity change summary")
    check("실시간 센서" in d and "미수신" in d, "elder detail: live sensor shows 미수신")
    check("자이로센서 변화" in d and "미제공" in d, "elder detail: gyro not provided clearly marked")
    check("AI 추천 검토 열기" in d, "elder detail: link to AI review")
    wp.screenshot(path=OUT+"/final_02_worker_elder_B.png", full_page=True)
    # case detail
    wp.locator('[data-open-case]').first.click(); wp.wait_for_timeout(1400)
    d=wp.locator("#worker-main").inner_text()
    check("케이스 #6" in d and "sudden_drop" in d, "case detail: case 6 loaded")
    check("상담 기록" in d and "준비 중" in d, "case detail: consult placeholder shown")
    check("AI 추천 검토 열기" in d, "case detail: link to same review")
    wp.screenshot(path=OUT+"/final_03_worker_case.png", full_page=True)
    # review
    wp.locator('[data-open-review]').first.click(); wp.wait_for_timeout(1800)
    check(wp.locator(".real-candidate").count()==4, "review: 4 real service candidates")
    check(wp.locator(".place-card").count()>=7, "review: nearby place candidates shown")
    check(wp.locator(".evidence-quote").count()>=6, "review: public evidence quotes visible without expanding")
    check(wp.locator(".ai-reason-box").count()==4 and wp.locator(".public-summary-box").count()==4, "review: AI explanation separated from public data")
    check(wp.locator('[data-action="approve"]').is_disabled(), "review: approve disabled before selection")
    # collect cards and decide dynamically
    cards = wp.locator(".real-candidate")
    n = cards.count()
    plan=[]
    approved_name=None; held_name=None
    for i in range(n):
        card=cards.nth(i)
        item_id=card.get_attribute("data-item-id")
        name=card.locator("h4").inner_text()
        can=card.locator('[data-decision="approved"]').is_enabled()
        if can and approved_name is None:
            decision="approved"; approved_name=name
        elif can and held_name is None:
            decision="held"; held_name=name
        else:
            decision="rejected"
        plan.append((item_id,name,decision))
    print("plan:", plan)
    for item_id,name,decision in plan:
        wp.locator(f'.real-candidate[data-item-id="{item_id}"] [data-decision="{decision}"]').click(); wp.wait_for_timeout(250)
        card=wp.locator(f'.real-candidate[data-item-id="{item_id}"]')
        if decision=="approved":
            card.locator("[data-reason-code]").select_option("suitable"); wp.wait_for_timeout(250)
            card=wp.locator(f'.real-candidate[data-item-id="{item_id}"]')
            card.locator("[data-guardian-message]").fill("담당 복지사가 확인한 결과, 활동량 감소에 맞춰 신청을 도와드릴게요. 이용 조건을 함께 확인해 주세요.")
        elif decision=="held":
            card.locator("[data-reason-code]").select_option("no_need"); wp.wait_for_timeout(250)
        else:
            card.locator("[data-reason-code]").select_option("inappropriate"); wp.wait_for_timeout(250)
    btn=wp.locator('[data-action="approve"]')
    check("선택한 서비스 1개 승인·전달" in btn.inner_text(), "review: approve button shows count 1")
    check(btn.is_enabled(), "review: approve button enabled")
    wp.screenshot(path=OUT+"/final_04_worker_review_ready.png", full_page=True)
    btn.click(); wp.wait_for_selector(".modal-card")
    mt=wp.locator(".modal-card").inner_text()
    check("어르신 B" in mt and approved_name in mt and "담당 복지사가 확인한 결과" in mt, "review: confirm modal shows elder/approved service/message")
    wp.screenshot(path=OUT+"/final_05_worker_confirm_modal.png")
    wp.locator("[data-modal-ok]").click(); wp.wait_for_timeout(1800)
    d=wp.locator("#worker-main").inner_text()
    check("승인·전달과 검토 결과를 저장했어요" in d, "review: save success notice")
    check(wp.locator(".real-candidate", has_text="승인 완료").count()==1, "review: exactly one approved card")
    wp.screenshot(path=OUT+"/final_06_worker_review_after.png", full_page=True)
    # server state on verification copy
    wtok=token("worker1")
    recs=api("/cases/6/recommendations", wtok)["items"]
    services=[i for i in recs if i["kind"]=="service"]
    approved=[i for i in services if i["review_status"]=="approved"]
    check(len(approved)==1 and approved[0]["name"]==approved_name, "verify server: exactly one approved service")
    check(sum(1 for i in services if i["review_status"]=="held")==1, "verify server: one held service")
    check(sum(1 for i in services if i["review_status"]=="rejected")==2, "verify server: two rejected services")
    g1tok=token("guardian1")
    g1recs=api("/me/recommendations", g1tok)["items"]
    check(len(g1recs)==1 and g1recs[0]["name"]==approved_name, "verify server: guardian1 sees only approved service")
    # ---------- Guardian1 separate context (different device/browser)
    gctx, gp = mk({"width":430,"height":932})
    requested_urls=[]
    def route_handler(route):
        url=route.request.url
        if url.startswith("http://127.0.0.1:8110") or url.startswith("http://127.0.0.1:8111"):
            route.continue_()
        else:
            requested_urls.append(url)
            route.abort()
    gctx.route("**/*", route_handler)
    login(gp,"guardian","guardian1",".guardian-v3")
    gm=gp.locator("#guardian-main").inner_text()
    check("신청할 수 있는 추천 서비스가 도착했어요" in gm and "읽지 않음" in gm, "guardian: approval notification unread")
    check(gp.locator(".service-card").count()==1, "guardian: exactly one approved service card")
    check(approved_name in gp.locator(".service-card").first.inner_text(), "guardian: card is the approved service")
    for nm in [p[1] for p in plan if p[2]!="approved"]:
        check(nm not in gm, f"guardian: non-approved service hidden ({nm})")
    check("AI 작성 설명" not in gm and "추천 부적절" not in gm and "지원 필요 없음" not in gm, "guardian: internal reasons not exposed")
    gp.screenshot(path=OUT+"/final_07_guardian_before_read.png", full_page=True)
    gp.locator(".notif-item").first.click(); gp.wait_for_timeout(1000)
    gd=gp.locator("#guardian-main").inner_text()
    check("이용 조건 확인 필요" in gd and "담당 복지사가 추천 전달을 승인한 것이며" in gd, "guardian detail: eligibility notice + approval/eligibility distinction")
    check("담당 복지사가 확인한 결과" in gd, "guardian detail: guardian message shown")
    check("공공데이터 원문" in gd and "원문 인용" in gd, "guardian detail: public data quotes shown")
    check("서비스 신청하기" in gd and "신청 도움 요청" in gd, "guardian detail: official link + help request buttons")
    gp.screenshot(path=OUT+"/final_08_guardian_detail_before_request.png", full_page=True)
    # official link popup (external requests aborted)
    with gp.expect_popup() as pop_info:
        gp.locator("[data-open-official]").click()
    pop=pop_info.value; gp.wait_for_timeout(700)
    check(any("bokjiro.go.kr" in u for u in requested_urls) or "bokjiro.go.kr" in pop.url, f"guardian: official application page opened ({requested_urls[:1]})")
    pop.close()
    gd=gp.locator("#guardian-main").inner_text()
    check("신청 페이지를 열었어요" in gd, "guardian: opened message shown, not completed")
    gp.locator("[data-request-help]").click(); gp.wait_for_timeout(1200)
    gd=gp.locator("#guardian-main").inner_text()
    check("담당자에게 신청 도움을 요청했어요" in gd and "요청 시각" in gd, "guardian: help request success + time")
    check(gp.locator("[data-request-help]").is_disabled(), "guardian: help request button disabled after success")
    gp.screenshot(path=OUT+"/final_09_guardian_requested.png", full_page=True)
    gp.reload(wait_until="networkidle"); gp.wait_for_selector(".guardian-v3"); gp.wait_for_timeout(1000)
    check("담당자에게 신청 도움을 요청했어요" in gp.locator("#guardian-main").inner_text(), "guardian: help request persists after reload")
    # server request
    g1recs=api("/me/recommendations", g1tok)["items"]
    check(len(g1recs)==1 and g1recs[0]["request"] and g1recs[0]["request"]["status"]=="help_requested", "verify server: guardian1 request help_requested")
    # ---------- Worker sees request and advances
    wp.locator('[data-nav="requests"]').click(); wp.wait_for_timeout(1500)
    rt=wp.locator("#worker-main").inner_text()
    check("어르신 B" in rt and approved_name in rt and "총 1건" in rt, "worker requests: 1 request for approved service")
    check("보호자 신청 도움 요청" in rt or "도움 요청 접수" in rt, "worker requests: request status visible")
    wp.screenshot(path=OUT+"/final_10_worker_requests.png", full_page=True)
    wp.locator("[data-request-note]").first.fill("신청서 작성 안내 예정")
    wp.locator("[data-advance-request]").first.click(); wp.wait_for_timeout(1400)
    rt=wp.locator("#worker-main").inner_text()
    check("신청 진행 중" in rt, "worker requests: advanced to application_in_progress")
    # guardian sees update via polling/reload
    gp.reload(wait_until="networkidle"); gp.wait_for_selector(".guardian-v3"); gp.wait_for_timeout(1000)
    gd=gp.locator("#guardian-main").inner_text()
    check("신청 진행 중" in gd and "신청 진행 시작" in gd, "guardian detail: sees application_in_progress")
    gp.screenshot(path=OUT+"/final_11_guardian_in_progress.png", full_page=True)
    # advance to institution_confirmed
    wp.locator("[data-advance-request]").first.click(); wp.wait_for_timeout(1400)
    gp.reload(wait_until="networkidle"); gp.wait_for_selector(".guardian-v3"); gp.wait_for_timeout(1000)
    gd=gp.locator("#guardian-main").inner_text()
    check("기관 접수 확인" in gd and "기관 접수 확인 " in gd, "guardian detail: sees institution_confirmed")
    # ---------- Other guardian cannot see
    octx, op = mk({"width":430,"height":932})
    login(op,"guardian","guardian2",".guardian-v3")
    check(op.locator(".service-card").count()==0, "other guardian: no approved services")
    op.goto(BASE+f"/#/guardian/service/{g1recs[0]['id']}"); op.wait_for_timeout(1000)
    od=op.locator("#guardian-main").inner_text()
    check("승인된 서비스만 확인할 수 있어요" in od and op.locator(".service-detail-head").count()==0, "other guardian: direct access blocked")
    op.screenshot(path=OUT+"/final_12_other_guardian_blocked.png", full_page=True)
    unexpected=[e for e in errs if "403 (Forbidden)" not in e]
    print("ERRORS (excluding expected 403 from other-guardian direct access):", json.dumps(unexpected, ensure_ascii=False, indent=1))
    check(len(unexpected)==0, "no unexpected console/page errors")
    b.close()

/* 효자신 v3 연동 웹 — 시연 관리자 화면 (담당 복지사와 구분되는 역할)
 * - 실서버: /elders, /elders/{id}, /elders/{id}/location (동의·수신 메타데이터만, 좌표 미노출)
 * - /map/risk는 담당 복지사 전용(시연 관리자 403)이라 호출하지 않는다.
 * - 기기 관리·시연 초기화 API는 아직 없어 "준비 중"으로 표시하고, 예시 모드 저장소 초기화만 제공한다.
 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;
  const icon = HY.icon;

  function collectionPill(status) {
    const meta = HY.COLLECTION_LABELS[status] || { label: status || "상태 미확인", tone: "muted" };
    return HY.pill(meta.label, meta.tone);
  }
  function trendPill(trend) {
    const meta = HY.TREND_LABELS[trend] || { label: trend || "기준선 형성 중", tone: "info" };
    return HY.pill(meta.label, meta.tone);
  }

  HY.views.admin = {
    async mount(root, route) {
      const account = HY.state.account || {};
      let currentRoute = route || { params: { page: "today" } };
      let elders = null;
      let eldersError = "";
      let loading = false;
      let detailCache = {};
      let destroyed = false;
      let toolsStatus = null;

      root.innerHTML = `
        <div class="worker-shell admin-v3">
          <aside class="sidebar">
            <div class="sidebar-brand">
              <span class="logo-mark sm">${icon("logo", 22)}</span>
              <div class="sidebar-brand-text"><strong>효자신</strong><span>시연 관리자</span></div>
            </div>
            <nav class="side-nav" aria-label="시연 관리자 메뉴">
              <p class="side-label">시연 관리</p>
              <button type="button" class="side-link" data-admin-nav="today">${icon("users", 19)}<span>대상자 조회</span></button>
              <button type="button" class="side-link" data-admin-nav="tools">${icon("sliders", 19)}<span>시연 초기화·기기</span></button>
            </nav>
            <div class="sidebar-foot">
              <div class="side-account">
                <span class="avatar avatar-social_worker">관</span>
                <div><strong>${esc(account.display_name || "시연 관리자")}</strong><span>${esc(account.username || "")} · 시연 관리자</span></div>
              </div>
              <button type="button" class="icon-btn ghost" data-action="logout" aria-label="로그아웃">${icon("logout", 18)}</button>
            </div>
          </aside>
          <div class="worker-body">
            <header class="worker-topbar">
              <div class="topbar-title"><h1 id="admin-title">시연 관리자</h1><p id="admin-sub">대상자 조회 · 시연 초기화·기기 관리</p></div>
              <div class="topbar-right"><span class="badge badge-demo">시연 관리자 · 담당 복지사와 구분</span></div>
            </header>
            <main id="admin-main" class="worker-main"></main>
          </div>
        </div>`;

      const main = root.querySelector("#admin-main");
      const titleEl = root.querySelector("#admin-title");
      const subEl = root.querySelector("#admin-sub");
      root.querySelector('[data-action="logout"]').addEventListener("click", () => HY.logout());
      HY.qsa("[data-admin-nav]", root).forEach((btn) => {
        btn.addEventListener("click", () => {
          if (btn.dataset.adminNav === "tools") HY.go("#/admin/tools");
          else HY.go("#/admin");
        });
      });

      function pageOf() {
        return (currentRoute.params && currentRoute.params.page) || "today";
      }
      async function loadToolsStatus() {
        try {
          const [casesRes, liveRes] = await Promise.all([HY.api("/cases"), HY.api("/elders/9/live")]);
          toolsStatus = { cases: (casesRes && casesRes.items) || [], live9: liveRes };
        } catch (err) {
          toolsStatus = { error: HY.errorText(err) };
        }
        if (!destroyed) render();
      }

      async function loadElders() {
        if (loading) return;
        loading = true;
        eldersError = "";
        try {
          const res = await HY.api("/elders?sort=care_score", { skipAuthRedirect: true });
          elders = (res && res.items) || [];
        } catch (err) {
          eldersError = HY.errorText(err);
        }
        loading = false;
        if (!destroyed) render();
      }

      async function loadDetail(id) {
        if (detailCache[id] && (detailCache[id].loading || detailCache[id].data || detailCache[id].error)) return;
        detailCache[id] = { loading: true };
        const [dRes, lRes, liveRes] = await Promise.allSettled([
          HY.api(`/elders/${encodeURIComponent(id)}`, { skipAuthRedirect: true }),
          HY.api(`/elders/${encodeURIComponent(id)}/location`, { skipAuthRedirect: true }),
          HY.api(`/elders/${encodeURIComponent(id)}/live`, { skipAuthRedirect: true }),
        ]);
        const entry = { loading: false, data: null, error: "", location: null, locationError: "", live: null, liveError: "" };
        if (dRes.status === "fulfilled") entry.data = dRes.value;
        else entry.error = HY.errorText(dRes.reason);
        if (lRes.status === "fulfilled") entry.location = lRes.value;
        else entry.locationError = HY.errorText(lRes.reason);
        if (liveRes.status === "fulfilled") entry.live = liveRes.value;
        else entry.liveError = HY.errorText(liveRes.reason);
        detailCache[id] = entry;
        if (!destroyed) render();
      }

      function renderToday() {
        if (!elders && !eldersError && !loading) loadElders();
        if (!elders && !eldersError) {
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>대상자 목록을 불러오는 중…</div>`;
          return;
        }
        main.innerHTML = `
          <div class="today-page">
            <div class="callout callout-soft">${icon("info", 16)}<div><strong>시연 관리자 화면</strong><p>대상자 조회는 실서버 <code>GET /elders</code> 데이터예요. 지역 위험도(<code>/map/risk</code>)는 담당 복지사 전용이라 이 화면에서는 조회하지 않아요. 추천 검토·승인은 담당 복지사 화면에서만 할 수 있어요.</p></div></div>
            <section class="panel">
              <div class="panel-head"><div><h3>대상자 목록</h3><p>실서버 GET /elders · 총 ${elders ? elders.length : 0}명</p></div></div>
              ${eldersError ? `<div class="blocked-card"><strong>${icon("alert", 18)}대상자 목록을 불러오지 못했어요</strong><p>${esc(eldersError)}</p><button type="button" class="btn btn-ghost" data-retry-elders>${icon("refresh", 16)}다시 불러오기</button></div>` : `<div class="elder-list-v3">${(elders || []).map((e) => `
                <button type="button" class="elder-row-v3" data-admin-elder="${e.id}">
                  <span class="avatar avatar-elder">${esc((e.alias || "?").replace(/^어르신\s*/, "").slice(0, 1) || "?")}</span>
                  <span class="elder-row-main"><strong>${esc(e.alias)}</strong><span>${esc(HY.fmtAge(e.age))} · ${esc(e.dong || "동 정보 없음")}</span></span>
                  <span class="elder-row-cell"><em>수신</em>${collectionPill(e.collection && e.collection.status)}</span>
                  <span class="elder-row-cell"><em>추이</em>${trendPill(e.trend)}</span>
                  <span class="elder-row-cell"><em>돌봄점수</em>${e.care_score !== null && e.care_score !== undefined ? `<strong>${HY.fmtNum(e.care_score, 1)}</strong>` : `<span class="unmeasured">산출 전</span>`}</span>
                  ${icon("chevronRight", 18)}
                </button>`).join("")}</div>`}
            </section>
          </div>`;
        HY.qsa("[data-admin-elder]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/admin/elder/${btn.dataset.adminElder}`)));
        const retry = main.querySelector("[data-retry-elders]");
        if (retry) retry.addEventListener("click", () => { elders = null; render(); });
      }

      function renderDetail(id) {
        const entry = detailCache[id];
        const back = `<button type="button" class="back-link" data-admin-back>${icon("arrowLeft", 16)}대상자 목록으로</button>`;
        if (!entry) {
          loadDetail(id);
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>대상자 상세를 불러오는 중…</div>`;
          return;
        }
        if (entry.loading) {
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>대상자 상세를 불러오는 중…</div>`;
          return;
        }
        if (entry.error) {
          main.innerHTML = `${back}<div class="blocked-card"><strong>${icon("alert", 20)}대상자 상세를 불러오지 못했어요</strong><p>${esc(entry.error)}</p><button type="button" class="btn btn-ghost" data-admin-retry="${id}">${icon("refresh", 16)}다시 불러오기</button></div>`;
          bindDetailEvents(id);
          return;
        }
        const e = entry.data || {};
        const loc = entry.location;
        const live = entry.live;
        const liveL = !!(live && live.L && Array.isArray(live.L.heel) && live.L.heel.length);
        const liveR = !!(live && live.R && Array.isArray(live.R.heel) && live.R.heel.length);
        main.innerHTML = `
          <div class="elder-detail-v3">
            ${back}
            <section class="panel">
              <div class="detail-title-row">
                <span class="avatar avatar-elder lg">${esc((e.alias || "?").replace(/^어르신\s*/, "").slice(0, 1) || "?")}</span>
                <div><h2>${esc(e.alias)}</h2><p class="muted-text">${esc(HY.fmtAge(e.age))} · ${esc(e.dong || "동 정보 없음")} · 실서버 /elders/${esc(e.id)}</p></div>
                <div class="detail-title-pills">${collectionPill(e.collection && e.collection.status)}${trendPill(e.trend)}</div>
              </div>
              <div class="summary-grid v3-summary-grid">
                <div class="summary-card"><span>돌봄 점수</span><strong>${e.care_score !== null && e.care_score !== undefined ? HY.fmtNum(e.care_score, 1) : "산출 전"}</strong><em>care_score</em></div>
                <div class="summary-card"><span>진행 중 케이스</span><strong>${e.open_case_id !== null && e.open_case_id !== undefined ? `#${esc(e.open_case_id)}` : "없음"}</strong><em>open_case_id</em></div>
                <div class="summary-card"><span>걷기 데이터 동의</span><strong>${e.consent ? (e.consent.gait ? "동의함" : "동의 안 함") : "—"}</strong><em>consent.gait</em></div>
                <div class="summary-card"><span>보호자 알림 동의</span><strong>${e.consent ? (e.consent.guardian_alert ? "동의함" : "동의 안 함") : "—"}</strong><em>consent.guardian_alert</em></div>
              </div>
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>실시간 센서 수신 상태 (실서버)</h3><p>실서버 GET /elders/${esc(e.id)}/live · 수신 여부는 received_at 기준이에요.</p></div>${entry.liveError ? HY.pill("조회 실패", "bad") : live ? (live.received_at ? HY.pill("수신 중", "ok") : HY.pill("미수신", "muted")) : HY.pill("확인 중", "muted")}</div>
              ${entry.liveError ? `<div class="blocked-card"><strong>${icon("alert", 18)}실시간 센서 상태를 불러오지 못했어요</strong><p>${esc(entry.liveError)}</p></div>` : live ? `
                <div class="detail-facts">
                  <div><span>수신 시각</span><strong>${esc(live.received_at ? HY.fmtDateTime(live.received_at) : "없음(미수신)")}</strong></div>
                  <div><span>출처</span><strong>${esc(live.source || "없음")}</strong></div>
                  <div><span>표시 주기·구간</span><strong>${esc(live.hz)}Hz · 최근 ${esc(live.window_s)}초</strong></div>
                  <div><span>왼발 수신</span><strong>${liveL ? `${live.L.heel.length}점` : "미측정(null)"}</strong></div>
                  <div><span>오른발 수신</span><strong>${liveR ? `${live.R.heel.length}점` : "미측정(null)"}</strong></div>
                  <div><span>편차 판정</span><strong>${live.deviation === null || live.deviation === undefined ? "평소 걸음을 아직 학습하지 않았습니다 (판정 보류)" : "제공됨"}</strong></div>
                </div>
                <p class="fine-print">${icon("info", 13)}25Hz·최근 10초(최대 250점)는 조회용 표시이며 수신 누락이 아니에요. 미수신을 0걸음이나 활동 감소로 해석하지 않아요.</p>` : ""}
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>스마트폰 위치 정보 (실서버)</h3><p>실서버 GET /elders/${esc(e.id)}/location · 좌표는 응답·화면에 표시되지 않아요.</p></div></div>
              ${entry.locationError ? `<div class="blocked-card"><strong>${icon("alert", 18)}위치 정보 메타데이터를 불러오지 못했어요</strong><p>${esc(entry.locationError)}</p></div>` : loc ? `
                <div class="detail-facts">
                  <div><span>위치 수집 동의</span><strong>${loc.consent ? "동의함" : "동의 안 함"}</strong></div>
                  <div><span>유효한 위치</span><strong>${loc.has_location ? "있음" : "없음"}</strong></div>
                  <div><span>수집 출처</span><strong>${esc(loc.source || "—")}</strong></div>
                  <div><span>정확도</span><strong>${loc.accuracy_m !== null && loc.accuracy_m !== undefined ? `${HY.fmtInt(loc.accuracy_m)}m` : "—"}</strong></div>
                  <div><span>수집 시각</span><strong>${esc(loc.captured_at ? HY.fmtDateTime(loc.captured_at) : "—")}</strong></div>
                  <div><span>만료 시각</span><strong>${esc(loc.expires_at ? HY.fmtDateTime(loc.expires_at) : "—")}</strong></div>
                </div>
                <p class="fine-print">${icon("info", 13)}위치 동의·전송은 어르신 화면 또는 관리자 API에서만 관리할 수 있고, 복지사·보호자 화면에는 정확한 좌표가 노출되지 않아요.</p>` : ""}
            </section>
          </div>`;
        bindDetailEvents(id);
      }

      function bindDetailEvents(id) {
        const back = main.querySelector("[data-admin-back]");
        if (back) back.addEventListener("click", () => HY.go("#/admin"));
        const retry = main.querySelector(`[data-admin-retry="${id}"]`);
        if (retry) retry.addEventListener("click", () => { delete detailCache[id]; render(); });
      }

      function renderTools() {
        if (!toolsStatus) {
          loadToolsStatus();
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>실서버 상태를 확인하는 중…</div>`;
          return;
        }
        const cases = toolsStatus.cases || [];
        const live9 = toolsStatus.live9;
        main.innerHTML = `
          <div class="tools-grid">
            <section class="panel">
              <div class="panel-head"><div><h3>시연 초기화 · 기기 관리</h3><p>실서버 기기 관리·시연 초기화 API는 아직 준비 중이에요.</p></div><span class="pill pill-muted">${icon("clock", 13)}백엔드 연동 준비 중</span></div>
              <div class="callout callout-soft">${icon("info", 16)}<div><strong>기기 관리·시연 초기화</strong><p>기기 등록·초기화와 시연 데이터 초기화 API는 신규 백엔드에서 준비 중이에요. 발표 전 시연 상태 초기화는 터미널에서 <code>./v3_runtime/reset_demo_state.sh</code>로 실행할 수 있어요.</p></div></div>
              <ul class="bullet-list tool-notes">
                <li><code>reset_demo_state.sh</code>는 케이스 6의 추천 검토·신청 도움 요청만 초기 상태로 되돌리고, 대상자·동의·위치·공공데이터는 유지해요.</li>
                <li>실서버 데이터 초기화·기기 관리는 백엔드 API가 준비되면 이 화면에 연결할 수 있어요.</li>
              </ul>
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>현재 실서버 상태</h3><p>실서버 GET /cases · /elders/9/live</p></div></div>
              ${toolsStatus.error ? `<div class="blocked-card"><strong>${icon("alert", 18)}상태를 불러오지 못했어요</strong><p>${esc(toolsStatus.error)}</p></div>` : cases.length ? `<div class="tool-rows">${cases.map((c) => `<div class="tool-row"><div><strong>${esc(c.alias)} · 케이스 #${esc(c.id)}</strong><span class="muted-text">${esc(c.trigger || "확인 필요")} · ${esc(HY.fmtDateTime(c.opened_at))}</span></div>${(HY.CASE_STATUS_LABELS[c.status] ? HY.pill(HY.CASE_STATUS_LABELS[c.status].label, HY.CASE_STATUS_LABELS[c.status].tone) : HY.pill(c.status || "—", "muted"))}${c.score !== null && c.score !== undefined ? HY.pill(`${c.score}점`, "warn") : HY.pill("점수 산정 전", "muted")}</div>`).join("")}</div>` : `<p class="muted-text">케이스가 없어요.</p>`}
              <p class="fine-print">${icon("info", 13)}추천 검토·승인·보호자 신청 상세는 담당 복지사 화면에서만 조회·처리할 수 있어요.</p>
              <div class="detail-subsection"><h4>시연자 9번 실시간 수신</h4>${live9 ? `<p class="v3-body-text">${live9.received_at ? `수신 시각 ${esc(HY.fmtDateTime(live9.received_at))} · 출처 ${esc(live9.source)}` : "수신 시각 없음(미수신) · received_at:null — 0걸음·활동 감소로 해석하지 않아요."}</p>` : `<p class="muted-text">확인 중…</p>`}</div>
            </section>
          </div>`;
      }

      function render() {
        if (destroyed) return;
        const page = pageOf();
        HY.qsa("[data-admin-nav]", root).forEach((btn) => {
          const nav = btn.dataset.adminNav;
          btn.classList.toggle("active", (page === "today" && nav === "today") || (page === "tools" && nav === "tools"));
        });
        if (page === "tools") {
          titleEl.textContent = "시연 초기화·기기 관리";
          subEl.textContent = "시연 관리자 · 실서버 상태·초기화 안내";
          renderTools();
        } else if (page === "elder") {
          titleEl.textContent = "대상자 상세 (시연 관리자)";
          subEl.textContent = "실서버 /elders/{id} · 위치 메타데이터";
          renderDetail(currentRoute.params.elderId);
        } else {
          titleEl.textContent = "시연 관리자";
          subEl.textContent = "대상자 조회 · 시연 초기화·기기 관리";
          renderToday();
        }
      }

      render();

      return {
        update(nextRoute) {
          currentRoute = nextRoute || { params: { page: "today" } };
          render();
          window.scrollTo({ top: 0, behavior: "auto" });
        },
        destroy() {
          destroyed = true;
        },
      };
    },
  };
})();

/* 효자신 v3 연동 웹 — 보호자 화면 (실서버 연동)
 * - /me/elders, /me/recommendations, /me/recommendations/{id}, /me/recommendations/{id}/request
 * - 승인된 서비스만 표시하며, 승인·신청 도움 요청 결과는 서버에 저장되어 다른 기기·브라우저에서도 동일하게 보인다.
 * - 안부 확인·긴급 안내·알림 푸시 API는 아직 없어 "준비 중"으로 표시하고, 앱 안 알림은 서버 승인 결과를 기준으로 보여준다.
 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;
  const icon = HY.icon;
  const READ_KEY = "hyojasin_v3_read_recs_v1";
  const SECTION_LABELS = { target: "지원 대상", benefit: "지원 내용", apply: "신청 방법", criteria: "선정 기준", contact: "문의처", summary: "서비스 개요" };

  function loadReadSet() {
    try {
      const raw = localStorage.getItem(READ_KEY);
      const arr = raw ? JSON.parse(raw) : [];
      return new Set(Array.isArray(arr) ? arr.map(String) : []);
    } catch (e) {
      return new Set();
    }
  }
  function saveReadSet(set) {
    try {
      localStorage.setItem(READ_KEY, JSON.stringify(Array.from(set)));
    } catch (e) {
      /* ignore */
    }
  }
  function activityMeta(activity) {
    if (activity === "less") return { label: "평소보다 활동이 줄었어요", tone: "warn" };
    if (activity === "usual") return { label: "평소와 비슷해요", tone: "ok" };
    if (activity === "forming") return { label: "평소 활동을 파악하는 중", tone: "info" };
    return { label: "최근 기록 없음", tone: "muted" };
  }
  function requestMeta(request) {
    if (!request) return { label: "신청 전", tone: "muted" };
    const meta = HY.REQUEST_STATUS_LABELS[request.status] || { label: request.status || "요청", tone: "info" };
    return meta;
  }
  function publicSourceLabel(source) {
    return HY.PUBLIC_SOURCE_LABELS[source] || source || "출처 미상";
  }
  function elderLabel(item, elders) {
    if (item && (item.elder_alias || item.alias || item.elder_name)) return item.elder_alias || item.alias || item.elder_name;
    if (item && item.elder_id !== undefined && item.elder_id !== null && elders) {
      const e = elders.find((x) => x.id === item.elder_id);
      if (e) return e.alias;
    }
    return "연결된 어르신";
  }
  function quoteList(item) {
    const quotes = Array.isArray(item.quotes) ? item.quotes : [];
    return quotes
      .filter((q) => q && typeof q.quote === "string" && q.quote.trim())
      .map((q) => ({
        text: HY.decodeEntities(q.quote),
        section: q.section || "",
        source: q.source || item.source,
        fetched_at: q.fetched_at || (item.cited_from && item.cited_from.fetched_at),
      }));
  }
  function blockedMessage(reason) {
    if (reason === "sharing_off") return { title: "공유가 중단되어 이 서비스를 볼 수 없어요", body: "공유가 다시 시작되면 승인된 서비스 목록에 나타나요." };
    if (reason === "forbidden") return { title: "승인된 서비스만 확인할 수 있어요", body: "담당 복지사가 승인해 전달한 서비스만 확인할 수 있어요." };
    if (reason === "stale") return { title: "승인 상태가 변경되어 이 서비스를 더 이상 볼 수 없어요", body: "최신 승인된 서비스 목록을 다시 확인해 주세요." };
    return { title: "서비스를 찾을 수 없어요", body: "목록으로 돌아가 다시 확인해 주세요." };
  }

  HY.views.guardian = {
    async mount(root, route) {
      const account = HY.state.account || {};
      let currentRoute = route || { params: { view: "list" } };
      let elders = null;
      let eldersError = "";
      let recs = null;
      let recsError = "";
      let loading = true;
      let detail = null;
      let detailError = "";
      let detailBlocked = "";
      let detailLoading = false;
      let readSet = loadReadSet();
      let actionErrors = {};
      let actionMessages = {};
      let busy = false;
      let destroyed = false;
      let refreshTimer = null;
      let lastHash = {};
      let fallState = { items: [], error: "", unavailable: false, loading: false, initialized: false, lastHash: "", busy: {}, errors: {} };
      let notifState = { items: [], unread: 0, error: "", loading: false, initialized: false, lastHash: "" };
      let fallPoll = null;

      root.innerHTML = `
        <div class="app-shell guardian-app guardian-v3">
          <header class="app-top">
            <div class="app-brand"><span class="logo-mark xs">${icon("logo", 20)}</span><span class="app-brand-name">효자신</span></div>
            <div class="app-top-right">
              <span class="badge badge-soft">실서버 연동</span>
              <button type="button" class="btn btn-danger btn-sm" id="guardian-fall-jump" hidden>${icon("siren", 14)}낙상 의심 <span id="guardian-fall-count">0</span></button>
              ${HY.fall.soundToggleHTML()}
              <button type="button" class="icon-btn" id="guardian-bell" aria-label="알림 보기" style="position:relative">${icon("bell", 19)}<span class="notif-count" id="guardian-bell-count" hidden></span></button>
              <button type="button" class="icon-btn ghost" data-action="logout" aria-label="로그아웃">${icon("logout", 19)}</button>
            </div>
          </header>
          <main class="guardian-main" id="guardian-main"></main>
          <footer class="app-foot">실서버 연동 화면 · 활동 데이터가 가상 일별 기록인 경우 출처를 표시해요</footer>
        </div>`;

      const main = root.querySelector("#guardian-main");
      const bellBtn = root.querySelector("#guardian-bell");
      const bellCount = root.querySelector("#guardian-bell-count");
      const fallJumpBtn = root.querySelector("#guardian-fall-jump");
      const fallCountEl = root.querySelector("#guardian-fall-count");
      HY.fall.bindSoundToggle(root);
      root.querySelector('[data-action="logout"]').addEventListener("click", () => HY.logout());

      function captureFocus() {
        const el = document.activeElement;
        if (!el || !root.contains(el) || !el.dataset || !el.dataset.focusKey) return null;
        const sel = typeof el.selectionStart === "number" ? [el.selectionStart, el.selectionEnd] : null;
        return { key: el.dataset.focusKey, sel };
      }
      function restoreFocus(f) {
        if (!f) return;
        const el = root.querySelector(`[data-focus-key="${f.key}"]`);
        if (!el) return;
        try {
          el.focus({ preventScroll: true });
          if (f.sel && typeof el.setSelectionRange === "function") el.setSelectionRange(f.sel[0], f.sel[1]);
        } catch (e) {
          /* ignore */
        }
      }

      async function loadList(silent) {
        const [eRes, rRes] = await Promise.allSettled([HY.api("/me/elders"), HY.api("/me/recommendations")]);
        if (eRes.status === "fulfilled") {
          elders = (eRes.value && eRes.value.items) || [];
          eldersError = "";
        } else {
          eldersError = HY.errorText(eRes.reason);
        }
        if (rRes.status === "fulfilled") {
          recs = (rRes.value && rRes.value.items) || [];
          recsError = "";
        } else {
          recsError = HY.errorText(rRes.reason);
          recs = null;
        }
        loading = false;
        if (!destroyed) {
          const hash = JSON.stringify({ e: elders, r: recs, ee: eldersError, re: recsError });
          if (!silent || lastHash.list !== hash) {
            lastHash.list = hash;
            render();
          }
        }
      }

      async function loadDetail(itemId, silent) {
        detailLoading = true;
        detailError = "";
        detailBlocked = "";
        try {
          const res = await HY.api(`/me/recommendations/${encodeURIComponent(itemId)}`);
          detail = res;
          if (!silent) render();
          else {
            const hash = JSON.stringify(res);
            if (lastHash.detail !== hash) {
              lastHash.detail = hash;
              render();
            }
          }
        } catch (err) {
          detail = null;
          if (err && (err.status === 403 || err.status === 404)) {
            detailBlocked = err.status === 403 ? "forbidden" : "not_found";
          } else {
            detailError = HY.errorText(err);
          }
          if (!destroyed) render();
        } finally {
          detailLoading = false;
        }
      }

      function unreadItems() {
        if (!recs) return [];
        return recs.filter((r) => !readSet.has(String(r.id)));
      }
      function updateBell() {
        const n = unreadItems().length + (notifState.unread || 0);
        bellCount.hidden = n === 0;
        bellCount.textContent = String(n);
        bellBtn.setAttribute("aria-label", n ? `알림 ${n}개 읽지 않음` : "알림 보기");
        const fallN = (fallState.items || []).length;
        if (fallJumpBtn) fallJumpBtn.hidden = fallN === 0;
        if (fallCountEl) fallCountEl.textContent = String(fallN);
      }

      function fallCardsHTML() {
        if (fallState.error) {
          return `<div class="blocked-card" role="alert"><strong>${icon("alert", 18)}낙상 의심 알림을 불러오지 못했어요</strong><p>${esc(fallState.error)}</p></div>`;
        }
        const items = fallState.items || [];
        if (!items.length) return "";
        return `<div class="fall-section">${items.map((ev) => HY.fall.guardianCardHTML(ev, { busy: !!fallState.busy[ev.id], error: fallState.errors[ev.id] || "" })).join("")}</div>`;
      }

      function serverNotificationsHTML() {
        return `<div class="guardian-server-notif-wrap">
          ${notifState.unread ? `<div style="display:flex;justify-content:flex-end;margin-bottom:6px"><button type="button" class="btn btn-ghost btn-sm" data-fall-notif-read-all>${icon("check", 14)}모두 읽음</button></div>` : ""}
          ${HY.fall.notificationsHTML(notifState.items, notifState.unread, { id: "guardian-server-notifications", error: notifState.error, showCaseButton: false })}
        </div>`;
      }

      function priorityHTML() {
        const fallHTML = fallCardsHTML();
        const list = elders || [];
        const sosElder = list.find((e) => e.sos);
        const reportElder = list.find((e) => e.last_report);
        let existing = "";
        if (sosElder) {
          existing = `<section class="urgent-card guardian-priority" aria-label="긴급 안내"><div class="urgent-head"><span class="urgent-ico">${icon("siren", 26)}</span><div><h2>긴급 도움 요청이 접수되어 있어요</h2><p>${esc(sosElder.alias)} · ${esc(HY.fmtDateTime(sosElder.sos.created_at || sosElder.sos.at || sosElder.sos))}</p></div></div></section>`;
        } else if (reportElder) {
          const r = reportElder.last_report;
          existing = `<section class="priority-card tone-warn guardian-priority" aria-label="최근 상태 보고"><div class="priority-card-head"><span class="priority-ico">${icon("heart", 22)}</span><div><h2>${esc(reportElder.alias)}의 최근 상태 보고</h2><p>${esc(HY.REPORT_LABELS[r.type] || r.label || "상태 보고")} · ${esc(HY.fmtDateTime(r.created_at || r.at))}</p></div></div></section>`;
        } else if (!fallHTML) {
          existing = `<section class="priority-card tone-info guardian-priority" aria-label="안부 확인 및 긴급 안내"><div class="priority-card-head"><span class="priority-ico">${icon("shield", 22)}</span><div><h2>안부 확인·긴급 안내</h2><p>신규 백엔드에서 안부 확인과 긴급 안내 기능을 준비 중이에요. 준비되면 이곳에 가장 먼저 표시돼요.</p></div></div></section>`;
        }
        return `${fallHTML}${existing}`;
      }

      async function loadFallEvents(silent) {
        if (fallState.loading) return;
        fallState.loading = true;
        const elderList = elders && elders.length ? elders : (account.elders || []);
        const ids = elderList.map((e) => e.id).filter((id) => id !== undefined && id !== null);
        const results = await Promise.allSettled([HY.api("/notifications")].concat(ids.map((id) => HY.api(`/elders/${encodeURIComponent(id)}/fall-events`))));
        fallState.loading = false;
        if (destroyed) return;
        let fallChanged = false;
        let notifChanged = false;
        const nRes = results[0];
        const fResults = results.slice(1);
        const activeItems = [];
        let any404 = false;
        let firstError = "";
        fResults.forEach((res) => {
          if (res.status === "fulfilled") {
            const active = res.value && res.value.active ? res.value.active : null;
            if (active) activeItems.push(active);
          } else {
            const err = res.reason;
            if (err && (err.status === 404 || err.code === "NOT_FOUND")) any404 = true;
            else if (!firstError) firstError = HY.errorText(err);
          }
        });
        activeItems.sort((a, b) => String(b.detected_at || "").localeCompare(String(a.detected_at || "")) || Number(b.id) - Number(a.id));
        const fHash = JSON.stringify(activeItems);
        if (fHash !== fallState.lastHash) {
          fallState.items = activeItems;
          fallState.lastHash = fHash;
          fallState.error = firstError;
          fallState.unavailable = any404 && !activeItems.length;
          fallChanged = true;
        } else if (firstError && fallState.error !== firstError) {
          fallState.error = firstError;
          fallChanged = true;
        }
        const firstFall = !fallState.initialized;
        activeItems.forEach((ev) => {
          const key = HY.fall.seenKey("fall-guardian", ev.id, ev.status);
          if (!HY.fall.hasSeen(key)) {
            HY.fall.markSeen(key);
            if (!firstFall) {
              HY.fall.beep();
              HY.toast(`낙상 의심 · ${ev.alias || "어르신"} 님 확인 필요`, "error");
            }
          }
        });
        fallState.initialized = true;
        if (nRes.status === "fulfilled") {
          const items = (nRes.value && nRes.value.items) || [];
          const unread = Number((nRes.value && nRes.value.unread) || 0);
          const hash = JSON.stringify({ items, unread });
          if (hash !== notifState.lastHash) {
            notifState.items = items;
            notifState.unread = unread;
            notifState.error = "";
            notifState.lastHash = hash;
            notifChanged = true;
          }
          const first = !notifState.initialized;
          items.forEach((item) => {
            const key = HY.fall.seenKey("notif", item.id);
            if (!HY.fall.hasSeen(key)) {
              HY.fall.markSeen(key);
              if (!first && !item.read_at) {
                const isFall = /낙상/.test(item.title || "") || /낙상/.test(item.body || "");
                if (!isFall) {
                  HY.fall.beep();
                  HY.toast(item.title || "새 알림이 도착했어요.", item.kind === "checkin_request" ? "warn" : "info");
                }
              }
            }
          });
          notifState.initialized = true;
        } else {
          const err = HY.errorText(nRes.reason);
          if (notifState.error !== err) {
            notifState.error = err;
            notifChanged = true;
          }
        }
        if (fallChanged || notifChanged) {
          if (!destroyed) render();
        }
        void silent;
      }

      async function respondGuardianFall(eventId, response) {
        if (fallState.busy[eventId]) return;
        fallState.busy[eventId] = true;
        fallState.errors[eventId] = "";
        render();
        try {
          const res = await HY.api(`/fall-events/${encodeURIComponent(eventId)}/guardian-response`, { method: "POST", body: { response } });
          fallState.items = (fallState.items || []).map((ev) => (String(ev.id) === String(eventId) ? res : ev));
          fallState.lastHash = "";
          HY.toast(response === "ok" ? "직접 확인으로 기록했어요. 담당 복지사에게 인계돼요." : response === "help" ? "복지사 도움 요청을 전달했어요." : "연락이 닿지 않음으로 기록했어요. 담당 복지사에게 인계돼요.", response === "help" ? "warn" : "success");
        } catch (err) {
          fallState.errors[eventId] = HY.errorText(err);
          HY.toast(fallState.errors[eventId], "error");
          await loadFallEvents(true);
        } finally {
          fallState.busy[eventId] = false;
          if (!destroyed) render();
        }
      }

      async function markGuardianNotificationsRead(ids) {
        const clean = (ids || []).map(Number).filter((n) => Number.isInteger(n) && n > 0);
        if (!clean.length) return;
        try {
          await HY.api("/notifications/read", { method: "POST", body: { ids: clean } });
          await loadFallEvents(true);
        } catch (err) {
          HY.toast(HY.errorText(err), "error");
        }
      }

      function bindFallEvents() {
        HY.qsa("[data-fall-guardian-response]", main).forEach((btn) => btn.addEventListener("click", () => respondGuardianFall(btn.dataset.fallEventId, btn.dataset.fallGuardianResponse)));
        HY.qsa("[data-fall-map]", main).forEach((btn) => btn.addEventListener("click", () => {
          const ev = (fallState.items || []).find((e) => String(e.id) === String(btn.dataset.fallMap));
          if (ev) HY.fall.openMap(ev.location);
        }));
        HY.qsa("[data-fall-notif-read]", main).forEach((btn) => btn.addEventListener("click", () => markGuardianNotificationsRead([Number(btn.dataset.fallNotifRead)])));
        const allBtn = main.querySelector("[data-fall-notif-read-all]");
        if (allBtn) allBtn.addEventListener("click", () => markGuardianNotificationsRead(notifState.items.filter((i) => !i.read_at).map((i) => i.id)));
      }

      function scrollToFallCard() {
        if (currentRoute.params.view === "detail") {
          HY.go("#/guardian");
          window.setTimeout(() => {
            const el = root.querySelector(".guardian-fall-card");
            if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
          }, 80);
          return;
        }
        const el = root.querySelector(".guardian-fall-card");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }

      function notificationsHTML() {
        if (recsError) {
          return `<section class="g-card" id="guardian-notifications"><div class="g-card-head"><h3>알림</h3></div><div class="blocked-card"><strong>${icon("alert", 18)}알림 정보를 확인할 수 없어요</strong><p>${esc(recsError)}</p><button type="button" class="btn btn-ghost" data-retry-list data-focus-key="retry-list-notif">${icon("refresh", 16)}다시 불러오기</button></div></section>`;
        }
        const items = recs || [];
        return `
          <section class="g-card" id="guardian-notifications" aria-label="알림">
            <div class="g-card-head"><h3>알림</h3><span class="badge badge-soft">${items.length}건</span></div>
            ${items.length
              ? `<div class="notif-list-v3">${items.map((item) => {
                  const unread = !readSet.has(String(item.id));
                  return `<button type="button" class="notif-item ${unread ? "unread" : "read"}" data-open-service="${esc(item.id)}" data-focus-key="notif-${esc(item.id)}">
                    <span class="notif-item-top"><span class="notif-state">${unread ? "● 읽지 않음" : "읽음"}</span><span class="notif-item-time">${esc(HY.relativeTime(item.reviewed_at || item.generated_at))}</span></span>
                    <strong class="notif-item-title">신청할 수 있는 추천 서비스가 도착했어요</strong>
                    <span class="notif-item-body">${esc(elderLabel(item, elders))} · ${esc(item.name)}</span>
                  </button>`;
                }).join("")}</div>`
              : `<p class="muted-text v3-body-text">새 알림이 없어요. 담당 복지사가 추천 서비스를 승인해 전달하면 이곳에 알려드려요.</p>`}
          </section>`;
      }

      function serviceCardHTML(item) {
        const meta = requestMeta(item.request);
        return `<button type="button" class="service-card" data-open-service="${esc(item.id)}" data-focus-key="svc-${esc(item.id)}">
          <span class="service-card-top">
            <span class="pill pill-soft">${icon("user", 13)}${esc(elderLabel(item, elders))}</span>
            <span class="pill pill-ok">${icon("checkCircle", 13)}담당 복지사 승인 완료</span>
            ${HY.pill(meta.label, meta.tone)}
          </span>
          <strong class="service-card-name">${esc(item.name)}</strong>
          <span class="service-card-desc">${esc(item.summary || (item.kind === "place" ? `${item.facility_group || "주변 복지시설"}` : "서비스 소개가 제공되지 않았어요."))}</span>
          <span class="service-card-meta">${icon("clock", 13)}승인 시각 ${esc(item.reviewed_at ? HY.fmtDateTime(item.reviewed_at) : "—")}</span>
          <span class="service-card-more">내용 확인하고 신청하기 ${icon("chevronRight", 16)}</span>
        </button>`;
      }

      function servicesHTML() {
        if (recsError) {
          return `<section class="g-card" id="guardian-services"><div class="g-card-head"><h3>승인된 추천 서비스</h3></div><div class="blocked-card"><strong>${icon("alert", 18)}승인된 서비스를 확인할 수 없어요</strong><p>${esc(recsError)} 이전 화면의 서비스는 표시하지 않아요.</p><button type="button" class="btn btn-ghost" data-retry-list data-focus-key="retry-list-svc">${icon("refresh", 16)}다시 불러오기</button></div></section>`;
        }
        const items = recs || [];
        return `
          <section class="g-card" id="guardian-services" aria-label="승인된 추천 서비스">
            <div class="g-card-head"><h3>승인된 추천 서비스</h3><span class="badge badge-soft">${items.length}개</span></div>
            ${items.length
              ? `<div class="service-list">${items.map(serviceCardHTML).join("")}</div>`
              : `<p class="muted-text v3-body-text">아직 승인된 추천 서비스가 없어요. 담당 복지사가 승인해 전달한 서비스만 이곳에 표시돼요.</p>`}
          </section>`;
      }

      function eldersHTML() {
        if (eldersError) {
          return `<section class="g-card" id="guardian-elders"><div class="g-card-head"><h3>연결된 어르신</h3><span class="badge badge-soft">실서버</span></div><div class="blocked-card"><strong>${icon("alert", 18)}연결된 어르신 정보를 불러오지 못했어요</strong><p>${esc(eldersError)}</p><button type="button" class="btn btn-ghost" data-retry-list data-focus-key="retry-list-elders">${icon("refresh", 16)}다시 불러오기</button></div></section>`;
        }
        if (!elders) {
          return `<section class="g-card" id="guardian-elders"><div class="g-card-head"><h3>연결된 어르신</h3><span class="badge badge-soft">실서버</span></div><div class="loading-block"><span class="spinner"></span>불러오는 중…</div></section>`;
        }
        return `
          <section class="g-card" id="guardian-elders" aria-label="연결된 어르신">
            <div class="g-card-head"><h3>연결된 어르신</h3><span class="badge badge-soft">실서버 /me/elders</span></div>
            ${elders.length
              ? `<div class="elder-mini-list">${elders.map((e) => {
                  const act = activityMeta(e.activity);
                  return `<div class="elder-mini">
                    <div class="elder-mini-head"><strong>${esc(e.alias)}</strong>${HY.pill(act.label, act.tone)}</div>
                    <div class="elder-mini-meta">${e.source ? HY.sourceBadge(e.source) : `<span class="badge badge-soft">출처 없음</span>`}<span>최근 기록 ${esc(e.last_recorded_at ? HY.fmtDateTime(e.last_recorded_at) : "없음")}</span></div>
                    ${e.sos ? `<p class="elder-mini-alert">${icon("siren", 14)}긴급 도움 요청이 접수되어 있어요.</p>` : ""}
                    ${e.last_report ? `<p class="elder-mini-note">최근 상태 보고 · ${esc(HY.REPORT_LABELS[e.last_report.type] || e.last_report.label || "상태 보고")}</p>` : ""}
                  </div>`;
                }).join("")}</div>`
              : `<p class="muted-text v3-body-text">연결된 어르신이 없어요.</p>`}
            <p class="fine-print">${icon("info", 13)}안부 확인 요청과 담당 복지사 전달 상태는 신규 백엔드에서 준비 중이에요. 승인된 서비스와 신청 진행 상태는 위 영역에서 확인할 수 있어요.</p>
          </section>`;
      }

      function renderList() {
        main.innerHTML = `${priorityHTML()}${serverNotificationsHTML()}${notificationsHTML()}${servicesHTML()}${eldersHTML()}`;
        bindListEvents();
      }

      function bindListEvents() {
        HY.qsa("[data-open-service]", main).forEach((btn) => btn.addEventListener("click", () => openService(btn.dataset.openService)));
        HY.qsa("[data-retry-list]", main).forEach((btn) => btn.addEventListener("click", async () => {
          await HY.withBusy(btn, async () => {
            await loadList(false);
          });
        }));
        bindFallEvents();
      }

      async function openService(itemId) {
        if (busy) return;
        busy = true;
        try {
          if (!readSet.has(String(itemId))) {
            readSet.add(String(itemId));
            saveReadSet(readSet);
          }
          HY.go(`#/guardian/service/${encodeURIComponent(itemId)}`);
        } finally {
          busy = false;
        }
      }

      function detailSection(title, bodyHTML) {
        return `<section class="detail-section"><h3>${esc(title)}</h3>${bodyHTML}</section>`;
      }

      function renderDetail() {
        const itemId = currentRoute.params.itemId;
        const back = `<button type="button" class="back-link" data-back-list data-focus-key="back-list">${icon("arrowLeft", 16)}승인된 서비스 목록으로</button>`;
        if (detailBlocked) {
          const msg = blockedMessage(detailBlocked);
          main.innerHTML = `${priorityHTML()}<div class="guardian-detail">${back}<div class="blocked-card" role="alert"><strong>${icon("lock", 20)}${esc(msg.title)}</strong><p>${esc(msg.body)}</p><button type="button" class="btn btn-primary v3-primary-action" data-back-list data-focus-key="back-list-blocked">${icon("list", 18)}목록으로 돌아가기</button></div></div>`;
          bindDetailEvents();
          return;
        }
        if (detailError) {
          main.innerHTML = `${priorityHTML()}<div class="guardian-detail">${back}<div class="blocked-card" role="alert"><strong>${icon("alert", 20)}서비스 정보를 불러오지 못했어요</strong><p>${esc(detailError)}</p><button type="button" class="btn btn-ghost" data-retry-detail data-focus-key="retry-detail">${icon("refresh", 16)}다시 불러오기</button></div></div>`;
          bindDetailEvents();
          return;
        }
        if (!detail) {
          main.innerHTML = `${priorityHTML()}<div class="guardian-detail">${back}<div class="loading-block"><span class="spinner"></span>승인된 서비스 정보를 확인하는 중…</div></div>`;
          bindDetailEvents();
          return;
        }
        const item = detail;
        const meta = requestMeta(item.request);
        const quotes = quoteList(item);
        const eligibility = item.eligibility || null;
        const eligibilityText = eligibility && eligibility.text ? HY.decodeEntities(eligibility.text) : "";
        const extra = item.extra || {};
        const errMsg = actionErrors[itemId] || "";
        const msg = actionMessages[itemId] || "";
        const hasLink = !!(item.link && /^https?:\/\//i.test(item.link));
        const request = item.request || null;
        const requestHTML = request
          ? `<div class="inline-success" role="status">${icon("checkCircle", 18)}<div><strong>담당자에게 신청 도움을 요청했어요</strong><span>요청 시각 ${esc(HY.fmtDateTime(request.help_requested_at || request.created_at))} · 현재 상태: ${esc(meta.label)}</span>${request.application_started_at ? `<span>신청 진행 시작 ${esc(HY.fmtDateTime(request.application_started_at))}</span>` : ""}${request.institution_confirmed_at ? `<span>기관 접수 확인 ${esc(HY.fmtDateTime(request.institution_confirmed_at))}</span>` : ""}${request.service_started_at ? `<span>이용 시작 ${esc(HY.fmtDateTime(request.service_started_at))}</span>` : ""}${request.note ? `<span>처리 메모: ${esc(request.note)}</span>` : ""}</div></div>`
          : "";
        main.innerHTML = `
          ${priorityHTML()}
          <div class="guardian-detail">
            ${back}
            <section class="g-card service-detail-head">
              <div class="service-card-top">
                <span class="pill pill-soft">${icon("user", 13)}${esc(elderLabel(item, elders))}</span>
                <span class="pill pill-ok">${icon("checkCircle", 13)}담당 복지사 승인 완료</span>
                ${HY.pill(meta.label, meta.tone)}
              </div>
              <h1>${esc(item.name)}</h1>
              <p class="v3-body-text">${esc(item.summary || (item.kind === "place" ? `${item.facility_group || "주변 복지시설"}` : "서비스 소개가 제공되지 않았어요."))}</p>
              <p class="service-card-meta">${icon("clock", 13)}승인 시각 ${esc(item.reviewed_at ? HY.fmtDateTime(item.reviewed_at) : "—")}</p>
            </section>

            <section class="eligibility-notice" role="note">
              <strong>${icon("info", 18)}이용 조건 확인 필요</strong>
              <p>담당 복지사가 추천 전달을 승인한 것이며, 실제 지원 자격이 확정된 것은 아니에요. 신청 전에 이용 조건을 확인해 주세요.</p>
              ${eligibilityText ? `<p class="eligibility-text">${esc(eligibilityText)}</p>` : `<p class="eligibility-text">이용 조건 정보가 확인되지 않았어요 — 담당 복지사에게 확인해 주세요.</p>`}
            </section>

            ${detailSection("담당자가 전달한 안내", `<p class="v3-body-text">${esc(item.guardian_message || "별도 안내 문구가 없어요.")}</p>`)}
            ${detailSection("서비스 소개 (공공데이터 요약)", `<p class="v3-body-text">${esc(item.summary || "서비스 소개가 제공되지 않았어요.")}</p>`)}
            ${detailSection("공공데이터 원문", quotes.length ? quotes.map((q, idx) => `<blockquote class="evidence-quote"><span class="quote-tag">원문 인용 ${idx + 1}${q.section ? ` · ${esc(SECTION_LABELS[q.section] || q.section)}` : ""}</span><p>${esc(q.text)}</p><span class="quote-meta">${esc(publicSourceLabel(q.source))} · 조회 ${esc(q.fetched_at ? HY.fmtDateTime(q.fetched_at) : "—")}</span></blockquote>`).join("") : `<p class="v3-body-text muted-text">공공데이터 원문 인용이 제공되지 않았어요.</p>`)}
            ${detailSection("신청 방법", `<p class="v3-body-text">${esc(item.apply || (hasLink ? "공식 온라인 신청 페이지에서 신청할 수 있어요." : "방문·상담 또는 담당 복지사 도움으로 신청해요."))}</p>${item.contact ? `<p class="v3-body-text muted-text">문의처: ${esc(item.contact)}</p>` : ""}${item.facility_group ? `<p class="v3-body-text muted-text">시설 구분: ${esc(item.facility_group)}${item.distance_m !== null && item.distance_m !== undefined ? ` · 거리 ${HY.fmtInt(item.distance_m)}m` : ""}</p>` : ""}${extra.address ? `<p class="v3-body-text muted-text">주소: ${esc(extra.address)}</p>` : ""}${extra.phone ? `<p class="v3-body-text muted-text">전화: ${esc(extra.phone)}</p>` : ""}`)}
            ${detailSection("공공자료 출처·조회 시각", `<p class="v3-body-text">${esc(publicSourceLabel(item.source))}${item.service_id ? ` · 서비스 ID ${esc(item.service_id)}` : ""}${item.place_id ? ` · 시설 ID ${esc(item.place_id)}` : ""}</p><p class="v3-body-text muted-text">조회 시각 ${esc(item.cited_from && item.cited_from.fetched_at ? HY.fmtDateTime(item.cited_from.fetched_at) : "—")}</p>`)}

            <section class="apply-box" aria-label="서비스 신청">
              <h3>서비스 신청</h3>
              ${hasLink ? `<p class="v3-body-text">공식 온라인 신청 페이지가 확인됐어요. 아래 버튼으로 신청 페이지를 열 수 있어요.</p>` : `<p class="v3-body-text">공식 온라인 신청 주소가 확인되지 않았어요. 담당 복지사에게 신청 도움을 요청해 주세요.</p>`}
              ${msg ? `<div class="inline-success" role="status">${icon("checkCircle", 18)}<span>${esc(msg)}</span></div>` : ""}
              ${errMsg ? `<div class="inline-error" role="alert">${icon("alert", 18)}<span>${esc(errMsg)}</span></div>` : ""}
              ${hasLink ? `<button type="button" class="btn btn-primary btn-block v3-primary-action" data-open-official data-focus-key="open-official">${icon("link", 18)}서비스 신청하기</button><p class="fine-print">${icon("info", 13)}공식 신청 페이지가 새 창으로 열려요. 페이지를 열었다고 접수나 이용이 완료되는 것은 아니에요.</p>` : ""}
              ${requestHTML}
              <button type="button" class="btn ${hasLink ? "btn-ghost" : "btn-primary"} btn-block v3-primary-action" data-request-help data-focus-key="request-help" ${request || busy ? "disabled" : ""}>${icon(request ? "checkCircle" : "handHeart", 18)}${request ? "도움 요청 완료" : "신청 도움 요청"}</button>
              <p class="fine-print">${icon("info", 13)}신청 도움 요청은 서버에 1건만 기록되며, 담당 복지사 화면에서 확인하고 진행 상태를 바꿀 수 있어요.</p>
            </section>
          </div>`;
        bindDetailEvents();
      }

      function bindDetailEvents() {
        HY.qsa("[data-back-list]", main).forEach((btn) => btn.addEventListener("click", () => HY.go("#/guardian")));
        const retry = main.querySelector("[data-retry-detail]");
        if (retry) retry.addEventListener("click", () => loadDetail(currentRoute.params.itemId, false));
        const officialBtn = main.querySelector("[data-open-official]");
        if (officialBtn) officialBtn.addEventListener("click", () => openOfficial(officialBtn));
        const helpBtn = main.querySelector("[data-request-help]");
        if (helpBtn) helpBtn.addEventListener("click", () => requestHelp(helpBtn));
        bindFallEvents();
      }

      function openOfficial(btn) {
        if (busy || !detail) return;
        const url = detail.link;
        if (!url || !/^https?:\/\//i.test(url)) {
          actionErrors[currentRoute.params.itemId] = "공식 신청 주소가 확인되지 않았어요.";
          render();
          return;
        }
        // window.open은 클릭 처리 안에서 동기적으로 호출해야 팝업 차단을 피할 수 있다.
        const win = window.open(url, "_blank");
        if (!win) {
          actionErrors[currentRoute.params.itemId] = "신청 페이지를 열지 못했어요. 브라우저의 팝업 차단을 확인해 주세요.";
          render();
          return;
        }
        try {
          win.opener = null;
        } catch (e) {
          /* ignore */
        }
        actionErrors[currentRoute.params.itemId] = "";
        actionMessages[currentRoute.params.itemId] = "신청 페이지를 열었어요";
        render();
        HY.toast("신청 페이지를 열었어요.", "success");
        void btn;
      }

      async function requestHelp(btn) {
        if (busy) return;
        const itemId = currentRoute.params.itemId;
        busy = true;
        try {
          await HY.withBusy(btn, async () => {
            // 신청 직전에 승인·공유 상태를 서버에서 다시 확인한다.
            let fresh;
            try {
              fresh = await HY.api(`/me/recommendations/${encodeURIComponent(itemId)}`);
            } catch (err) {
              detail = null;
              if (err && (err.status === 403 || err.status === 404)) detailBlocked = err.status === 403 ? "forbidden" : "not_found";
              else detailError = HY.errorText(err);
              render();
              HY.toast(err && err.message ? err.message : "승인 상태를 확인하지 못했어요.", "warn");
              return;
            }
            if (fresh.request) {
              detail = fresh;
              actionErrors[itemId] = "";
              actionMessages[itemId] = "이미 신청 도움을 요청했어요.";
              render();
              return;
            }
            try {
              const res = await HY.api(`/me/recommendations/${encodeURIComponent(itemId)}/request`, { method: "POST", body: {} });
              detail = Object.assign({}, fresh, { request: res });
              actionErrors[itemId] = "";
              actionMessages[itemId] = "담당자에게 신청 도움을 요청했어요";
              render();
              HY.toast("담당자에게 신청 도움을 요청했어요.", "success");
            } catch (err) {
              if (err && err.status === 409) {
                try {
                  const again = await HY.api(`/me/recommendations/${encodeURIComponent(itemId)}`);
                  detail = again;
                  actionErrors[itemId] = "";
                  actionMessages[itemId] = again.request ? "이미 신청 도움을 요청했어요." : "";
                  render();
                  HY.toast("이미 신청 도움을 요청했어요.", "info");
                  return;
                } catch (e2) {
                  /* fall through */
                }
              }
              if (err && (err.status === 403 || err.status === 404)) {
                detail = null;
                detailBlocked = err.status === 403 ? "forbidden" : "not_found";
                render();
                HY.toast(err.message || "승인된 서비스만 신청할 수 있어요.", "warn");
                return;
              }
              actionErrors[itemId] = err && err.message ? err.message : "신청 도움 요청에 실패했어요. 잠시 후 다시 시도해 주세요.";
              render();
              HY.toast(actionErrors[itemId], "error");
            }
          });
        } finally {
          busy = false;
        }
      }

      function render() {
        if (destroyed) return;
        const focus = captureFocus();
        updateBell();
        if (currentRoute.params.view === "detail") renderDetail();
        else renderList();
        restoreFocus(focus);
      }

      bellBtn.addEventListener("click", () => {
        const targetId = notifState.unread > 0 ? "#guardian-server-notifications" : "#guardian-notifications";
        if (currentRoute.params.view === "detail") {
          HY.go("#/guardian");
          window.setTimeout(() => {
            const el = root.querySelector(targetId);
            if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
          }, 60);
          return;
        }
        const n = unreadItems().length + (notifState.unread || 0);
        if (!n) {
          HY.toast("새 알림이 없어요.", "info");
          return;
        }
        const el = root.querySelector(targetId);
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      });
      if (fallJumpBtn) fallJumpBtn.addEventListener("click", scrollToFallCard);

      async function refreshCurrent(force) {
        if (destroyed || document.hidden) return;
        await loadList(!force);
        if (currentRoute.params.view === "detail") {
          const itemId = currentRoute.params.itemId;
          const exists = (recs || []).some((r) => String(r.id) === String(itemId));
          if (!exists) {
            detail = null;
            detailBlocked = "stale";
            render();
          } else {
            await loadDetail(itemId, !force);
          }
        }
      }

      loading = true;
      render();
      await loadList(false);
      if (currentRoute.params.view === "detail" && currentRoute.params.itemId) {
        await loadDetail(currentRoute.params.itemId, false);
      }
      refreshTimer = window.setInterval(() => refreshCurrent(false), 5000);
      fallPoll = HY.fall.startPoll(() => loadFallEvents(true), 1000);

      return {
        update(nextRoute) {
          currentRoute = nextRoute || { params: { view: "list" } };
          actionErrors = {};
          actionMessages = {};
          if (currentRoute.params.view === "detail" && currentRoute.params.itemId) {
            detail = null;
            detailBlocked = "";
            detailError = "";
            render();
            loadDetail(currentRoute.params.itemId, false);
          } else {
            render();
          }
          window.scrollTo({ top: 0, behavior: "auto" });
        },
        destroy() {
          destroyed = true;
          if (refreshTimer) window.clearInterval(refreshTimer);
          if (fallPoll) fallPoll.stop();
        },
      };
    },
  };
})();

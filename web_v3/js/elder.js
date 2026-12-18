/* 효자신 v3 연동 웹 — 어르신 화면 (실서버 /me/today + 위치 동의 API)
 * - 추천 검토·승인·보호자 신청 기능은 이 화면에 넣지 않는다.
 * - v3에 아직 없는 안부 응답·긴급 도움 요청은 버튼을 만들지 않고 "준비 중"으로 표시한다.
 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;

  const MISSING_LABELS = {
    no_data: "아직 오늘 걸음 기록이 수신되지 않았어요.",
    stale: "슬리퍼 수신이 잠시 멈췄어요.",
    offline: "슬리퍼가 연결되어 있지 않아요.",
    insufficient: "오늘 측정값이 충분하지 않아요.",
  };
  const STATUS_OPTIONS = [
    { key: "ok", label: "괜찮아요", icon: "smile", tone: "ok" },
    { key: "sick", label: "몸이 아파요", icon: "pill", tone: "warn" },
    { key: "no_meal", label: "밥을 못 먹었어요", icon: "meal", tone: "warn" },
    { key: "no_sleep", label: "잠을 못 잤어요", icon: "moon", tone: "warn" },
    { key: "lonely", label: "적적해요", icon: "lonely", tone: "warn" },
    { key: "hospital", label: "병원에 가야 해요", icon: "hospital", tone: "warn" },
  ];

  function slipperLabel(v) {
    if (v === true) return { text: "착용·수신됨", tone: "ok" };
    if (v === false) return { text: "신호 없음", tone: "warn" };
    return { text: "미측정", tone: "muted" };
  }

  function todayLabel() {
    return new Date().toLocaleDateString("ko-KR", { month: "long", day: "numeric", weekday: "long" });
  }

  HY.views.elder = {
    async mount(root) {
      const account = HY.state.account || {};
      const elderId = account.elder_id || (account.elders && account.elders[0] && account.elders[0].id) || null;
      let today = null;
      let locationMeta = null;
      let locationError = "";
      let locationBusy = false;
      let locationMessage = "";
      let reportBusy = false;
      let reportMessage = "";
      let reportTone = "ok";
      let destroyed = false;
      let fallState = { active: null, items: [], error: "", unavailable: false, busy: false, actionError: "", loading: false, initialized: false, lastHash: "" };
      let notifState = { items: [], unread: 0, error: "", open: false, loading: false, initialized: false, lastHash: "" };
      let fallPoll = null;
      let fallTimer = null;

      root.innerHTML = `
        <div class="app-shell elder-app">
          <header class="app-top">
            <div class="app-brand"><span class="logo-mark xs">${HY.icon("logo", 20)}</span><span class="app-brand-name">효자신</span></div>
            <div class="app-top-right">
              <span class="badge badge-soft">v3 연동</span>
              <button type="button" class="icon-btn" id="elder-bell" aria-label="알림 보기" style="position:relative">${HY.icon("bell", 19)}<span class="notif-count" id="elder-bell-count" hidden></span></button>
              <button type="button" class="icon-btn ghost" data-action="logout" aria-label="로그아웃">${HY.icon("logout", 19)}</button>
            </div>
            <div class="notif-panel" id="elder-notif-panel" hidden></div>
          </header>
          <div id="elder-fall-layer"></div>
          <main class="elder-main">
            <div id="elder-fall-banner"></div>
            <section class="elder-greeting">
              <h1>안녕하세요, <strong id="elder-alias">어르신</strong>님</h1>
              <p class="elder-date">${esc(todayLabel())}</p>
            </section>
            <div id="elder-today"><div class="loading-block"><span class="spinner"></span>오늘 정보를 불러오는 중…</div></div>
            <section class="elder-ask" id="elder-checkin"></section>
            <section class="elder-ask" id="elder-location"></section>
          </main>
          <footer class="app-foot">신규 백엔드(v3) 실서버 연동 화면 · 오늘의 상태 선택·긴급 도움 요청은 담당 복지사에게 전달돼요 · 안부 확인 응답은 준비 중이에요</footer>
        </div>`;

      const fallLayer = root.querySelector("#elder-fall-layer");
      const fallBanner = root.querySelector("#elder-fall-banner");
      const bellBtn = root.querySelector("#elder-bell");
      const bellCount = root.querySelector("#elder-bell-count");
      const notifPanel = root.querySelector("#elder-notif-panel");
      HY.fall.bindSoundToggle(root);
      root.querySelector('[data-action="logout"]').addEventListener("click", () => HY.logout());

      function renderToday() {
        const box = root.querySelector("#elder-today");
        if (!box) return;
        if (!today) {
          box.innerHTML = HY.emptyState("info", "오늘 정보를 불러오지 못했어요", "잠시 후 다시 시도해 주세요.");
          return;
        }
        const aliasEl = root.querySelector("#elder-alias");
        if (aliasEl) aliasEl.textContent = today.alias || account.display_name || "어르신";
        const hasSteps = today.steps !== null && today.steps !== undefined;
        const reasonKey = today.missing_reason && today.missing_reason.all;
        const reason = !hasSteps ? MISSING_LABELS[reasonKey] || "오늘은 아직 걸음 기록이 없어요." : "";
        const slipper = today.slipper || {};
        const l = slipperLabel(slipper.L);
        const r = slipperLabel(slipper.R);
        const anyConnected = slipper.L === true || slipper.R === true;
        const anyNoSignal = slipper.L === false || slipper.R === false;
        const connection = anyConnected ? { label: "슬리퍼 연결됨", tone: "ok" } : anyNoSignal ? { label: "슬리퍼 신호 없음", tone: "warn" } : { label: "슬리퍼 상태 미측정", tone: "muted" };
        const activityState = hasSteps ? { label: "오늘 걸음 기록 있음", tone: "ok" } : today.source === "slipper" && anyNoSignal ? { label: "미수신 (슬리퍼 신호 없음)", tone: "warn" } : { label: "아직 수신 전", tone: "muted" };
        const compareText = hasSteps
          ? today.baseline_steps !== null && today.baseline_steps !== undefined
            ? `평소 ${HY.fmtInt(today.baseline_steps)}걸음 기준`
            : "평소 기준선 정보가 아직 없어 비교할 수 없어요."
          : "오늘 걸음 기록이 없어 평소와 비교할 수 없어요.";
        box.innerHTML = `
          <section class="elder-steps-card" aria-label="오늘 걸음 수">
            <div class="steps-head">
              <span class="steps-title">오늘 걸음 수</span>
              ${HY.sourceBadge(today.source)}
            </div>
            <div class="steps-big">${hasSteps ? `<strong>${HY.fmtInt(today.steps)}</strong><span>걸음</span>` : `<strong class="empty">측정 안 됨</strong>`}</div>
            ${reason ? `<p class="connect-note">${HY.icon("info", 16)}<span>${esc(reason)}</span></p>` : ""}
            <div class="v3-slipper-row">
              <div class="v3-slipper-item"><span>왼발 슬리퍼</span>${HY.pill(l.text, l.tone)}</div>
              <div class="v3-slipper-item"><span>오른발 슬리퍼</span>${HY.pill(r.text, r.tone)}</div>
            </div>
            <p class="last-record">${HY.icon("clock", 14)}마지막 수신 · ${esc(slipper.last_received_at ? HY.fmtDateTime(slipper.last_received_at) : "수신 기록 없음")}</p>
          </section>
          <section class="g-card elder-state-card" aria-label="현재 활동 상태">
            <div class="g-card-head"><h3>현재 상태</h3>${HY.pill(activityState.label, activityState.tone)}</div>
            <div class="detail-facts">
              <div><span>현재 활동 상태</span><strong>${esc(activityState.label)}</strong></div>
              <div><span>슬리퍼 연결 상태</span><strong>${esc(connection.label)}</strong></div>
              <div><span>평소 대비 활동량 변화</span><strong>${esc(compareText)}</strong></div>
            </div>
            <p class="fine-print">${HY.icon("info", 13)}수신이 없는 날은 0걸음이나 활동량 감소로 해석하지 않아요.</p>
          </section>`;
      }

      function renderCheckin() {
        const box = root.querySelector("#elder-checkin");
        if (!box) return;
        const pending = today && today.pending_checkin;
        const lastReport = today && today.last_report;
        box.innerHTML = `
          <div class="ask-head">
            <h2>오늘의 상태 · 안부 확인</h2>
            <p class="ask-sub">상태 선택·긴급 도움 요청은 실서버에 전달돼요</p>
          </div>
          ${pending ? `<div class="checkin-card"><div class="checkin-card-head"><span class="checkin-badge">${HY.icon("heart", 14)}안부 확인 요청</span></div><h2>${esc(pending.question || "오늘 안부를 확인해 주세요.")}</h2><p class="fine-print">${HY.icon("info", 13)}안부 확인 응답 전송 API는 신규 백엔드에서 준비 중이에요. 아래 오늘의 상태 선택으로 현재 상태를 전달할 수 있어요.</p></div>` : ""}
          <div class="g-card elder-status-preview">
            <div class="g-card-head"><h3>오늘의 상태 선택</h3>${HY.pill("실서버 전달", "ok")}</div>
            ${reportMessage ? `<div class="inline-${reportTone === "bad" ? "error" : reportTone === "warn" ? "warn" : "success"}" role="status">${HY.icon(reportTone === "bad" ? "alert" : "checkCircle", 18)}<span>${esc(reportMessage)}</span></div>` : ""}
            <div class="elder-preview-grid" role="group" aria-label="오늘의 상태 선택">${STATUS_OPTIONS.map((s) => `<button type="button" class="status-btn status-${s.tone}" data-report-kind="${s.key}" data-focus-key="report-${s.key}" ${reportBusy ? "disabled" : ""}><span class="status-ico">${HY.icon(s.icon, 28)}</span><span class="status-label">${esc(s.label)}</span></button>`).join("")}</div>
            <button type="button" class="btn btn-emergency btn-block" data-report-kind="sos" data-focus-key="report-sos" ${reportBusy ? "disabled" : ""}>${HY.icon("siren", 22)}긴급 도움 요청</button>
            <p class="fine-print">${HY.icon("info", 13)}‘괜찮아요’는 바로 기록되고, 나머지 상태와 긴급 도움 요청은 확인 창에서 한 번 더 확인한 뒤 담당 복지사에게 전달돼요. 긴급 도움 요청은 119 신고가 아니에요. 아주 급하면 119에 전화해 주세요.</p>
          </div>
          ${lastReport ? `<div class="g-card"><div class="g-card-head"><h3>최근에 전한 상태</h3>${HY.pill(HY.REPORT_LABELS[lastReport.kind || lastReport.type] || lastReport.label || "상태 기록", lastReport.kind === "sos" ? "bad" : "info")}</div><p class="muted-text">${esc(HY.REPORT_LABELS[lastReport.kind || lastReport.type] || lastReport.label || "상태 기록")} · ${esc(HY.fmtDateTime(lastReport.created_at || lastReport.at))}${lastReport.case_id ? ` · 케이스 #${esc(lastReport.case_id)}` : ""}</p></div>` : ""}`;
        HY.qsa("[data-report-kind]", box).forEach((btn) => btn.addEventListener("click", () => handleReportClick(btn.dataset.reportKind, btn)));
      }

      async function handleReportClick(kind, btn) {
        if (reportBusy) return;
        const label = HY.REPORT_LABELS[kind] || kind;
        if (kind === "sos") {
          const ok = await HY.modal({
            title: "긴급 도움을 요청할까요?",
            body: "<p><strong>담당 복지사에게 바로 전달돼요.</strong><br />실수로 누르셨다면 취소를 눌러 주세요.</p><p class=\"confirm-note warn\">119 신고가 아니에요. 아주 급하면 119에 전화해 주세요.</p>",
            confirmLabel: "네, 도와주세요",
            cancelLabel: "취소",
            tone: "danger",
          });
          if (!ok) return;
        } else if (kind !== "ok") {
          const ok = await HY.modal({
            title: `‘${label}’ 상태를 전달할까요?`,
            body: `<p>담당 복지사가 확인할 수 있도록 오늘의 상태를 전달해요.</p><p class="confirm-note">${HY.icon("info", 14)}취소하면 아무것도 전달되지 않아요.</p>`,
            confirmLabel: "상태 전달하기",
            cancelLabel: "취소",
          });
          if (!ok) return;
        }
        reportBusy = true;
        reportMessage = "";
        renderCheckin();
        try {
          await HY.withBusy(btn, async () => {
            const res = await HY.api("/me/reports", { method: "POST", body: { kind } });
            reportTone = kind === "sos" ? "warn" : "ok";
            reportMessage = kind === "sos" ? `긴급 도움 요청을 전달했어요 · ${HY.fmtHM(res.created_at)}${res.case_id ? ` · 케이스 #${res.case_id}` : ""}` : `‘${label}’ 상태를 전달했어요 · ${HY.fmtHM(res.created_at)}`;
            try {
              today = await HY.api("/me/today", { skipAuthRedirect: true });
            } catch (e) {
              /* 오늘 정보 갱신 실패는 전달 성공을 취소하지 않는다 */
            }
            if (!destroyed) {
              renderToday();
              renderCheckin();
            }
            HY.toast(kind === "sos" ? "긴급 도움 요청을 전달했어요." : `‘${label}’ 상태를 전달했어요.`, kind === "sos" ? "warn" : "success");
          });
        } catch (err) {
          reportTone = "bad";
          reportMessage = `상태를 전달하지 못했어요: ${HY.errorText(err)}`;
          if (!destroyed) renderCheckin();
          HY.toast(reportMessage, "error");
        } finally {
          reportBusy = false;
          if (!destroyed) renderCheckin();
        }
      }

      function renderLocation() {
        const box = root.querySelector("#elder-location");
        if (!box) return;
        if (!elderId) {
          box.innerHTML = `<div class="ask-head"><h2>위치 정보 공유</h2></div>${HY.emptyState("pin", "위치 정보를 사용할 수 없어요", "이 계정에 연결된 어르신 대상자 정보가 없어요.")}`;
          return;
        }
        if (locationError) {
          box.innerHTML = `
            <div class="ask-head"><h2>위치 정보 공유</h2><p class="ask-sub">선택 기능</p></div>
            <div class="priority-card tone-warn">
              <div class="priority-card-head"><span class="priority-ico">${HY.icon("alert", 22)}</span><div><h2>위치 정보 상태를 불러오지 못했어요</h2><p>${esc(locationError)}</p></div></div>
              <button type="button" class="btn btn-ghost btn-block" data-location-retry>${HY.icon("refresh", 16)}다시 불러오기</button>
            </div>`;
          box.querySelector("[data-location-retry]").addEventListener("click", () => loadLocation());
          return;
        }
        if (!locationMeta) {
          box.innerHTML = `<div class="ask-head"><h2>위치 정보 공유</h2></div><div class="loading-block"><span class="spinner"></span>위치 정보 상태를 확인하는 중…</div>`;
          return;
        }
        const consent = !!locationMeta.consent;
        const has = !!locationMeta.has_location;
        box.innerHTML = `
          <div class="ask-head"><h2>위치 정보 공유</h2><p class="ask-sub">선택 기능 · 언제든 철회 가능</p></div>
          <div class="g-card">
            <div class="g-card-head"><h3>스마트폰 위치 정보</h3>${HY.pill(consent ? "공유 동의함" : "공유 안 함", consent ? "ok" : "muted")}</div>
            <p class="muted-text v3-body-text">동의하면 가까운 복지시설을 찾는 데에만 사용해요. 위치는 30분 동안만 보관되고, 공유를 중단하면 바로 삭제돼요. 정확한 좌표는 화면에 표시하지 않아요.</p>
            <div class="v3-location-meta">
              <div><span>최근 위치 수신</span><strong>${has ? esc(HY.fmtDateTime(locationMeta.captured_at)) : "없음"}</strong></div>
              <div><span>정확도</span><strong>${has && locationMeta.accuracy_m !== null && locationMeta.accuracy_m !== undefined ? `${HY.fmtInt(locationMeta.accuracy_m)}m` : "—"}</strong></div>
              <div><span>만료 시각</span><strong>${has ? esc(HY.fmtDateTime(locationMeta.expires_at)) : "—"}</strong></div>
            </div>
            ${locationMessage ? `<p class="v3-inline-message" role="status">${HY.icon("info", 15)}<span>${esc(locationMessage)}</span></p>` : ""}
            <div class="v3-location-actions">
              <button type="button" class="btn ${consent ? "btn-ghost" : "btn-primary"} btn-block v3-primary-action" data-location-toggle ${locationBusy ? "disabled" : ""}>${HY.icon(consent ? "x" : "shield", 18)}${consent ? "위치 정보 공유 중단" : "위치 정보 공유 동의"}</button>
              ${consent ? `<button type="button" class="btn btn-ok btn-block v3-primary-action" data-location-send ${locationBusy ? "disabled" : ""}>${HY.icon("pin", 18)}현재 위치를 한 번 전송</button>` : ""}
            </div>
            <p class="fine-print">${HY.icon("info", 13)}브라우저가 위치 권한을 물어보면 허용해 주세요. 거부해도 다른 기능은 그대로 사용할 수 있어요.</p>
          </div>`;
        const toggleBtn = box.querySelector("[data-location-toggle]");
        if (toggleBtn) toggleBtn.addEventListener("click", () => toggleLocation(!consent, toggleBtn));
        const sendBtn = box.querySelector("[data-location-send]");
        if (sendBtn) sendBtn.addEventListener("click", () => sendLocation(sendBtn));
      }

      async function loadLocation() {
        if (!elderId) {
          renderLocation();
          return;
        }
        locationError = "";
        try {
          locationMeta = await HY.api(`/elders/${encodeURIComponent(elderId)}/location`, { skipAuthRedirect: true });
        } catch (err) {
          locationError = HY.errorText(err);
        }
        if (!destroyed) renderLocation();
      }

      async function toggleLocation(granted, btn) {
        if (locationBusy) return;
        locationBusy = true;
        locationMessage = "";
        try {
          await HY.withBusy(btn, async () => {
            const res = await HY.api(`/elders/${encodeURIComponent(elderId)}/location-consent`, { method: "PUT", body: { granted }, skipAuthRedirect: true });
            locationMessage = granted ? "위치 정보 공유에 동의했어요." : "위치 정보 공유를 중단했어요. 저장된 위치도 삭제했어요.";
            HY.toast(locationMessage, "success");
            locationMeta = await HY.api(`/elders/${encodeURIComponent(elderId)}/location`, { skipAuthRedirect: true });
            void res;
          });
        } catch (err) {
          locationMessage = HY.errorText(err);
          HY.toast(locationMessage, "error");
        } finally {
          locationBusy = false;
          if (!destroyed) renderLocation();
        }
      }

      function sendLocation(btn) {
        if (locationBusy) return;
        if (!navigator.geolocation) {
          locationMessage = "이 브라우저에서는 위치 기능을 사용할 수 없어요.";
          renderLocation();
          return;
        }
        locationBusy = true;
        locationMessage = "현재 위치를 확인하는 중…";
        renderLocation();
        navigator.geolocation.getCurrentPosition(
          async (pos) => {
            try {
              await HY.api(`/elders/${encodeURIComponent(elderId)}/location`, {
                method: "POST",
                body: {
                  lat: pos.coords.latitude,
                  lng: pos.coords.longitude,
                  accuracy_m: pos.coords.accuracy !== undefined && pos.coords.accuracy !== null ? Math.round(pos.coords.accuracy) : null,
                },
                skipAuthRedirect: true,
              });
              locationMessage = "현재 위치를 전송했어요. 정확한 좌표는 화면에 표시하지 않아요.";
              HY.toast("현재 위치를 전송했어요.", "success");
              locationMeta = await HY.api(`/elders/${encodeURIComponent(elderId)}/location`, { skipAuthRedirect: true });
            } catch (err) {
              locationMessage = HY.errorText(err);
              HY.toast(locationMessage, "error");
            } finally {
              locationBusy = false;
              if (!destroyed) renderLocation();
            }
          },
          (geoErr) => {
            locationBusy = false;
            locationMessage = geoErr && geoErr.code === 1 ? "위치 권한이 거부되어 전송하지 않았어요." : "현재 위치를 확인하지 못했어요. 잠시 후 다시 시도해 주세요.";
            if (!destroyed) renderLocation();
          },
          { enableHighAccuracy: false, timeout: 8000, maximumAge: 60000 }
        );
        void btn;
      }

      /* ------------------------------------------- 실시간 낙상 의심 대응 */
      function updateElderBell() {
        if (bellCount) {
          bellCount.hidden = !notifState.unread;
          bellCount.textContent = String(notifState.unread || 0);
        }
        if (bellBtn) bellBtn.setAttribute("aria-label", notifState.unread ? `알림 ${notifState.unread}개 읽지 않음` : "알림 보기");
        if (notifState.open) renderElderNotifPanel();
        else if (notifPanel) notifPanel.hidden = true;
      }

      function renderElderNotifPanel() {
        if (!notifPanel) return;
        if (!notifState.open) {
          notifPanel.hidden = true;
          return;
        }
        notifPanel.hidden = false;
        notifPanel.innerHTML = `<div class="notif-panel-head" style="display:flex;justify-content:space-between;align-items:center;gap:8px"><span>실시간 인앱 알림</span>${notifState.unread ? `<button type="button" class="btn btn-ghost btn-sm" data-elder-notif-read-all>모두 읽음</button>` : ""}</div>${HY.fall.notificationsHTML(notifState.items, notifState.unread, { id: "elder-notif-list", error: notifState.error, showCaseButton: false })}`;
        HY.qsa("[data-fall-notif-read]", notifPanel).forEach((btn) => btn.addEventListener("click", () => markElderNotificationsRead([Number(btn.dataset.fallNotifRead)])));
        const allBtn = notifPanel.querySelector("[data-elder-notif-read-all]");
        if (allBtn) allBtn.addEventListener("click", () => markElderNotificationsRead(notifState.items.filter((i) => !i.read_at).map((i) => i.id)));
      }

      async function markElderNotificationsRead(ids) {
        const clean = (ids || []).map(Number).filter((n) => Number.isInteger(n) && n > 0);
        if (!clean.length) return;
        try {
          await HY.api("/notifications/read", { method: "POST", body: { ids: clean } });
          await loadFallEvents(true);
        } catch (err) {
          HY.toast(HY.errorText(err), "error");
        }
      }

      function renderFall() {
        if (!fallLayer || !fallBanner) return;
        const active = fallState.active;
        const awaiting = active && active.status === "awaiting_elder" && !active.elder_response;
        if (awaiting) {
          fallLayer.innerHTML = HY.fall.elderOverlayHTML(active, { busy: fallState.busy, error: fallState.actionError, soundHTML: HY.fall.soundToggleHTML() });
          fallBanner.innerHTML = "";
          document.body.classList.add("fall-modal-open");
          HY.fall.bindSoundToggle(fallLayer);
          HY.qsa("[data-fall-elder-response]", fallLayer).forEach((btn) => btn.addEventListener("click", () => respondFall(btn.dataset.fallElderResponse)));
        } else {
          fallLayer.innerHTML = "";
          document.body.classList.remove("fall-modal-open");
          fallBanner.innerHTML = active ? HY.fall.elderBannerHTML(active) : "";
        }
      }

      async function respondFall(response) {
        if (fallState.busy || !fallState.active) return;
        fallState.busy = true;
        fallState.actionError = "";
        renderFall();
        try {
          const res = await HY.api(`/fall-events/${encodeURIComponent(fallState.active.id)}/elder-response`, { method: "POST", body: { response } });
          fallState.active = res;
          fallState.lastHash = "";
          HY.toast(response === "help" ? "도움이 필요하다고 전달했어요. 담당 복지사에게 인계돼요." : "괜찮다고 전달했어요. 보호자 확인을 기다려요.", response === "help" ? "warn" : "success");
        } catch (err) {
          fallState.actionError = HY.errorText(err);
          HY.toast(fallState.actionError, "error");
          await loadFallEvents(true);
        } finally {
          fallState.busy = false;
          if (!destroyed) renderFall();
        }
      }

      async function loadFallEvents(silent) {
        if (!elderId || fallState.loading) return;
        fallState.loading = true;
        const [fRes, nRes] = await Promise.allSettled([HY.api(`/elders/${encodeURIComponent(elderId)}/fall-events`), HY.api("/notifications")]);
        fallState.loading = false;
        if (destroyed) return;
        let fallChanged = false;
        let notifChanged = false;
        if (fRes.status === "fulfilled") {
          const active = fRes.value && fRes.value.active ? fRes.value.active : null;
          const items = (fRes.value && fRes.value.items) || [];
          const hash = JSON.stringify({ active, items });
          if (hash !== fallState.lastHash) {
            fallState.active = active;
            fallState.items = items;
            fallState.error = "";
            fallState.unavailable = false;
            fallState.lastHash = hash;
            fallChanged = true;
          }
          if (active && active.status === "awaiting_elder" && !active.elder_response) {
            const key = HY.fall.seenKey("fall-elder", active.id, "awaiting_elder");
            if (!HY.fall.hasSeen(key)) {
              HY.fall.markSeen(key);
              if (fallState.initialized) {
                HY.fall.beep();
                HY.toast("낙상 의심 신호가 감지되었어요. 괜찮으세요?", "error");
              }
            }
          }
          fallState.initialized = true;
        } else {
          const err = fRes.reason;
          if (err && (err.status === 404 || err.code === "NOT_FOUND")) {
            if (!fallState.unavailable) {
              fallState.unavailable = true;
              fallChanged = true;
            }
          } else {
            const msg = HY.errorText(err);
            if (fallState.error !== msg) {
              fallState.error = msg;
              fallChanged = true;
            }
          }
        }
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
        if (fallChanged) renderFall();
        if (fallChanged || notifChanged) updateElderBell();
        if (notifChanged && notifState.open) renderElderNotifPanel();
        void silent;
      }

      function updateFallTimer() {
        if (!fallState.active || !fallLayer) return;
        const el = fallLayer.querySelector("[data-fall-timer]");
        if (el) el.textContent = HY.fall.remainingText(fallState.active);
      }

      function onElderDocumentClick(ev) {
        if (!notifState.open) return;
        if (notifPanel && notifPanel.contains(ev.target)) return;
        if (bellBtn && bellBtn.contains(ev.target)) return;
        notifState.open = false;
        updateElderBell();
      }
      if (bellBtn) bellBtn.addEventListener("click", () => {
        notifState.open = !notifState.open;
        updateElderBell();
        if (notifState.open) loadFallEvents(true);
      });
      document.addEventListener("click", onElderDocumentClick);

      try {
        today = await HY.api("/me/today", { skipAuthRedirect: true });
      } catch (err) {
        if (destroyed) return { destroy() {} };
        root.innerHTML = `<div class="fatal-screen"><h1>오늘 정보를 불러오지 못했어요</h1><p>${esc(HY.errorText(err))}</p><button class="btn btn-primary" onclick="location.reload()">다시 시도</button></div>`;
        return { destroy() {} };
      }
      if (destroyed) return { destroy() {} };
      renderToday();
      renderCheckin();
      renderLocation();
      loadLocation();
      renderFall();
      fallPoll = HY.fall.startPoll(() => loadFallEvents(true), 1000);
      fallTimer = window.setInterval(updateFallTimer, 1000);

      return {
        destroy() {
          destroyed = true;
          if (fallPoll) fallPoll.stop();
          if (fallTimer) window.clearInterval(fallTimer);
          document.body.classList.remove("fall-modal-open");
          document.removeEventListener("click", onElderDocumentClick);
        },
      };
    },
  };
})();

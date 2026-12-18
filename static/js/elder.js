/* 효자신 — 어르신 화면 (모바일 앱 · 큰 글씨 · 최소 정보)
 * 상태 기록과 긴급 도움 요청을 구분한다.
 * - 괜찮아요: 서버가 지원하는 ok 응답으로 기록(인계 없음)
 * - 몸이 아파요 등 5가지 상태: 백엔드에 일반 상태 기록 API가 없으므로
 *   "도움을 요청할까요?" 확인 단계를 거쳐 동의한 경우에만 need_help로 전달한다.
 * - 긴급 도움 요청: 확인 단계 후 help_request로 전달한다.
 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;

  const DUPLICATE_WINDOW_MS = 10000;

  const CONNECTION_HELP = {
    offline: "슬리퍼 연결이 끊겼어요. 슬리퍼가 잘 연결되어 있는지 확인해 주세요.",
    stale: "슬리퍼 신호가 잠시 멈췄어요. 잠시만 기다려 주세요.",
    no_data: "슬리퍼 신호를 기다리고 있어요.",
  };

  const HOLD_HELP = {
    connection_not_connected: "슬리퍼 연결이 끊겼어요. 슬리퍼가 잘 연결되어 있는지 확인해 주세요.",
    measurement_stopped: "측정이 잠시 멈췄어요.",
    wear_not_confirmed: "슬리퍼를 신고 계신지 확인해 주세요.",
    wear_not_worn: "슬리퍼를 신고 계신지 확인해 주세요.",
    calibration_required: "슬리퍼 연결을 확인해 주세요.",
    sensor_missing: "한쪽 슬리퍼 신호를 기다리고 있어요.",
    insufficient_window: "움직임을 확인하고 있어요.",
    sensor_sync_mismatch: "슬리퍼 신호를 맞추고 있어요.",
    model_disagreement: "움직임을 조금 더 지켜보고 있어요.",
    model_rule_conflict: "움직임을 조금 더 지켜보고 있어요.",
    low_confidence: "움직임을 조금 더 지켜보고 있어요.",
  };

  function dateLabel(dateStr) {
    if (!dateStr) return "";
    const d = new Date(`${dateStr}T00:00:00+09:00`);
    if (Number.isNaN(d.getTime())) return dateStr;
    return d.toLocaleDateString("ko-KR", { month: "long", day: "numeric", weekday: "long" });
  }

  function greetingFor(account) {
    const name = (account.display_name || "어르신").replace(/\s*\(가상\)\s*/, "");
    return name.replace(/^어르신\s*/, "어르신 ");
  }

  function checkinActive(overview) {
    const c = overview && overview.case;
    return !!c && ["guardian_pending", "guardian_responded", "social_worker_confirmed"].includes(c.status);
  }

  /* 하단 확인 시트: 실수로 확인을 누르지 않도록 취소 버튼에 기본 포커스를 둔다. */
  function openSheet(opts) {
    return new Promise((resolve) => {
      const rootEl = document.getElementById("modal-root");
      const tone = opts.tone || "primary";
      const confirmCls = tone === "danger" ? "btn-danger" : tone === "warn" ? "btn-help-solid" : "btn-primary";
      rootEl.innerHTML = `
        <div class="sheet-backdrop" data-sheet-close>
          <div class="sheet-card" role="dialog" aria-modal="true" aria-labelledby="sheet-title">
            <span class="sheet-ico tone-${tone}">${HY.icon(opts.icon || "help", 30)}</span>
            <h2 class="sheet-title" id="sheet-title">${esc(opts.title)}</h2>
            <p class="sheet-body">${opts.body || ""}</p>
            ${opts.note ? `<p class="sheet-note">${HY.icon("info", 15)}<span>${esc(opts.note)}</span></p>` : ""}
            <div class="sheet-actions">
              <button type="button" class="btn ${confirmCls} btn-xl btn-block" data-sheet-confirm>${esc(opts.confirmLabel || "확인")}</button>
              <button type="button" class="btn btn-ghost btn-xl btn-block" data-sheet-cancel>${esc(opts.cancelLabel || "취소")}</button>
            </div>
          </div>
        </div>`;
      const close = (result) => {
        rootEl.innerHTML = "";
        document.removeEventListener("keydown", onKey);
        resolve(result);
      };
      const onKey = (ev) => {
        if (ev.key === "Escape") close(false);
      };
      document.addEventListener("keydown", onKey);
      rootEl.querySelector("[data-sheet-confirm]").addEventListener("click", () => close(true));
      rootEl.querySelector("[data-sheet-cancel]").addEventListener("click", () => close(false));
      rootEl.querySelector("[data-sheet-close]").addEventListener("click", (ev) => {
        if (ev.target === ev.currentTarget) close(false);
      });
      rootEl.querySelector("[data-sheet-cancel]").focus();
    });
  }

  HY.views.elder = {
    async mount(root) {
      const account = HY.state.account;
      let overview = null;
      let rtData = HY.state.rt && HY.state.rt.role === "elder" ? HY.state.rt : null;
      let fallEvent = rtData ? rtData.fall_event : null;
      let lastFallStatus = fallEvent ? fallEvent.status : null;
      let destroyed = false;
      let sending = false;
      let lastSent = null; // {key, at}
      let confirmation = null;

      root.innerHTML = `
        <div class="app-shell elder-app">
          <header class="app-top">
            <div class="app-brand"><span class="logo-mark xs">${HY.icon("logo", 20)}</span><span class="app-brand-name">효자신</span></div>
            <div class="app-top-right">
              <span class="badge badge-demo">가상 시연</span>
              <button type="button" class="icon-btn ghost" data-action="logout" aria-label="로그아웃">${HY.icon("logout", 19)}</button>
            </div>
          </header>
          <main class="elder-main">
            <div id="elder-priority"></div>
            <section class="elder-greeting" id="elder-greeting">
              <h1>안녕하세요, <strong>${esc(greetingFor(account))}님</strong></h1>
              <p class="elder-date" id="elder-date"></p>
            </section>
            <section class="elder-steps-card" aria-label="오늘 걸음 수">
              <div class="steps-head">
                <span class="steps-title">오늘 걸음 수</span>
                <span class="live-pill" id="elder-live-pill" hidden></span>
              </div>
              <div class="steps-big" id="elder-steps-big"></div>
              <div id="elder-steps-compare"></div>
              <div id="elder-connect-note"></div>
            </section>
            <section class="elder-ask">
              <div class="ask-head">
                <h2>지금 어떠세요?</h2>
                <p class="ask-sub" id="elder-last-response"></p>
              </div>
              <div id="elder-feedback" class="elder-feedback" role="status" aria-live="polite"></div>
              <div class="status-grid" id="elder-status-grid" role="group" aria-label="오늘 상태 선택"></div>
            </section>
          </main>
          <div class="elder-bottom">
            <button type="button" class="btn btn-emergency btn-block" id="elder-emergency">${HY.icon("siren", 22)}긴급 도움 요청</button>
            <p class="emergency-note">119 신고가 아니에요 · 아주 급하면 119에 전화하세요</p>
          </div>
        </div>`;

      root.querySelector('[data-action="logout"]').addEventListener("click", () => HY.logout());

      /* ------------------------------------------------------ confirmation */
      function confirmationFor(responseType, message, at, duplicate) {
        const time = new Date(at).toISOString();
        if (responseType === "ok") {
          return { tone: "ok", icon: "checkCircle", badge: "전달 완료", title: "괜찮다고 알려주셨어요", detail: "보호자와 복지사에게 오늘 상태가 전달됐어요.", time };
        }
        if (responseType === "help_request") {
          return { tone: "danger", icon: "siren", badge: "전달 완료", title: "긴급 도움 요청을 전달했어요", detail: "담당 복지사에게 바로 전달됐어요. 확인하면 연락드려요.", time, sub: duplicate ? "방금 전달한 요청" : "" };
        }
        return { tone: "warn", icon: "send", badge: "전달 완료", title: "도움 요청을 전달했어요", detail: `담당 복지사에게 ‘${message || "도움이 필요해요"}’ 상태를 전달했어요. 확인하면 연락드려요.`, time, sub: duplicate ? "방금 전달한 요청" : "" };
      }

      function renderConfirmation() {
        const box = root.querySelector("#elder-feedback");
        if (!box) return;
        if (!confirmation) {
          box.className = "elder-feedback";
          box.innerHTML = "";
          return;
        }
        const c = confirmation;
        box.className = `elder-feedback show ${c.tone}`;
        box.innerHTML = `
          <div class="delivery-card ${c.tone}">
            <span class="delivery-ico">${HY.icon(c.icon || "info", 24)}</span>
            <div class="delivery-text">
              <div class="delivery-head"><strong>${esc(c.title)}</strong>${c.badge ? `<span class="delivery-badge">${esc(c.badge)}</span>` : ""}</div>
              <p>${esc(c.detail)}</p>
              <span class="delivery-time">${HY.icon("clock", 12)}${esc(HY.fmtHM(c.time))}${c.sub ? ` · ${esc(c.sub)}` : ""}</span>
            </div>
            <button type="button" class="delivery-close" data-dismiss-confirmation aria-label="확인 닫기">${HY.icon("x", 16)}</button>
          </div>`;
        const btn = box.querySelector("[data-dismiss-confirmation]");
        if (btn) btn.addEventListener("click", () => { confirmation = null; renderConfirmation(); });
        try {
          box.scrollIntoView({ behavior: "smooth", block: "nearest" });
        } catch (e) {
          /* ignore */
        }
      }

      function showConfirmation(c) {
        confirmation = c;
        renderConfirmation();
      }

      function setButtonsDisabled(disabled) {
        HY.qsa("[data-status-key], [data-checkin-response], [data-fall-response], #elder-emergency", root).forEach((b) => {
          b.disabled = disabled;
        });
      }

      function initLastSent() {
        const last = overview && overview.my_responses && overview.my_responses[0];
        if (!last) return;
        const t = new Date(last.created_at).getTime();
        if (Number.isNaN(t) || Date.now() - t >= DUPLICATE_WINDOW_MS) return;
        let key;
        if (last.response_type === "ok") key = "ok";
        else if (last.response_type === "help_request") key = "help_request:긴급 도움 요청";
        else key = `need_help:${last.message || ""}`;
        lastSent = { key, at: t };
      }

      /* ------------------------------------------------------ priority area */
      function renderPriority() {
        const box = root.querySelector("#elder-priority");
        const greeting = root.querySelector("#elder-greeting");
        if (!box) return;
        const ev = fallEvent;
        const demo = `<div class="demo-strip">${HY.icon("info", 14)}<span>가상 낙상 의심 시연 · 실제 낙상 감지가 아니에요</span></div>`;
        if (ev && ev.status !== "normal") {
          if (greeting) greeting.hidden = true;
          if (ev.status === "awaiting_elder_check") {
            const remain = ev.remaining_response_seconds !== null && ev.remaining_response_seconds !== undefined ? Math.max(0, Math.ceil(ev.remaining_response_seconds)) : null;
            box.innerHTML = `
              <section class="urgent-card" role="alertdialog" aria-label="가상 낙상 의심 안부 확인">
                ${demo}
                <div class="urgent-head">
                  <span class="urgent-ico">${HY.icon("siren", 28)}</span>
                  <div>
                    <h2>괜찮으신가요?</h2>
                    <p>넘어지신 것 같아 확인하고 있어요.<br />괜찮으시면 아래 버튼을 눌러 주세요.</p>
                  </div>
                </div>
                ${remain !== null ? `<div class="urgent-timer"><span>남은 시간</span><strong>${remain}초</strong></div>` : ""}
                <div class="urgent-actions">
                  <button type="button" class="btn btn-ok btn-xl" data-fall-response="ok">${HY.icon("checkCircle", 24)}네, 괜찮아요</button>
                  <button type="button" class="btn btn-help btn-xl" data-fall-response="need_help">${HY.icon("help", 24)}도움이 필요해요</button>
                </div>
              </section>`;
            HY.qsa("[data-fall-response]", box).forEach((btn) => {
              btn.addEventListener("click", async () => {
                if (sending) return;
                sending = true;
                setButtonsDisabled(true);
                await HY.withBusy(btn, async () => {
                  try {
                    const res = await HY.api(`/api/fall-events/${encodeURIComponent(ev.event_id)}/elder-response`, {
                      method: "POST",
                      body: { response_type: btn.dataset.fallResponse, message: "" },
                    });
                    fallEvent = res;
                    lastFallStatus = res.status;
                    HY.toast(btn.dataset.fallResponse === "ok" ? "괜찮다고 알려주셨어요." : "도움 요청을 담당 복지사에게 전달했어요.", "success");
                    renderPriority();
                  } catch (err) {
                    HY.toast(err.message, "error");
                  } finally {
                    sending = false;
                    setButtonsDisabled(false);
                  }
                });
              });
            });
            return;
          }
          let title = ev.status_label || "안부 확인 진행 중";
          let body = "담당 복지사가 확인하고 있어요.";
          let tone = "info";
          if (ev.status === "elder_ok") {
            title = "괜찮다고 알려주셨어요";
            body = "다치신 곳은 없으신지 한 번 더 살펴봐 주세요.";
            tone = "ok";
          } else if (ev.status === "elder_help_requested" || ev.status === "handed_to_social_worker") {
            title = "도움 요청을 전달했어요";
            body = "담당 복지사가 곧 연락드려요.";
            tone = "warn";
          } else if (ev.status === "awaiting_guardian_check") {
            title = "보호자에게 확인을 요청했어요";
            body = "잠시만 기다려 주세요.";
            tone = "warn";
          } else if (ev.status === "social_worker_acknowledged") {
            title = "담당 복지사가 확인했어요";
            body = "곧 연락드려요.";
            tone = "info";
          } else if (ev.status === "completed") {
            title = "안부 확인이 끝났어요";
            body = HY.FALL_RESOLUTION_LABELS[ev.resolution] || "처리가 완료되었어요.";
            tone = "ok";
          }
          box.innerHTML = `
            <section class="priority-card tone-${tone}">
              ${demo}
              <div class="priority-card-head">
                <span class="priority-ico">${HY.icon(tone === "ok" ? "checkCircle" : tone === "warn" ? "alert" : "info", 24)}</span>
                <div><h2>${esc(title)}</h2><p>${esc(body)}</p></div>
              </div>
              ${HY.stepsHTML(HY.fallStepStates(ev), "steps-compact")}
            </section>`;
          return;
        }
        // 안부 확인 요청 카드
        if (checkinActive(overview)) {
          if (greeting) greeting.hidden = true;
          const q = overview.check_in_question || "오늘 식사나 외출에 불편함이 있으셨나요?";
          box.innerHTML = `
            <section class="checkin-card" aria-label="안부 확인 요청">
              <div class="checkin-card-head">
                <span class="checkin-badge">${HY.icon("heart", 14)}안부 확인 요청</span>
              </div>
              <h2>${esc(q)}</h2>
              <div class="checkin-card-actions">
                <button type="button" class="btn btn-ok btn-lg" data-checkin-response="ok">${HY.icon("smile", 22)}네, 괜찮아요</button>
                <button type="button" class="btn btn-help btn-lg" data-checkin-response="need_help">${HY.icon("help", 22)}도움이 필요해요</button>
              </div>
            </section>`;
          HY.qsa("[data-checkin-response]", box).forEach((btn) => {
            btn.addEventListener("click", () => handleCheckinClick(btn.dataset.checkinResponse));
          });
          return;
        }
        if (greeting) greeting.hidden = false;
        box.innerHTML = "";
      }

      /* ------------------------------------------------------------- steps */
      function renderSteps() {
        const today = (overview && overview.today) || {};
        const dateEl = root.querySelector("#elder-date");
        if (dateEl) dateEl.textContent = dateLabel(today.date);
        const big = root.querySelector("#elder-steps-big");
        const compare = root.querySelector("#elder-steps-compare");
        const hasSteps = today.steps !== null && today.steps !== undefined;
        if (big) {
          big.innerHTML = hasSteps ? `<strong>${HY.fmtInt(today.steps)}</strong><span>걸음</span>` : `<strong class="empty">측정 안 됨</strong>`;
        }
        if (compare) {
          if (hasSteps && today.m !== null && today.m !== undefined) {
            const m = Number(today.m);
            const s = Number(today.steps);
            const maxV = Math.max(m, s, 1);
            const pct = Math.max(3, (s / maxV) * 100);
            const usualPos = Math.min(100, (m / maxV) * 100);
            const diff = Number(today.decrease_rate_pct);
            let text;
            if (diff > 3) text = `평소 ${HY.fmtInt(m)}걸음보다 <strong>${Math.abs(diff).toFixed(0)}% 적어요</strong>`;
            else if (diff < -3) text = `평소 ${HY.fmtInt(m)}걸음보다 <strong>${Math.abs(diff).toFixed(0)}% 많아요</strong>`;
            else text = `평소 ${HY.fmtInt(m)}걸음과 <strong>비슷해요</strong>`;
            compare.innerHTML = `
              <div class="steps-bar" role="img" aria-label="오늘 걸음 수와 평소 걸음 수 비교">
                <div class="steps-bar-track"><div class="steps-bar-fill" style="width:${pct.toFixed(1)}%"></div><i class="steps-bar-mark" style="left:${usualPos.toFixed(1)}%"></i></div>
              </div>
              <p class="steps-compare-text">${text}</p>`;
          } else if (hasSteps) {
            compare.innerHTML = `<p class="steps-compare-text">오늘 <strong>${HY.fmtInt(today.steps)}걸음</strong> 걸으셨어요</p>`;
          } else {
            compare.innerHTML = `<p class="steps-compare-text muted">오늘은 아직 걸음 기록이 없어요</p>`;
          }
        }
        renderLive();
      }

      function renderLive() {
        const pill = root.querySelector("#elder-live-pill");
        const note = root.querySelector("#elder-connect-note");
        if (!pill || !note) return;
        const rt = rtData ? rtData.realtime : null;
        if (!rt) {
          pill.hidden = true;
          note.innerHTML = "";
          return;
        }
        const display = rt.display || {};
        const connected = rt.connection_status === "connected";
        if (connected && (display.state === "walking" || display.state === "standing")) {
          const extra = rt.source === "simul_public_replay" ? " · 공개 데이터" : "";
          pill.hidden = false;
          pill.innerHTML = `<i class="live-dot"></i>${esc(display.label || "")}${esc(extra)}`;
          note.innerHTML = "";
          return;
        }
        pill.hidden = true;
        let msg = "";
        if (rt.connection_status === "offline" || rt.connection_status === "stale" || rt.connection_status === "no_data") {
          msg = CONNECTION_HELP[rt.connection_status] || "";
        } else if (display.hold_reason) {
          msg = HOLD_HELP[display.hold_reason] || "";
        }
        note.innerHTML = msg ? `<p class="connect-note">${HY.icon("alert", 16)}<span>${esc(msg)}</span></p>` : "";
      }

      /* ------------------------------------------------------ status grid */
      function renderStatusGrid() {
        const grid = root.querySelector("#elder-status-grid");
        if (!grid) return;
        grid.innerHTML = HY.ELDER_STATUS_OPTIONS.map(
          (o) => `<button type="button" class="status-btn status-${o.tone}" data-status-key="${o.key}">
            <span class="status-ico">${HY.icon(o.icon, 34)}</span>
            <span class="status-label">${esc(o.label)}</span>
          </button>`
        ).join("");
        HY.qsa("[data-status-key]", grid).forEach((btn) => {
          btn.addEventListener("click", () => {
            const opt = HY.ELDER_STATUS_OPTIONS.find((o) => o.key === btn.dataset.statusKey);
            if (opt) handleStatusClick(opt);
          });
        });
        renderLastResponse();
      }

      function renderLastResponse() {
        const el = root.querySelector("#elder-last-response");
        if (!el) return;
        const last = overview && overview.my_responses && overview.my_responses[0];
        if (!last) {
          el.textContent = "버튼을 눌러 오늘 상태를 알려주세요";
          return;
        }
        let label;
        if (last.response_type === "ok") label = "괜찮아요";
        else if (last.response_type === "help_request") label = "긴급 도움 요청 전달됨";
        else label = `${last.message || "도움이 필요해요"} · 복지사 전달됨`;
        el.textContent = `최근 알림 · ${HY.fmtHM(last.created_at)} ${label}`;
      }

      /* -------------------------------------------------------- interactions */
      async function handleStatusClick(opt) {
        if (sending) return;
        // 괜찮아요는 인계 없는 기록이므로 바로 전달한다.
        if (opt.response_type === "ok") {
          await sendResponse({ responseType: "ok", message: "", key: "ok" });
          return;
        }
        // 일반 상태(몸이 아파요 등)는 바로 인계하지 않고 도움 요청 여부를 먼저 확인한다.
        const confirmed = await openSheet({
          tone: "warn",
          icon: opt.icon,
          title: `‘${opt.label}’ 상태를 선택하셨어요`,
          body: `<strong>담당 복지사에게 도움을 요청할까요?</strong><br />요청하면 담당 복지사에게 바로 전달돼요.`,
          note: "취소하면 아무것도 전달되지 않아요.",
          confirmLabel: "도움 요청하기",
          cancelLabel: "취소",
        });
        if (!confirmed) {
          showConfirmation({ tone: "neutral", icon: "info", title: "요청을 보내지 않았어요", detail: `‘${opt.label}’ 상태는 아직 전달되지 않았어요. 필요할 때 다시 선택해 주세요.`, time: new Date().toISOString() });
          return;
        }
        await sendResponse({ responseType: "need_help", message: opt.message, key: `need_help:${opt.message}` });
      }

      async function handleCheckinClick(responseType) {
        if (sending) return;
        if (responseType === "ok") {
          await sendResponse({ responseType: "ok", message: "", key: "ok" });
          return;
        }
        const confirmed = await openSheet({
          tone: "warn",
          icon: "help",
          title: "도움을 요청할까요?",
          body: `<strong>담당 복지사에게 도움이 필요하다고 전달할까요?</strong>`,
          note: "취소하면 아무것도 전달되지 않아요.",
          confirmLabel: "도움 요청하기",
          cancelLabel: "취소",
        });
        if (!confirmed) {
          showConfirmation({ tone: "neutral", icon: "info", title: "요청을 보내지 않았어요", detail: "도움 요청이 전달되지 않았어요. 필요할 때 다시 선택해 주세요.", time: new Date().toISOString() });
          return;
        }
        await sendResponse({ responseType: "need_help", message: "도움이 필요해요", key: "need_help:도움이 필요해요" });
      }

      async function handleEmergencyClick() {
        if (sending) return;
        const confirmed = await openSheet({
          tone: "danger",
          icon: "siren",
          title: "긴급 도움을 요청할까요?",
          body: `<strong>담당 복지사에게 바로 전달돼요.</strong><br />실수로 누르셨다면 취소를 눌러 주세요.`,
          note: "119 신고가 아니에요. 아주 급하면 119에 전화해 주세요.",
          confirmLabel: "네, 도와주세요",
          cancelLabel: "취소",
        });
        if (!confirmed) {
          showConfirmation({ tone: "neutral", icon: "info", title: "긴급 도움 요청을 보내지 않았어요", detail: "취소하셨어요. 도움이 필요할 때 다시 눌러 주세요.", time: new Date().toISOString() });
          return;
        }
        await sendResponse({ responseType: "help_request", message: "긴급 도움 요청", key: "help_request:긴급 도움 요청" });
      }

      async function sendResponse(opts) {
        if (sending) return;
        // 같은 요청을 10초 안에 다시 보내면 중복 전송하지 않고 기존 전달 완료를 보여 준다.
        if (lastSent && lastSent.key === opts.key && Date.now() - lastSent.at < DUPLICATE_WINDOW_MS) {
          showConfirmation(confirmationFor(opts.responseType, opts.message, lastSent.at, true));
          HY.toast("방금 전달했어요. 담당 복지사가 확인 중이에요.", "info");
          return;
        }
        sending = true;
        setButtonsDisabled(true);
        try {
          if (opts.responseType === "ok") {
            await HY.api("/api/elder/respond", { method: "POST", body: { response_type: "ok", message: "" } });
          } else if (opts.responseType === "help_request") {
            await HY.api("/api/elder/help-request", { method: "POST", body: { message: opts.message || "긴급 도움 요청" } });
          } else {
            await HY.api("/api/elder/respond", { method: "POST", body: { response_type: "need_help", message: opts.message || "" } });
          }
          lastSent = { key: opts.key, at: Date.now() };
          // 전달 결과는 화면 안의 전달 완료 카드로 보여 주고, 하단 버튼을 가리는 토스트는 띄우지 않는다.
          showConfirmation(confirmationFor(opts.responseType, opts.message, lastSent.at, false));
          await refreshOverview();
        } catch (err) {
          HY.toast(err.message, "error");
        } finally {
          sending = false;
          setButtonsDisabled(false);
        }
      }

      async function refreshOverview() {
        try {
          overview = await HY.api("/api/elder/overview");
          if (destroyed) return;
          renderPriority();
          renderSteps();
          renderStatusGrid();
          renderLastResponse();
        } catch (err) {
          if (err.status !== 401) HY.toast(err.message, "error");
        }
      }

      root.querySelector("#elder-emergency").addEventListener("click", handleEmergencyClick);

      /* ------------------------------------------------------------- realtime */
      const onRealtime = (data) => {
        if (destroyed || !data) return;
        rtData = data;
        const nextFall = data.fall_event || null;
        const nextStatus = nextFall ? nextFall.status : null;
        fallEvent = nextFall;
        if (nextStatus !== lastFallStatus) {
          lastFallStatus = nextStatus;
          if (nextStatus === "awaiting_elder_check") HY.toast("괜찮으신지 확인해 주세요.", "warn");
          refreshOverview();
        }
        renderPriority();
        renderLive();
      };

      try {
        overview = await HY.api("/api/elder/overview");
      } catch (err) {
        root.innerHTML = `<div class="fatal-screen"><h1>화면을 불러오지 못했어요</h1><p>${esc(err.message)}</p><button class="btn btn-primary" onclick="location.reload()">다시 시도</button></div>`;
        return { onRealtime() {}, destroy() {} };
      }
      if (destroyed) return { onRealtime() {}, destroy() {} };
      initLastSent();
      renderPriority();
      renderSteps();
      renderStatusGrid();
      renderConfirmation();
      if (rtData) onRealtime(rtData);

      return {
        onRealtime,
        destroy() {
          destroyed = true;
        },
      };
    },
  };
})();

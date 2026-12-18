/* 효자신 — 보호자 화면 (모바일 앱 · 최대 480px 중앙 정렬) */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;

  function statusTone(s) {
    if (!s) return "muted";
    if (s.collection_state === "missing" || s.collection_state === "insufficient") return "warn";
    if (s.device_check) return "warn";
    if (s.activity_signal) return "warn";
    if (s.activity_status === "평소 범위") return "ok";
    return "info";
  }

  function statusDetail(s) {
    if (!s) return "";
    if (s.collection_state === "missing") {
      return s.missing_streak >= 2 ? `${s.missing_streak}일째 슬리퍼 기록이 없어요.` : "오늘 슬리퍼 기록이 없어요.";
    }
    if (s.collection_state === "insufficient") return "오늘 측정이 충분하지 않아요.";
    if (s.device_check) return "슬리퍼 기록이 며칠째 없어 확인이 필요해요.";
    if (s.activity_signal) {
      const rate = s.decrease_rate_pct;
      if (rate !== null && rate !== undefined && Number(rate) > 0) return `평소 ${HY.fmtInt(s.baseline_m)}걸음보다 ${Number(rate).toFixed(0)}% 적게 걸으셨어요.`;
      return "평소보다 활동이 줄었어요.";
    }
    if (s.activity_status === "평소 범위") return "오늘도 평소처럼 잘 걷고 계세요.";
    if (s.activity_status === "형성 중") return "평소 활동량을 알아가는 중이에요.";
    return "";
  }

  function caseHeadline(c) {
    if (!c) return { title: "확인이 필요한 건이 없어요", sub: "평소처럼 지켜보고 있어요.", tone: "ok" };
    const map = {
      guardian_pending: { title: "보호자님의 답변을 기다리고 있어요", sub: "아래 안부 확인 요청에 답해 주세요.", tone: "warn" },
      guardian_responded: { title: "담당 복지사에게 전달됐어요", sub: "복지사님이 확인할 예정이에요.", tone: "info" },
      social_worker_confirmed: { title: "담당 복지사가 확인 중이에요", sub: "확인이 끝나면 이곳에서 알려드려요.", tone: "info" },
      consult_saved: { title: "상담이 저장됐어요", sub: "재연락 일정을 준비하고 있어요.", tone: "info" },
      recontact_planned: { title: "재연락 일정이 잡혔어요", sub: "담당 복지사가 예정된 날짜에 연락드려요.", tone: "ok" },
      participation_withdrawn: { title: "참여가 종료됐어요", sub: "더 이상 연락이나 공유가 진행되지 않아요.", tone: "muted" },
    };
    return map[c.status] || { title: c.status_label || "진행 중이에요", sub: "", tone: "info" };
  }

  HY.views.guardian = {
    async mount(root) {
      const account = HY.state.account;
      let summary = null;
      let rtData = HY.state.rt && HY.state.rt.role === "guardian" ? HY.state.rt : null;
      let fallEvent = rtData ? rtData.fall_event : null;
      let lastFallStatus = fallEvent ? fallEvent.status : null;
      let destroyed = false;
      let busy = false;
      let selectedResponse = null;
      let draftMessage = "";

      root.innerHTML = `
        <div class="app-shell guardian-app">
          <header class="app-top">
            <div class="app-brand"><span class="logo-mark xs">${HY.icon("logo", 20)}</span><span class="app-brand-name">효자신</span></div>
            <div class="app-top-right">
              <span class="badge badge-demo">가상 시연</span>
              <button type="button" class="icon-btn ghost" data-action="logout" aria-label="로그아웃">${HY.icon("logout", 19)}</button>
            </div>
          </header>
          <main class="guardian-main">
            <div id="guardian-priority"></div>
            <section class="profile-card" id="guardian-profile"></section>
            <section class="guardian-status" id="guardian-status"></section>
            <section class="g-card activity-card" id="guardian-activity"></section>
            <section class="g-card progress-card" id="guardian-progress"></section>
          </main>
          <footer class="app-foot">가상 시연 화면 · 실제 연락이나 푸시는 보내지 않아요</footer>
        </div>`;

      root.querySelector('[data-action="logout"]').addEventListener("click", () => HY.logout());

      /* ------------------------------------------------------ priority area */
      function renderPriority() {
        const box = root.querySelector("#guardian-priority");
        if (!box) return;
        const ev = fallEvent;
        const demo = `<div class="demo-strip">${HY.icon("info", 14)}<span>가상 낙상 의심 시연 · 실제 낙상 감지가 아니에요</span></div>`;
        if (ev && ev.status !== "normal") {
          if (ev.status === "awaiting_guardian_check") {
            const remain = ev.remaining_response_seconds !== null && ev.remaining_response_seconds !== undefined ? Math.max(0, Math.ceil(ev.remaining_response_seconds)) : null;
            box.innerHTML = `
              <section class="urgent-card" role="alertdialog" aria-label="가상 낙상 의심 보호자 확인">
                ${demo}
                <div class="urgent-head">
                  <span class="urgent-ico">${HY.icon("siren", 28)}</span>
                  <div>
                    <h2>어르신의 안부 확인이 필요해요</h2>
                    <p>어르신이 응답하지 않아 보호자님께 확인을 요청드려요.</p>
                  </div>
                </div>
                ${remain !== null ? `<div class="urgent-timer"><span>남은 시간</span><strong>${remain}초</strong></div>` : ""}
                <label class="sr-only" for="guardian-fall-msg">복지사님께 전할 말 (선택)</label>
                <input id="guardian-fall-msg" class="input" type="text" maxlength="200" placeholder="복지사님께 전할 말 (선택)" autocomplete="off" />
                <div class="urgent-actions col">
                  <button type="button" class="btn btn-ok btn-lg" data-fall-response="ok">${HY.icon("checkCircle", 20)}괜찮아요</button>
                  <button type="button" class="btn btn-help btn-lg" data-fall-response="request_review">${HY.icon("phone", 20)}걱정돼요 · 복지사 확인 요청</button>
                  <button type="button" class="btn btn-ghost btn-lg" data-fall-response="need_help">${HY.icon("help", 20)}도움이 필요해요</button>
                </div>
              </section>`;
            HY.qsa("[data-fall-response]", box).forEach((btn) => {
              btn.addEventListener("click", async () => {
                if (busy) return;
                busy = true;
                const msgEl = box.querySelector("#guardian-fall-msg");
                const message = msgEl ? msgEl.value.trim() : "";
                await HY.withBusy(btn, async () => {
                  try {
                    const res = await HY.api(`/api/fall-events/${encodeURIComponent(ev.event_id)}/guardian-response`, {
                      method: "POST",
                      body: { response_type: btn.dataset.fallResponse, message },
                    });
                    fallEvent = res;
                    lastFallStatus = res.status;
                    HY.toast(btn.dataset.fallResponse === "ok" ? "괜찮다고 확인해 주셨어요." : "담당 복지사에게 확인을 요청했어요.", "success");
                    renderPriority();
                  } catch (err) {
                    HY.toast(err.message, "error");
                  } finally {
                    busy = false;
                  }
                });
              });
            });
            return;
          }
          let title = ev.status_label || "안부 확인 진행 중";
          let body = "담당 복지사가 확인하고 있어요.";
          let tone = "info";
          if (ev.status === "awaiting_elder_check") {
            title = "어르신께 안부를 여쭙고 있어요";
            body = "어르신이 응답하지 않으면 보호자님께 확인을 요청드려요.";
          } else if (ev.status === "elder_ok") {
            title = "어르신이 괜찮다고 응답하셨어요";
            body = "보호자 확인 없이 본인 응답으로 마무리됐어요.";
            tone = "ok";
          } else if (ev.status === "elder_help_requested" || ev.status === "handed_to_social_worker") {
            title = "담당 복지사에게 전달했어요";
            body = ev.handoff_reason === "elder_help_request" ? "어르신이 도움을 요청해 보호자 확인 없이 바로 전달됐어요." : HY.FALL_HANDOFF_LABELS[ev.handoff_reason] || "담당 복지사가 확인할 예정이에요.";
            tone = "warn";
          } else if (ev.status === "social_worker_acknowledged") {
            title = "담당 복지사가 접수했어요";
            body = "곧 어르신께 연락드릴 예정이에요.";
          } else if (ev.status === "completed") {
            title = "안부 확인이 끝났어요";
            body = HY.FALL_RESOLUTION_LABELS[ev.resolution] || "처리가 완료됐어요.";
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
        if (summary && summary.case && summary.case.status === "guardian_pending" && !(summary.my_responses || []).length) {
          const s = summary.summary || {};
          const options = [
            { key: "ok", title: "괜찮아요", desc: "평소와 비슷해요", icon: "smile", cls: "ok" },
            { key: "request_review", title: "걱정돼요", desc: "복지사 확인을 요청해요", icon: "phone", cls: "warn" },
          ];
          box.innerHTML = `
            <section class="checkin-card request-card" aria-label="안부 확인 요청">
              <div class="checkin-card-head"><span class="checkin-badge">${HY.icon("heart", 14)}안부 확인 요청</span></div>
              <h2>${esc(s.guardian_check_in || "오늘 어르신의 상태가 평소와 다른 점이 있으셨나요?")}</h2>
              <div class="choice-row" role="radiogroup" aria-label="안부 응답 선택">
                ${options
                  .map(
                    (o) => `<button type="button" class="choice-btn ${o.cls} ${selectedResponse === o.key ? "selected" : ""}" data-choice="${o.key}" role="radio" aria-checked="${selectedResponse === o.key}">
                      <span class="choice-btn-ico">${HY.icon(o.icon, 24)}</span>
                      <strong>${esc(o.title)}</strong>
                      <span>${esc(o.desc)}</span>
                    </button>`
                  )
                  .join("")}
              </div>
              <label class="sr-only" for="guardian-checkin-msg">복지사님께 전할 말 (선택)</label>
              <textarea id="guardian-checkin-msg" class="input textarea" rows="2" maxlength="500" placeholder="복지사님께 전할 말 (선택)">${esc(draftMessage)}</textarea>
              <button type="button" class="btn btn-primary btn-block btn-lg" id="guardian-checkin-submit">${HY.icon("send", 18)}응답 보내기</button>
              <button type="button" class="link-btn center" id="guardian-decline">공유를 중단하고 싶어요</button>
            </section>`;
          const msgInput = box.querySelector("#guardian-checkin-msg");
          msgInput.addEventListener("input", () => {
            draftMessage = msgInput.value;
          });
          HY.qsa("[data-choice]", box).forEach((btn) => {
            btn.addEventListener("click", () => {
              selectedResponse = btn.dataset.choice;
              HY.qsa("[data-choice]", box).forEach((b) => {
                const on = b.dataset.choice === selectedResponse;
                b.classList.toggle("selected", on);
                b.setAttribute("aria-checked", on ? "true" : "false");
              });
            });
          });
          const submit = async (responseType, btn) => {
            const msgEl = box.querySelector("#guardian-checkin-msg");
            const message = msgEl ? msgEl.value.trim() : "";
            await HY.withBusy(btn, async () => {
              try {
                const res = await HY.api(`/api/cases/${encodeURIComponent(summary.case.id)}/guardian-response`, {
                  method: "POST",
                  body: { response_type: responseType, message },
                });
                if (res.duplicate) HY.toast("이미 같은 응답을 보냈어요.", "info");
                else HY.toast(responseType === "decline_sharing" ? "공유 중단을 요청했어요." : "응답을 보냈어요. 담당 복지사에게 전달됩니다.", "success");
                selectedResponse = null;
                draftMessage = "";
                if (responseType === "decline_sharing") {
                  // 공유 중단 뒤에는 요약 API가 403을 주므로 화면을 직접 갱신한다.
                  summary.case = Object.assign({}, summary.case, { status: res.case_status || "social_worker_confirmed", status_label: "복지사 확인 단계" });
                  summary.my_responses = [{ response_type: "decline_sharing", message, created_at: new Date().toISOString() }];
                  renderPriority();
                  renderProgress();
                  renderSharingStopped();
                } else {
                  await refreshSummary();
                }
              } catch (err) {
                HY.toast(err.message, "error");
                if (err.status !== 403) await refreshSummary();
              }
            });
          };
          box.querySelector("#guardian-checkin-submit").addEventListener("click", async (ev) => {
            if (!selectedResponse) {
              HY.toast("응답을 하나 골라 주세요.", "warn");
              return;
            }
            await submit(selectedResponse, ev.currentTarget);
          });
          box.querySelector("#guardian-decline").addEventListener("click", async (ev) => {
            const ok = await HY.confirm({
              title: "공유를 중단할까요?",
              body: "<p>공유를 중단하면 이 화면에서 어르신의 상태를 더 이상 볼 수 없어요.</p>",
              confirmLabel: "공유 중단",
              tone: "danger",
            });
            if (ok) await submit("decline_sharing", ev.currentTarget);
          });
          return;
        }
        box.innerHTML = "";
      }

      /* ------------------------------------------------------------ profile */
      function renderProfile() {
        const box = root.querySelector("#guardian-profile");
        if (!box || !summary) return;
        const p = summary.participant || {};
        const initial = p.id || (p.display_name || "?").slice(0, 1);
        box.innerHTML = `
          <span class="avatar avatar-lg avatar-guardian">${esc(initial)}</span>
          <div class="profile-text">
            <h1>${esc(p.display_name || "어르신")}</h1>
            <p>${esc(account.display_name || "보호자")}님이 연결된 어르신</p>
          </div>`;
      }

      /* --------------------------------------------------- status + activity */
      function renderStatus() {
        const box = root.querySelector("#guardian-status");
        if (!box || !summary) return;
        const s = summary.summary || {};
        const tone = statusTone(s);
        box.className = `guardian-status tone-${tone}`;
        box.innerHTML = `
          <p class="status-kicker">지금 안부 상태</p>
          <h2 class="status-big">${esc(HY.plainStatus(s))}</h2>
          <p class="status-sub">${esc(statusDetail(s))}</p>
          <p class="status-live" id="guardian-live" hidden></p>`;
        renderLive();
      }

      function renderLive() {
        const el = root.querySelector("#guardian-live");
        if (!el) return;
        const rt = rtData ? rtData.realtime : null;
        if (!rt) {
          el.hidden = true;
          return;
        }
        const display = rt.display || {};
        if (rt.connection_status === "connected" && (display.state === "walking" || display.state === "standing")) {
          const extra = rt.source === "simul_public_replay" ? " (공개 데이터)" : "";
          el.hidden = false;
          el.innerHTML = `<i class="live-dot"></i>${esc(display.label || "")}${esc(extra)}`;
        } else {
          el.hidden = true;
        }
      }

      function renderActivity() {
        const box = root.querySelector("#guardian-activity");
        if (!box || !summary) return;
        const s = summary.summary || {};
        const has = s.today_steps !== null && s.today_steps !== undefined;
        const m = s.baseline_m;
        const maxV = Math.max(has ? Number(s.today_steps) : 0, m ? Number(m) : 0, 1);
        const pct = has ? Math.max(3, (Number(s.today_steps) / maxV) * 100) : 0;
        const usualPos = m ? Math.min(100, (Number(m) / maxV) * 100) : 0;
        let delta = "오늘은 기록이 없어요";
        if (has && m) {
          const d = Number(s.decrease_rate_pct);
          if (d > 3) delta = `평소보다 ${Math.abs(d).toFixed(0)}% 적어요`;
          else if (d < -3) delta = `평소보다 ${Math.abs(d).toFixed(0)}% 많아요`;
          else delta = "평소와 비슷해요";
        }
        box.innerHTML = `
          <div class="g-card-head">
            <h3>평소 대비 활동 변화</h3>
            <span class="badge badge-soft">가상 일별</span>
          </div>
          <div class="activity-compare">
            <div class="activity-num"><span>오늘</span><strong>${has ? HY.fmtInt(s.today_steps) : "—"}<small>걸음</small></strong></div>
            <span class="activity-arrow">${HY.icon("arrowRight", 18)}</span>
            <div class="activity-num usual"><span>평소</span><strong>${m !== null && m !== undefined ? HY.fmtInt(m) : "—"}<small>걸음</small></strong></div>
          </div>
          <div class="steps-bar"><div class="steps-bar-track"><div class="steps-bar-fill ${has ? "" : "empty"}" style="width:${pct.toFixed(1)}%"></div><i class="steps-bar-mark" style="left:${usualPos.toFixed(1)}%"></i></div></div>
          <p class="activity-delta ${has && m && Number(s.decrease_rate_pct) > 3 ? "warn" : ""}">${esc(delta)}</p>
          <p class="last-record">${HY.icon("clock", 14)}마지막 활동 기록 · ${esc(HY.fmtDateFull(s.last_observation_date))}</p>`;
      }

      /* ----------------------------------------------------------- progress */
      function renderProgress() {
        const box = root.querySelector("#guardian-progress");
        if (!box || !summary) return;
        const c = summary.case;
        const myResponses = summary.my_responses || [];
        const mine = myResponses[0];
        if (!c) {
          box.innerHTML = `
            <div class="g-card-head"><h3>담당 복지사 전달 및 진행 상황</h3></div>
            <div class="progress-empty">
              <span class="progress-empty-ico">${HY.icon("shield", 22)}</span>
              <div><strong>확인이 필요한 건이 없어요</strong><p>활동 변화가 감지되면 이곳에서 진행 상황을 알려드려요.</p></div>
            </div>`;
          return;
        }
        const head = caseHeadline(c);
        const steps = HY.caseStepStates(c, null, myResponses);
        const guardianSkipped = steps.some((s) => s.key === "guardian" && s.state === "skipped");
        box.innerHTML = `
          <div class="g-card-head"><h3>담당 복지사 전달 및 진행 상황</h3>${HY.pill(c.cause_label || "확인", HY.caseTone(c.status))}</div>
          <div class="progress-headline tone-${head.tone}">
            <span class="progress-ico">${HY.icon(head.tone === "ok" ? "checkCircle" : head.tone === "warn" ? "clock" : "shield", 22)}</span>
            <div><strong>${esc(head.title)}</strong><p>${esc(head.sub)}</p></div>
          </div>
          ${HY.stepsHTML(steps, "steps-compact")}
          ${guardianSkipped ? `<p class="progress-note">${HY.icon("info", 14)}보호자 확인 없이 담당 복지사에게 전달됐어요.</p>` : ""}
          ${
            mine
              ? `<div class="my-response">
                  <span class="my-response-label">보낸 응답</span>
                  <strong>${esc(HY.GUARDIAN_RESPONSE_LABELS[mine.response_type] || mine.response_type)}</strong>
                  ${mine.message ? `<p>“${esc(mine.message)}”</p>` : ""}
                  <span class="my-response-time">${esc(HY.fmtDateTime(mine.created_at))}</span>
                </div>`
              : ""
          }`;
      }

      function renderSharingStopped() {
        const box = root.querySelector("#guardian-status");
        if (!box) return;
        box.className = "guardian-status tone-muted";
        box.innerHTML = `<p class="status-kicker">지금 안부 상태</p><h2 class="status-big">공유가 중단됐어요</h2><p class="status-sub">공유를 다시 시작하려면 담당 복지사에게 알려 주세요.</p>`;
      }

      async function refreshSummary() {
        try {
          summary = await HY.api("/api/guardian/summary");
          if (destroyed) return;
          renderPriority();
          renderProfile();
          renderStatus();
          renderActivity();
          renderProgress();
        } catch (err) {
          if (err.status === 403) {
            // 공유 중단·만료·철회 시 요약 API가 403을 준다. 오류 토스트 대신 중단 상태를 보여 준다.
            const box = root.querySelector("#guardian-priority");
            if (box) box.innerHTML = "";
            renderSharingStopped();
            return;
          }
          if (err.status !== 401) HY.toast(err.message, "error");
        }
      }

      const onRealtime = (data) => {
        if (destroyed || !data) return;
        rtData = data;
        const nextFall = data.fall_event || null;
        const nextStatus = nextFall ? nextFall.status : null;
        fallEvent = nextFall;
        if (nextStatus !== lastFallStatus) {
          lastFallStatus = nextStatus;
          if (nextStatus === "awaiting_guardian_check") HY.toast("어르신의 안부 확인이 필요해요.", "warn");
          refreshSummary();
        }
        renderPriority();
        renderLive();
        if (summary) {
          const rtCase = data.case || null;
          const myCase = summary.case || null;
          const rtStatus = rtCase ? rtCase.status : null;
          const myStatus = myCase ? myCase.status : null;
          const rtResp = data.my_response ? data.my_response.response_type : null;
          const myResp = (summary.my_responses || [])[0];
          const myRespType = myResp ? myResp.response_type : null;
          if (rtStatus !== myStatus || rtResp !== myRespType) refreshSummary();
        }
      };

      const onRealtimeError = (err) => {
        if (destroyed || !err) return;
        if (err.status === 403) {
          const box = root.querySelector("#guardian-priority");
          if (box) box.innerHTML = "";
          renderSharingStopped();
        }
      };

      try {
        summary = await HY.api("/api/guardian/summary");
      } catch (err) {
        root.innerHTML = `<div class="fatal-screen"><h1>화면을 불러오지 못했어요</h1><p>${esc(err.message)}</p><button class="btn btn-primary" onclick="location.reload()">다시 시도</button></div>`;
        return { onRealtime() {}, destroy() {} };
      }
      if (destroyed) return { onRealtime() {}, destroy() {} };
      renderPriority();
      renderProfile();
      renderStatus();
      renderActivity();
      renderProgress();
      if (rtData) onRealtime(rtData);

      return {
        onRealtime,
        onRealtimeError,
        destroy() {
          destroyed = true;
        },
      };
    },
  };
})();

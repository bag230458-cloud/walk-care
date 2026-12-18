/* 효자신 v3 연동 웹 — 실시간 낙상 의심 대응 공통 UI/헬퍼
 * - 서버 API가 제공하는 값만 표시한다. 응답 제한 시간·접수/연락 확인 서버 저장은 아직 API가 없어
 *   허위 성공으로 표시하지 않고 화면에서 명확히 구분한다.
 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;
  const icon = HY.icon;

  const STATUS = {
    awaiting_elder: { label: "어르신 본인 확인 대기", short: "본인 확인 대기", tone: "bad", step: 1 },
    awaiting_guardian: { label: "보호자 확인 대기", short: "보호자 확인 대기", tone: "warn", step: 2 },
    escalated: { label: "담당 복지사 인계 · 확인 필요", short: "복지사 확인 필요", tone: "bad", step: 3 },
    resolved: { label: "처리 완료", short: "처리 완료", tone: "ok", step: 4 },
  };
  const SOURCE = {
    slipper: { label: "슬리퍼 센서 수신", tone: "ok", icon: "radio", note: "실제 슬리퍼 수신 경로" },
    replay: { label: "가상 시연 · 재생 데이터", tone: "warn", icon: "play", note: "공개 데이터 재생 기반 시연" },
  };
  const SEQUENCE = {
    rapid_angular_change: "급격한 각속도 변화",
    bilateral_pressure_change: "양발 압력 급락",
    post_impact_motion_reduction: "낙상 후 움직임 감소",
  };
  const ELDER_RESPONSE = { ok: "괜찮아요", help: "도움이 필요해요" };
  const GUARDIAN_RESPONSE = { ok: "직접 확인함", help: "복지사 도움 요청", no_contact: "연락이 닿지 않음" };
  const ESCALATION = {
    elder_help: "어르신이 도움을 요청함",
    guardian_ok: "보호자가 직접 확인함",
    guardian_help: "보호자가 복지사 도움을 요청함",
    no_contact: "보호자와 연락이 닿지 않음",
    no_guardian: "연결된 보호자 없음",
    no_consent: "보호자 알림 동의 없음",
    needs_help: "도움이 필요함",
  };
  const NOTIF_KIND = {
    case_escalated: { label: "긴급", tone: "bad" },
    checkin_request: { label: "안부 확인", tone: "warn" },
    checkin_answer: { label: "안부 응답", tone: "ok" },
    checkin_no_answer: { label: "안부 무응답", tone: "warn" },
    checkin_late: { label: "안부 지연", tone: "warn" },
  };

  const SOUND_KEY = "hyojasin_fall_sound_v1";
  const SEEN_KEY = "hyojasin_fall_seen_v1";
  let audioCtx = null;

  function statusMeta(status) {
    return STATUS[status] || { label: status || "상태 미상", short: status || "상태 미상", tone: "muted", step: 0 };
  }
  function sourceMeta(source) {
    return SOURCE[source] || { label: source || "출처 미상", tone: "muted", icon: "info", note: "" };
  }
  function sourceBadge(event) {
    const meta = sourceMeta(event && event.source);
    return `<span class="badge fall-source-badge fall-source-${esc((event && event.source) || "unknown")}" title="${HY.attr(meta.note)}">${icon(meta.icon, 13)}${esc(meta.label)}</span>`;
  }
  function statusPill(event) {
    const meta = statusMeta(event && event.status);
    return HY.pill(meta.label, meta.tone);
  }
  function notDiagnosisNote() {
    return "낙상 의심 신호는 확정·의료 진단이 아니며, 합성 신호로 검증된 미검증 규칙이에요.";
  }
  function fmtRange(event) {
    const impact = event && event.impact_at ? HY.fmtDateTime(event.impact_at) : "—";
    const detected = event && event.detected_at ? HY.fmtDateTime(event.detected_at) : "—";
    return { impact, detected };
  }
  function timeSummary(event) {
    const t = fmtRange(event);
    return `발생 ${t.impact} · 서버 감지 ${t.detected}`;
  }
  function responseText(event) {
    const parts = [];
    if (event && event.elder_response) parts.push(`어르신: ${ELDER_RESPONSE[event.elder_response] || event.elder_response}${event.elder_responded_at ? ` (${HY.fmtDateTime(event.elder_responded_at)})` : ""}`);
    if (event && event.guardian_response) parts.push(`보호자: ${GUARDIAN_RESPONSE[event.guardian_response] || event.guardian_response}${event.guardian_responded_at ? ` (${HY.fmtDateTime(event.guardian_responded_at)})` : ""}`);
    if (event && event.escalation_reason) parts.push(`인계 사유: ${ESCALATION[event.escalation_reason] || event.escalation_reason}`);
    if (event && event.resolved_at) parts.push(`처리 완료: ${HY.fmtDateTime(event.resolved_at)}${event.resolution_note ? ` · ${event.resolution_note}` : ""}`);
    return parts;
  }

  function evidenceHTML(event, opts) {
    const o = opts || {};
    const ev = (event && event.evidence) || {};
    const seq = Array.isArray(ev.sequence) ? ev.sequence : [];
    const left = ev.left || {};
    const right = ev.right || {};
    const num = (v, digits) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : HY.fmtNum(v, digits === undefined ? 2 : digits));
    const side = (label, d) => `<div class="fall-side">
      <strong>${esc(label)}</strong>
      <span>각속도 피크 <b>${num(d.gyro_peak_rad_s)}</b> rad/s</span>
      <span>각가속도 피크 <b>${num(d.angular_accel_peak_rad_s2, 1)}</b> rad/s²</span>
      <span>압력 하락률 <b>${d.pressure_drop_ratio === null || d.pressure_drop_ratio === undefined ? "—" : `${HY.fmtNum(Number(d.pressure_drop_ratio) * 100, 1)}%`}</b></span>
      <span>낙상 후 저활동 <b>${d.quiet_ok === true ? "확인" : d.quiet_ok === false ? "미확인" : "—"}</b></span>
    </div>`;
    return `<div class="fall-evidence">
      <div class="fall-sequence">${seq.length ? seq.map((key, idx) => `<span class="fall-seq-step"><em>${idx + 1}</em>${esc(SEQUENCE[key] || key)}</span>`).join(`<span class="fall-seq-arrow">${icon("chevronRight", 14)}</span>`) : `<span class="muted-text">감지 순서 정보가 없어요.</span>`}</div>
      ${o.compact ? "" : `<div class="fall-sides">${side("왼발", left)}${side("오른발", right)}</div>`}
      <p class="fine-print">${icon("info", 13)}${esc(notDiagnosisNote())}${ev.not_clinically_validated ? " 실측 낙상 라벨 검증은 아직 없어요." : ""}</p>
    </div>`;
  }

  function progressHTML(event) {
    const status = event && event.status;
    const step = statusMeta(status).step;
    const done = (n) => step > n || status === "resolved";
    const active = (n) => step === n && status !== "resolved";
    const item = (n, label, detail) => `<li class="fall-step ${done(n) ? "done" : active(n) ? "active" : ""}">
      <span class="fall-step-dot">${done(n) ? icon("check", 13) : n}</span>
      <div><strong>${esc(label)}</strong>${detail ? `<span>${esc(detail)}</span>` : ""}</div>
    </li>`;
    const elderDetail = event.elder_response
      ? `${ELDER_RESPONSE[event.elder_response] || event.elder_response}${event.elder_responded_at ? ` · ${HY.fmtDateTime(event.elder_responded_at)}` : ""}`
      : status === "awaiting_elder" ? "어르신 응답 대기 중" : "응답 없음";
    const guardianDetail = event.guardian_response
      ? `${GUARDIAN_RESPONSE[event.guardian_response] || event.guardian_response}${event.guardian_responded_at ? ` · ${HY.fmtDateTime(event.guardian_responded_at)}` : ""}`
      : status === "awaiting_guardian" ? "보호자 확인 대기 중" : event.escalation_reason === "elder_help" ? "어르신 도움 요청으로 즉시 인계" : event.escalation_reason === "no_guardian" || event.escalation_reason === "no_consent" ? "보호자 확인 불가로 인계" : "보호자 확인 전";
    const workerDetail = event.resolved_at
      ? `처리 완료 · ${HY.fmtDateTime(event.resolved_at)}${event.resolution_note ? ` · ${event.resolution_note}` : ""}`
      : event.escalated_at ? `인계 ${HY.fmtDateTime(event.escalated_at)}${event.escalation_reason ? ` · ${ESCALATION[event.escalation_reason] || event.escalation_reason}` : ""}` : "복지사 확인 대기";
    return `<ol class="fall-progress">
      ${item(1, "낙상 의심 감지", timeSummary(event))}
      ${item(2, "어르신 본인 확인", elderDetail)}
      ${item(3, "보호자 확인", guardianDetail)}
      ${item(4, "복지사 확인·처리", workerDetail)}
    </ol>`;
  }

  function locationHTML(event, role) {
    const loc = event && event.location;
    const available = !!(event && event.location_available);
    if (loc && typeof loc === "object") {
      const accuracy = loc.accuracy_m !== null && loc.accuracy_m !== undefined ? `${HY.fmtInt(loc.accuracy_m)}m` : "—";
      return `<div class="fall-location">
        <div class="fall-location-head"><strong>${icon("pin", 15)}위치 확인</strong>${HY.pill("동의·유효 위치 있음", "ok")}</div>
        <div class="fall-location-meta">
          <span>정확도 <b>${esc(accuracy)}</b></span>
          <span>수신 <b>${esc(loc.captured_at ? HY.fmtDateTime(loc.captured_at) : "—")}</b></span>
          <span>만료 <b>${esc(loc.expires_at ? HY.fmtDateTime(loc.expires_at) : "—")}</b></span>
        </div>
        <button type="button" class="btn btn-ghost btn-sm" data-fall-map="${esc(event.id)}">${icon("map", 15)}지도에서 위치 확인</button>
        <p class="fine-print">${icon("info", 13)}정확한 좌표는 화면 본문에 표시하지 않고 지도 열기 버튼으로만 확인해요.</p>
      </div>`;
    }
    if (available) {
      return `<div class="fall-location">
        <div class="fall-location-head"><strong>${icon("pin", 15)}위치 정보</strong>${HY.pill("동의·유효 위치 있음", "ok")}</div>
        <p class="fine-print">${icon("info", 13)}${role === "guardian" ? "위치 공유 동의와 유효한 위치가 확인됐어요. 정확한 좌표는 담당 복지사·관리자 화면에서 확인할 수 있어요." : "위치 정보가 있지만 이 화면에는 좌표가 제공되지 않았어요."}</p>
      </div>`;
    }
    return `<div class="fall-location">
      <div class="fall-location-head"><strong>${icon("pin", 15)}위치 정보</strong>${HY.pill("유효 위치 없음", "muted")}</div>
      <p class="fine-print">${icon("info", 13)}위치 공유 미동의·만료·정확도 기준 초과 시 위치가 표시되지 않아요.</p>
    </div>`;
  }

  function openMap(location) {
    if (!location || location.lat === undefined || location.lng === undefined) {
      HY.toast("위치 정보가 없어 지도를 열 수 없어요.", "warn");
      return;
    }
    const lat = Number(location.lat);
    const lng = Number(location.lng);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
      HY.toast("위치 정보가 올바르지 않아 지도를 열 수 없어요.", "warn");
      return;
    }
    const url = `https://www.openstreetmap.org/?mlat=${encodeURIComponent(lat)}&mlon=${encodeURIComponent(lng)}#map=18/${encodeURIComponent(lat)}/${encodeURIComponent(lng)}`;
    const win = window.open(url, "_blank", "noopener,noreferrer");
    if (!win) HY.toast("지도 창을 열지 못했어요. 브라우저 팝업 차단을 확인해 주세요.", "warn");
  }

  function ragResultHTML(event, ragResult, ragBusy) {
    const status = event && event.rag_status;
    const result = ragResult && ragResult.result;
    const failed = ragResult && ragResult.rag_status === "failed";
    const recs = result && Array.isArray(result.recommendations) ? result.recommendations : [];
    const quotes = (item) => (Array.isArray(item.quotes) ? item.quotes : []).filter((q) => q && typeof q.quote === "string" && q.quote.trim());
    const recHTML = recs.map((item) => {
      const qs = quotes(item);
      return `<article class="fall-rag-card">
        <div class="fall-rag-head"><strong>${esc(item.name || "추천 후보")}</strong><span class="fall-rag-pills">${HY.pill(item.kind === "place" ? "시설 후보" : "서비스 후보", "soft")}${item.group ? HY.pill(HY.GROUP_LABELS[item.group] ? HY.GROUP_LABELS[item.group].label : item.group, HY.GROUP_LABELS[item.group] ? HY.GROUP_LABELS[item.group].tone : "muted") : ""}</span></div>
        ${item.summary ? `<p class="fall-rag-summary">${esc(item.summary)}</p>` : ""}
        ${item.reason ? `<p class="fall-rag-reason"><b>추천 이유:</b> ${esc(item.reason)}</p>` : ""}
        ${qs.length ? `<div class="fall-rag-quotes">${qs.map((q, idx) => `<blockquote class="evidence-quote"><span class="quote-tag">근거 원문 ${idx + 1}${q.section ? ` · ${esc(q.section)}` : ""}</span><p>${esc(HY.decodeEntities(q.quote))}</p><span class="quote-meta">${esc((HY.PUBLIC_SOURCE_LABELS && HY.PUBLIC_SOURCE_LABELS[q.source]) || q.source || "출처 미상")}${q.fetched_at ? ` · 조회 ${esc(HY.fmtDateTime(q.fetched_at))}` : ""}</span></blockquote>`).join("")}</div>` : `<p class="fine-print">${icon("info", 13)}공공데이터 원문 인용이 확인되지 않았어요.</p>`}
      </article>`;
    }).join("");
    let body = "";
    if (ragBusy) {
      body = `<div class="loading-block"><span class="spinner"></span>관련 복지서비스 후보를 찾는 중…</div>`;
    } else if (failed) {
      body = `<div class="inline-error" role="alert">${icon("alert", 18)}<span>추천 후보 생성에 실패했어요${ragResult.error ? ` (${esc(ragResult.error)})` : ""}. 낙상 의심 알림과 응답 상태는 그대로 유지돼요.</span></div>`;
    } else if (result) {
      body = `${result.answer ? `<p class="fall-rag-answer">${esc(result.answer)}</p>` : ""}
        ${result.note ? `<p class="fine-print">${icon("info", 13)}${esc(result.note)}</p>` : ""}
        ${recs.length ? recHTML : `<p class="muted-text">관련 복지서비스 후보를 찾지 못했어요.${Array.isArray(result.empty_sources) && result.empty_sources.length ? " 공공데이터 캐시가 비어 있을 수 있어요." : ""}</p>`}
        <p class="fine-print">${icon("info", 13)}규칙·검색 기반 후보이며 외부 LLM은 호출하지 않았어요. 추천은 진단이 아니고 실제 신청 전 이용 조건 확인이 필요해요.</p>`;
    } else if (status === "ok") {
      body = `<p class="fine-print">${icon("info", 13)}이전에 추천 후보가 생성된 이력이 있어요. 최신 후보를 다시 불러오려면 ‘관련 복지서비스 추천’ 버튼을 눌러 주세요.</p>`;
    } else if (status === "failed") {
      body = `<p class="fine-print">${icon("alert", 13)}이전 추천 후보 생성이 실패했어요${event.rag_error ? ` (${esc(event.rag_error)})` : ""}. 알림과 응답 상태는 유지돼요.</p>`;
    } else {
      body = `<p class="fine-print">${icon("info", 13)}아직 추천 후보를 요청하지 않았어요. 버튼을 누르면 연결된 케이스의 공공데이터 근거로 후보를 찾아요.</p>`;
    }
    return `<div class="fall-rag-result" data-fall-rag-result="${esc(event.id)}">
      <div class="fall-rag-title"><h4>${icon("spark", 16)}관련 복지서비스 추천·근거</h4><span class="badge badge-soft">규칙·검색 기반 · 외부 LLM 미호출</span></div>
      ${body}
    </div>`;
  }

  function workerCardHTML(event, opts) {
    const o = opts || {};
    const local = o.local || {};
    const busy = o.busy || {};
    const ack = !!local.ack;
    const contact = !!local.contact;
    return `<section class="fall-urgent-card" data-fall-event="${esc(event.id)}" aria-label="낙상 의심 긴급 경고">
      <div class="fall-urgent-head">
        <span class="fall-urgent-ico">${icon("siren", 28)}</span>
        <div class="fall-urgent-title">
          <div class="fall-urgent-kicker">${HY.pill("낙상 의심", "bad")}${sourceBadge(event)}${statusPill(event)}</div>
          <h2>${esc(event.alias || "대상자")} 님 낙상 의심 · 긴급 확인 필요</h2>
          <p>${esc(event.dong || "동 정보 없음")} · 케이스 #${esc(event.case_id || "—")} · ${esc(timeSummary(event))}</p>
        </div>
        <div class="fall-urgent-tools">${o.soundHTML || ""}</div>
      </div>
      <div class="fall-urgent-grid">
        <div class="fall-panel"><h4>감지 근거</h4>${evidenceHTML(event)}</div>
        <div class="fall-panel"><h4>현재 대응 상태</h4>${progressHTML(event)}${locationHTML(event, "worker")}</div>
      </div>
      <div class="fall-actions">
        <button type="button" class="btn ${ack ? "btn-ok" : "btn-ghost"} btn-sm" data-fall-ack="${esc(event.id)}" ${busy.ack ? "disabled" : ""}>${icon(ack ? "checkCircle" : "check", 15)}${ack ? "접수 표시됨" : "접수"}</button>
        <button type="button" class="btn ${contact ? "btn-ok" : "btn-ghost"} btn-sm" data-fall-contact="${esc(event.id)}" ${busy.contact ? "disabled" : ""}>${icon(contact ? "checkCircle" : "phone", 15)}${contact ? "연락 확인 표시됨" : "연락 확인"}</button>
        <button type="button" class="btn btn-primary btn-sm" data-fall-rag="${esc(event.id)}" ${busy.rag ? "disabled" : ""}>${icon("spark", 15)}${busy.rag ? "후보 찾는 중…" : "관련 복지서비스 추천"}</button>
        <button type="button" class="btn btn-danger btn-sm" data-fall-resolve="${esc(event.id)}" ${busy.resolve ? "disabled" : ""}>${icon("checkCircle", 15)}처리 완료</button>
        ${event.case_id ? `<button type="button" class="btn btn-ghost btn-sm" data-fall-open-case="${esc(event.case_id)}">${icon("folder", 15)}케이스 열기</button>` : ""}
      </div>
      <p class="fall-local-note">${icon("info", 13)}접수·연락 확인은 아직 서버 저장 API가 없어 이 브라우저에서만 표시돼요. 처리 완료는 서버에 저장되며, 추천 후보는 연결된 케이스의 공공데이터 근거로 생성해요.</p>
      ${ragResultHTML(event, o.ragResult, !!busy.rag)}
    </section>`;
  }

  function guardianCardHTML(event, opts) {
    const o = opts || {};
    const busy = !!o.busy;
    const status = event.status;
    let actions = "";
    if (status === "awaiting_guardian" && !event.guardian_response) {
      actions = `<div class="fall-guardian-actions">
        <button type="button" class="btn btn-ok btn-lg" data-fall-guardian-response="ok" data-fall-event-id="${esc(event.id)}" ${busy ? "disabled" : ""}>${icon("checkCircle", 20)}직접 확인</button>
        <button type="button" class="btn btn-emergency" data-fall-guardian-response="help" data-fall-event-id="${esc(event.id)}" ${busy ? "disabled" : ""}>${icon("siren", 20)}복지사 도움 요청</button>
        <button type="button" class="btn btn-ghost btn-sm" data-fall-guardian-response="no_contact" data-fall-event-id="${esc(event.id)}" ${busy ? "disabled" : ""}>${icon("phone", 15)}연락이 닿지 않아요</button>
      </div>
      <p class="fine-print">${icon("info", 13)}‘직접 확인’은 괜찮다고 확인한 것으로, ‘복지사 도움 요청’·‘연락이 닿지 않아요’는 담당 복지사에게 인계돼요.</p>`;
    } else if (status === "awaiting_elder") {
      actions = `<div class="inline-info" role="status">${icon("clock", 18)}<span>어르신의 본인 확인 응답을 기다리는 중이에요. 응답 후 보호자 확인 버튼이 나타나요.</span></div>`;
    } else if (status === "escalated") {
      actions = `<div class="inline-warn" role="status">${icon("siren", 18)}<span>담당 복지사에게 인계되었어요. 복지사가 확인 중이에요.${event.escalation_reason ? ` · ${esc(ESCALATION[event.escalation_reason] || event.escalation_reason)}` : ""}</span></div>`;
    } else if (status === "resolved") {
      actions = `<div class="inline-success" role="status">${icon("checkCircle", 18)}<span>처리 완료된 낙상 의심 건이에요.</span></div>`;
    }
    return `<section class="fall-urgent-card guardian-fall-card" data-fall-event="${esc(event.id)}" aria-label="낙상 의심 확인 요청">
      <div class="fall-urgent-head">
        <span class="fall-urgent-ico">${icon("siren", 26)}</span>
        <div class="fall-urgent-title">
          <div class="fall-urgent-kicker">${HY.pill("낙상 의심", "bad")}${sourceBadge(event)}${statusPill(event)}</div>
          <h2>${esc(event.alias || "어르신")} 님 낙상 의심 · 확인이 필요해요</h2>
          <p>${esc(event.dong || "")} · 케이스 #${esc(event.case_id || "—")} · ${esc(timeSummary(event))}</p>
        </div>
        <div class="fall-urgent-tools">${o.soundHTML || ""}</div>
      </div>
      <div class="fall-guardian-body">
        ${evidenceHTML(event, { compact: true })}
        ${progressHTML(event)}
        ${locationHTML(event, "guardian")}
      </div>
      ${o.error ? `<div class="inline-error" role="alert">${icon("alert", 18)}<span>${esc(o.error)}</span></div>` : ""}
      ${actions}
    </section>`;
  }

  function deadlineOf(event) {
    const raw = event && (event.response_deadline_at || event.deadline_at || event.expires_at);
    if (!raw) return null;
    const d = new Date(raw);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  function remainingText(event) {
    const deadline = deadlineOf(event);
    if (deadline) {
      const sec = Math.max(0, Math.ceil((deadline.getTime() - Date.now()) / 1000));
      return sec > 0 ? `${sec}초 남음` : "응답 시간 초과";
    }
    const detected = event && event.detected_at ? new Date(event.detected_at) : null;
    const elapsed = detected && !Number.isNaN(detected.getTime()) ? Math.max(0, Math.floor((Date.now() - detected.getTime()) / 1000)) : null;
    return elapsed === null ? "서버 미제공" : `서버 미제공 · 감지 후 ${elapsed}초 경과`;
  }
  function remainingNote(event) {
    if (deadlineOf(event)) return "서버가 제공한 응답 제한 시각을 기준으로 남은 시간을 표시해요.";
    return "서버 응답 제한 시간 API가 아직 없어 감지 시각 기준 경과 시간을 표시해요. 자동 인계 시간은 서버에서 제공되지 않아요.";
  }

  function elderOverlayHTML(event, opts) {
    const o = opts || {};
    const busy = !!o.busy;
    return `<div class="elder-fall-overlay" role="alertdialog" aria-modal="true" aria-label="낙상 의심 안부 확인">
      <div class="elder-fall-card">
        <div class="elder-fall-top">${HY.pill("낙상 의심", "bad")}${sourceBadge(event)}${o.soundHTML || ""}</div>
        <h1>넘어지셨나요?<br />괜찮으세요?</h1>
        <p class="elder-fall-sub">낙상 의심 신호가 감지되었습니다. 낙상 확정이나 의료 진단이 아니에요.</p>
        <div class="elder-fall-meta">
          <div><span>발생 시각</span><strong>${esc(event.impact_at ? HY.fmtDateTime(event.impact_at) : "—")}</strong></div>
          <div><span>서버 감지 시각</span><strong>${esc(event.detected_at ? HY.fmtDateTime(event.detected_at) : "—")}</strong></div>
          <div><span>남은 응답 시간</span><strong data-fall-timer>${esc(remainingText(event))}</strong></div>
        </div>
        <p class="elder-fall-note">${icon("info", 13)}${esc(remainingNote(event))}</p>
        ${o.error ? `<div class="inline-error" role="alert">${icon("alert", 18)}<span>${esc(o.error)}</span></div>` : ""}
        <div class="elder-fall-actions">
          <button type="button" class="elder-fall-btn ok" data-fall-elder-response="ok" data-fall-event-id="${esc(event.id)}" ${busy ? "disabled" : ""}>${icon("checkCircle", 36)}<strong>괜찮아요</strong><span>괜찮아요, 걱정하지 마세요</span></button>
          <button type="button" class="elder-fall-btn help" data-fall-elder-response="help" data-fall-event-id="${esc(event.id)}" ${busy ? "disabled" : ""}>${icon("siren", 36)}<strong>도움이 필요해요</strong><span>담당 복지사에게 바로 알려요</span></button>
        </div>
        <p class="fine-print">${icon("info", 13)}아주 급하면 119에 전화해 주세요. 이 화면의 응답은 담당 복지사와 보호자 확인에 전달돼요.</p>
      </div>
    </div>`;
  }

  function elderBannerHTML(event) {
    const status = event.status;
    const msg = event.elder_response === "help"
      ? "도움이 필요하다고 전달했어요. 담당 복지사가 확인 중이에요."
      : status === "awaiting_guardian"
        ? "괜찮다고 전달했어요. 보호자 확인을 기다리고 있어요."
        : status === "escalated"
          ? "담당 복지사에게 인계되었어요. 복지사가 확인 중이에요."
          : "낙상 의심 신호가 감지되었어요.";
    return `<div class="elder-fall-banner" role="status">
      <div class="elder-fall-banner-top">${HY.pill("낙상 의심", "bad")}${sourceBadge(event)}${statusPill(event)}</div>
      <strong>${esc(msg)}</strong>
      <span>${esc(timeSummary(event))}</span>
    </div>`;
  }

  function notificationKind(kind) {
    return NOTIF_KIND[kind] || { label: "알림", tone: "info" };
  }
  function notificationsHTML(items, unread, opts) {
    const o = opts || {};
    const list = Array.isArray(items) ? items : [];
    return `<section class="g-card fall-notif-section" id="${esc(o.id || "fall-notifications")}" aria-label="실시간 인앱 알림">
      <div class="g-card-head"><h3>${icon("bell", 18)}실시간 알림</h3><span class="badge badge-soft">인앱 알림 · 읽지 않음 ${HY.fmtInt(unread || 0)}</span></div>
      ${o.error ? `<div class="inline-error" role="alert">${icon("alert", 18)}<span>${esc(o.error)}</span></div>` : ""}
      ${list.length ? `<div class="fall-notif-list">${list.map((item) => {
        const meta = notificationKind(item.kind);
        const unreadItem = !item.read_at;
        return `<div class="fall-notif-item ${unreadItem ? "unread" : "read"}">
          <div class="fall-notif-top"><span class="fall-notif-pills">${HY.pill(meta.label, meta.tone)}${unreadItem ? `<span class="fall-unread-dot">읽지 않음</span>` : `<span class="fall-read-label">읽음</span>`}</span><span class="fall-notif-time">${esc(HY.relativeTime(item.created_at))}</span></div>
          <strong>${esc(item.title || "알림")}</strong>
          <p>${esc(item.body || "")}</p>
          <div class="fall-notif-actions">${o.showCaseButton !== false && item.case_id ? `<button type="button" class="btn btn-ghost btn-sm" data-fall-notif-case="${esc(item.case_id)}">${icon("folder", 14)}케이스 보기</button>` : ""}${unreadItem ? `<button type="button" class="btn btn-ghost btn-sm" data-fall-notif-read="${esc(item.id)}">${icon("check", 14)}읽음 처리</button>` : ""}</div>
        </div>`;
      }).join("")}</div>` : `<p class="muted-text v3-body-text">새 인앱 알림이 없어요.</p>`}
      <p class="fine-print">${icon("info", 13)}외부 푸시 발송은 아직 구현되지 않아 이 화면의 인앱 알림만 표시해요.</p>
    </section>`;
  }

  function isSoundEnabled() {
    try { return localStorage.getItem(SOUND_KEY) === "1"; } catch (e) { return false; }
  }
  function ensureAudio() {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      if (!audioCtx) audioCtx = new AC();
      if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
      return audioCtx;
    } catch (e) { return null; }
  }
  function setSoundEnabled(on) {
    try { localStorage.setItem(SOUND_KEY, on ? "1" : "0"); } catch (e) { /* ignore */ }
    if (on) ensureAudio();
  }
  function beep() {
    if (!isSoundEnabled()) return;
    const ctx = ensureAudio();
    if (!ctx) return;
    try {
      const now = ctx.currentTime;
      [0, 0.22, 0.44].forEach((offset) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = 880;
        gain.gain.setValueAtTime(0.0001, now + offset);
        gain.gain.exponentialRampToValueAtTime(0.28, now + offset + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + 0.18);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + offset);
        osc.stop(now + offset + 0.2);
      });
    } catch (e) { /* ignore */ }
  }
  function soundToggleHTML() {
    const on = isSoundEnabled();
    return `<button type="button" class="btn btn-ghost btn-sm fall-sound-toggle" data-fall-sound-toggle aria-pressed="${on}">${icon("bell", 15)}경고음 ${on ? "켜짐" : "켜기"}</button>`;
  }
  function bindSoundToggle(root) {
    HY.qsa("[data-fall-sound-toggle]", root).forEach((btn) => {
      if (btn.dataset.fallSoundBound === "1") return;
      btn.dataset.fallSoundBound = "1";
      btn.addEventListener("click", () => {
        const next = !isSoundEnabled();
        setSoundEnabled(next);
        if (next) { ensureAudio(); beep(); }
        HY.qsa("[data-fall-sound-toggle]", root).forEach((b) => {
          b.setAttribute("aria-pressed", String(next));
          b.innerHTML = `${icon("bell", 15)}경고음 ${next ? "켜짐" : "켜기"}`;
        });
        HY.toast(next ? "경고음이 켜졌어요." : "경고음이 꺼졌어요.", "info");
      });
    });
  }

  function loadSeen() {
    try {
      const arr = JSON.parse(localStorage.getItem(SEEN_KEY) || "[]");
      return new Set(Array.isArray(arr) ? arr.map(String) : []);
    } catch (e) { return new Set(); }
  }
  function saveSeen(set) {
    try { localStorage.setItem(SEEN_KEY, JSON.stringify(Array.from(set).slice(-300))); } catch (e) { /* ignore */ }
  }
  function seenKey(prefix, id, extra) {
    const uid = (HY.state.account && HY.state.account.user_id) || "anon";
    return `${uid}:${prefix}:${id}${extra ? `:${extra}` : ""}`;
  }
  function hasSeen(key) {
    return loadSeen().has(key);
  }
  function markSeen(key) {
    const set = loadSeen();
    set.add(key);
    saveSeen(set);
  }

  function startPoll(fn, ms) {
    let timer = null;
    let running = false;
    async function tick() {
      if (running) return;
      running = true;
      try { await fn(); } catch (e) { /* caller handles errors */ } finally { running = false; }
    }
    tick();
    timer = window.setInterval(() => { if (!document.hidden) tick(); }, ms);
    const onVisibility = () => { if (!document.hidden) tick(); };
    document.addEventListener("visibilitychange", onVisibility);
    return {
      refresh: tick,
      stop() {
        if (timer) window.clearInterval(timer);
        document.removeEventListener("visibilitychange", onVisibility);
      },
    };
  }

  HY.fall = {
    STATUS,
    SOURCE,
    SEQUENCE,
    ELDER_RESPONSE,
    GUARDIAN_RESPONSE,
    ESCALATION,
    statusMeta,
    sourceMeta,
    sourceBadge,
    statusPill,
    timeSummary,
    responseText,
    evidenceHTML,
    progressHTML,
    locationHTML,
    openMap,
    ragResultHTML,
    workerCardHTML,
    guardianCardHTML,
    elderOverlayHTML,
    elderBannerHTML,
    remainingText,
    remainingNote,
    notificationsHTML,
    isSoundEnabled,
    setSoundEnabled,
    beep,
    soundToggleHTML,
    bindSoundToggle,
    seenKey,
    hasSeen,
    markSeen,
    startPoll,
  };
})();

/* 효자신 v3 연동 웹 — 향후 연동 슬롯과 실서버 공공데이터 어댑터
 * - 실시간 센서 분석(/live), 이상 징후 근거(/cases/{id})는 아직 백엔드에 없어 "준비 중"으로만 표시한다.
 * - 주변 복지시설(/places/nearby), 공공데이터 서비스(/welfare/services), 날씨 특보(/weather/alerts)는
 *   실서버에 연결되어 있으나 현재 캐시가 비어 있어 0건으로 응답한다. 가짜 데이터로 채우지 않는다.
 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;

  const SLOTS = {
    live: {
      key: "live",
      title: "실시간 센서 분석",
      icon: "radio",
      state: "live",
      desc: "스마트 슬리퍼에서 올라오는 최근 10초 압력·수신 상태를 확인해요. 수신 여부는 /live.received_at 기준이에요.",
      api: "GET /elders/{id}/live (worker·admin) · 25Hz · 최근 10초(최대 250점)",
    },
    anomaly: {
      key: "anomaly",
      title: "이상 징후 근거",
      icon: "alert",
      state: "pending",
      desc: "위험 신호가 감지됐을 때 어떤 값과 기간 때문에 판단했는지 근거가 표시될 자리예요.",
      api: "케이스·위험 신호 API는 신규 백엔드에서 준비 중이에요.",
    },
    places: {
      key: "places",
      title: "주변 복지시설 (위치 기반)",
      icon: "pin",
      state: "live",
      desc: "동의한 스마트폰 위치 또는 동 중심 좌표를 바탕으로 가까운 복지시설을 거리순으로 보여줄 자리예요.",
      api: "GET /places/nearby?elder_id={id}",
    },
    ai: {
      key: "ai",
      title: "AI 추천 서비스·사유",
      icon: "spark",
      state: "live",
      desc: "서버가 생성한 추천 항목과 추천 사유가 표시될 자리예요.",
      api: "GET /cases/{case_id}/recommendations",
    },
    evidence: {
      key: "evidence",
      title: "공공데이터 원문 근거",
      icon: "file",
      state: "live",
      desc: "추천 서비스의 공공데이터 원문과 조회 시각이 표시될 자리예요.",
      api: "GET /welfare/services",
    },
  };

  function slotHTML(key, opts) {
    const slot = SLOTS[key];
    if (!slot) return "";
    const o = opts || {};
    const stateLabel = o.stateLabel || (slot.state === "pending" ? "백엔드 연동 준비 중" : "실서버 API 연결됨");
    const stateTone = o.stateTone || (slot.state === "pending" ? "muted" : "info");
    return `
      <div class="future-slot ${o.className || ""}" data-future-slot="${esc(key)}">
        <div class="future-slot-head">
          <span class="future-slot-ico">${HY.icon(slot.icon, 20)}</span>
          <div class="future-slot-title"><strong>${esc(slot.title)}</strong><span>${esc(slot.desc)}</span></div>
          ${HY.pill(stateLabel, stateTone, slot.state === "pending" ? "clock" : "link")}
        </div>
        <p class="future-slot-api">${HY.icon("info", 13)}<span>${esc(o.apiNote || slot.api)}</span></p>
        ${o.body || ""}
      </div>`;
  }

  async function fetchWelfareServices() {
    return HY.api("/welfare/services", { skipAuthRedirect: true });
  }
  async function fetchWelfareDetail(serviceId) {
    return HY.api(`/welfare/services/${encodeURIComponent(serviceId)}`, { skipAuthRedirect: true });
  }
  async function fetchNearby(elderId) {
    return HY.api(`/places/nearby?elder_id=${encodeURIComponent(elderId)}`, { skipAuthRedirect: true });
  }
  async function fetchLive(elderId) {
    return HY.api(`/elders/${encodeURIComponent(elderId)}/live`, { skipAuthRedirect: true });
  }
  async function fetchWeather() {
    return HY.api("/weather/alerts", { skipAuthRedirect: true });
  }

  function listSummary(res) {
    const items = (res && res.items) || [];
    const cache = res && res.cache ? ` · 캐시: ${res.cache}` : "";
    const fetched = res && res.fetched_at ? ` · 조회 시각 ${HY.fmtDateTime(res.fetched_at)}` : " · 조회 시각 없음";
    return { count: items.length, text: `실서버 응답 ${items.length}건${cache}${fetched}` };
  }

  HY.future = { SLOTS, slotHTML, fetchWelfareServices, fetchWelfareDetail, fetchNearby, fetchWeather, fetchLive, listSummary };
})();

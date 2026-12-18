"use strict";

(function () {
  const $ = (id) => document.getElementById(id);

  const state = {
    config: null,
    elderId: 9,
    status: null,
    serverConsent: null,
    serverActive: false,
    collecting: false,
    syntheticMode: false,
    starting: false,
    gpsAvailable: false,
    watchId: null,
    throttleTimer: null,
    pendingFix: null,
    sending: false,
    latestFix: null,
    lastAttemptAtMs: 0,
    lastLocalSendAtMs: 0,
    pollBusy: false,
    nearbyBusy: false,
    lastNearbyAt: 0,
    lastNearbyKey: "",
  };

  // ------------------------------------------------------------ formatting
  function fmtTime(ms) {
    if (!ms) return "—";
    try {
      return new Date(ms).toLocaleTimeString("ko-KR", { hour12: false });
    } catch (_) {
      return "—";
    }
  }

  function fmtAge(ms) {
    if (ms === null || ms === undefined) return "—";
    const a = Math.max(0, Number(ms));
    if (a < 1000) return Math.round(a) + "ms";
    if (a < 60000) return (a / 1000).toFixed(a < 10000 ? 1 : 0) + "초";
    if (a < 3600000) return Math.floor(a / 60000) + "분 " + Math.floor((a % 60000) / 1000) + "초";
    return (a / 3600000).toFixed(1) + "시간";
  }

  function fmtSkew(ms) {
    if (ms === null || ms === undefined) return "—";
    const abs = Math.abs(Number(ms));
    const sign = ms > 0 ? "+" : ms < 0 ? "−" : "";
    if (abs >= 1000) return sign + (abs / 1000).toFixed(abs >= 10000 ? 0 : 1) + "초";
    return sign + Math.round(abs) + "ms";
  }

  // Safari/WebKit 일부 버전은 Geolocation position.timestamp를 마이크로초로 준다.
  // 표준(ms)과 구분해 항상 epoch ms로 맞춘다. 범위를 벗어나면 현재 시각으로 대체한다.
  function fixTimestampMs(value) {
    let v = Number(value);
    const now = Date.now();
    if (!isFinite(v) || v <= 0) return now;
    if (v > 1e14) v = v / 1000; // microseconds -> milliseconds
    if (v > now + 300000 || v < now - 86400000) return now;
    return Math.round(v);
  }

  function errText(err) {
    if (err && err.data && err.data.error && err.data.error.message) return err.data.error.message;
    if (err && err.status) return "서버 오류(HTTP " + err.status + ")";
    return "서버에 연결할 수 없습니다. 같은 핫스팟/네트워크인지 확인하세요.";
  }

  function setNote(el, text, cls) {
    el.textContent = text || "";
    el.className = "note" + (cls ? " " + cls : "");
  }

  function setPill(el, text, color) {
    el.textContent = text;
    el.className = "pill " + color;
  }

  async function api(path, options) {
    const opts = Object.assign({ cache: "no-store" }, options || {});
    if (opts.body) opts.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    const res = await fetch(path, opts);
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok) {
      const err = new Error("http " + res.status);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  // ------------------------------------------------------------ notice / config
  function updateNotice() {
    const el = $("notice");
    const cfg = state.config;
    if (!cfg) return;
    const synthetic = !!cfg.allow_synthetic;
    let cls = "banner";
    let lines = [];
    if (!state.gpsAvailable) {
      cls += " warn";
      lines.push("지금 주소에서는 실제 GPS를 사용할 수 없습니다. 아이폰·안드로이드 브라우저는 HTTPS(신뢰된 인증서)에서만 위치 권한을 허용합니다.");
      lines.push("통신·연결 시험은 아래 ‘합성 위치 전송’으로 할 수 있습니다. 실제 위치 전송은 HTTPS 주소로 다시 접속하세요.");
    } else {
      cls += " ok";
      lines.push("보안 연결 확인됨. 위치는 동의 체크 후 ‘전송 시작’을 누를 때만 브라우저 권한을 요청합니다.");
    }
    if (synthetic) lines.push("합성 위치 테스트가 켜져 있습니다(실제 GPS 아님).");
    el.className = cls;
    el.textContent = lines.join(" ");
    $("syntheticBox").hidden = !synthetic;
  }

  // ------------------------------------------------------------ controls
  function updateControls() {
    const checked = $("consentCheck").checked;
    const srvConsent = !!state.serverConsent;
    const collecting = state.collecting;
    const allowSynthetic = !!(state.config && state.config.allow_synthetic);

    $("startBtn").hidden = collecting;
    $("stopBtn").hidden = !collecting;
    $("withdrawBtn").hidden = !(collecting || srvConsent);
    $("consentCheck").disabled = collecting;
    $("startBtn").disabled = collecting || state.starting || !checked || !state.gpsAvailable;
    $("startBtn").textContent = srvConsent ? "위치 전송 재개" : "동의하고 위치 전송 시작";
    $("stopBtn").disabled = state.starting;
    $("withdrawBtn").disabled = state.starting;
    $("synthSendBtn").disabled = !allowSynthetic || state.starting || !checked || collecting;
    $("applyElderBtn").disabled = state.starting || collecting;

    let hint;
    if (!state.gpsAvailable) hint = "HTTP 접속 또는 Geolocation 미지원 환경입니다. 실제 GPS 시작은 HTTPS에서 가능합니다.";
    else if (collecting) hint = "위치 권한을 요청한 상태입니다. 권한을 거부하면 수집이 중단됩니다.";
    else if (!checked) hint = "동의 체크 후 시작할 수 있습니다. 체크만으로는 수집하지 않습니다.";
    else if (srvConsent) hint = "서버에 동의가 저장되어 있습니다. ‘위치 전송 재개’를 누르면 수집을 다시 시작합니다.";
    else hint = "‘동의하고 위치 전송 시작’을 누르면 브라우저가 위치 권한을 요청합니다.";
    $("consentHint").textContent = hint;

    const synthDisabledReason = !allowSynthetic ? "" : !checked ? "합성 위치를 보내려면 먼저 동의 체크가 필요합니다." : collecting ? "실제/합성 수집을 중단한 뒤 합성 위치를 보낼 수 있습니다." : "";
    if (!collecting) $("synthMessage").textContent = synthDisabledReason;
  }

  // ------------------------------------------------------------ geolocation
  function clearWatch() {
    if (state.watchId !== null && state.gpsAvailable) {
      try { navigator.geolocation.clearWatch(state.watchId); } catch (_) { /* ignore */ }
    }
    state.watchId = null;
    if (state.throttleTimer) {
      clearTimeout(state.throttleTimer);
      state.throttleTimer = null;
    }
    state.pendingFix = null;
  }

  function startWatch() {
    clearWatch();
    if (!state.gpsAvailable) return;
    const options = { enableHighAccuracy: true, maximumAge: 2000, timeout: 15000 };
    try {
      state.watchId = navigator.geolocation.watchPosition(onPosition, onGeoError, options);
    } catch (_) {
      onGeoError({ code: 2 });
    }
  }

  function renderLocalFix(fix, note) {
    if (!fix) {
      $("localCoordsText").textContent = "—";
      return;
    }
    const c = fix.coords;
    const acc = Number(c.accuracy);
    $("localCoordsText").textContent = c.latitude.toFixed(6) + ", " + c.longitude.toFixed(6) + " · ±" + (isFinite(acc) ? Math.round(acc) : "?") + "m";
    if (note) setNote($("gpsMessage"), note.text, note.cls);
  }

  function onPosition(pos) {
    if (!state.collecting || state.syntheticMode) return;
    state.latestFix = pos;
    const acc = Number(pos.coords.accuracy);
    const maxAcc = Number(state.config.max_accuracy_m);
    if (!isFinite(acc)) {
      renderLocalFix(pos, { text: "정확도 정보가 없는 위치는 전송하지 않습니다. 더 정확한 위치를 기다리는 중입니다.", cls: "" });
      return;
    }
    if (acc > maxAcc) {
      renderLocalFix(pos, { text: "정확도 낮음(" + Math.round(acc) + "m > 기준 " + maxAcc + "m) — 전송을 보류하고 더 정확한 위치를 기다립니다.", cls: "error" });
      return;
    }
    renderLocalFix(pos, { text: "위치 확인됨(" + Math.round(acc) + "m). 서버로 전송합니다.", cls: "ok" });

    if (state.sending) {
      state.pendingFix = pos;
      return;
    }
    const interval = Number(state.config.min_send_interval_ms) || 3000;
    const wait = interval - (Date.now() - state.lastAttemptAtMs);
    if (wait > 0) {
      state.pendingFix = pos;
      if (state.throttleTimer) clearTimeout(state.throttleTimer);
      state.throttleTimer = setTimeout(() => {
        state.throttleTimer = null;
        const p = state.pendingFix;
        state.pendingFix = null;
        if (p && state.collecting && !state.syntheticMode) sendFix(p);
      }, wait);
      return;
    }
    sendFix(pos);
  }

  async function sendFix(pos) {
    if (!state.collecting || state.syntheticMode || state.sending) {
      if (state.collecting && !state.syntheticMode) state.pendingFix = pos;
      return;
    }
    const c = pos.coords;
    const acc = Number(c.accuracy);
    if (!isFinite(acc) || acc > Number(state.config.max_accuracy_m)) return;
    const capturedMs = fixTimestampMs(pos.timestamp);
    state.sending = true;
    state.lastAttemptAtMs = Date.now();
    try {
      const data = await api("/api/v1/elders/" + state.elderId + "/location", {
        method: "POST",
        body: JSON.stringify({
          lat: c.latitude,
          lng: c.longitude,
          accuracy_m: acc,
          captured_at: new Date(capturedMs).toISOString(),
          source: "phone",
        }),
      });
      state.lastLocalSendAtMs = Date.now();
      renderLocalFix(pos, { text: "마지막 위치를 서버로 보냈습니다. 정확도 " + Math.round(acc) + "m · 서버 저장 시각 " + fmtTime(data.received_at_ms), cls: "ok" });
      refreshStatus();
    } catch (err) {
      const code = err && err.data && err.data.error && err.data.error.code;
      if (code === "COLLECTION_STOPPED" || code === "CONSENT_REQUIRED") {
        stopLocalOnly();
        setNote($("gpsMessage"), errText(err) + " 위치 감시를 멈췄습니다.", "error");
        refreshStatus();
      } else {
        setNote($("gpsMessage"), "전송 실패: " + errText(err) + " 다음 위치 갱신에서 다시 시도합니다.", "error");
      }
    } finally {
      state.sending = false;
      if (state.pendingFix && state.collecting && !state.syntheticMode) {
        const interval = Number(state.config.min_send_interval_ms) || 3000;
        const wait = Math.max(0, interval - (Date.now() - state.lastAttemptAtMs));
        if (state.throttleTimer) clearTimeout(state.throttleTimer);
        state.throttleTimer = setTimeout(() => {
          state.throttleTimer = null;
          const p = state.pendingFix;
          state.pendingFix = null;
          if (p && state.collecting && !state.syntheticMode) sendFix(p);
        }, wait);
      }
    }
  }

  function onGeoError(err) {
    const code = err && typeof err.code === "number" ? err.code : 2;
    if (code === 1) {
      const wasCollecting = state.collecting;
      clearWatch();
      state.collecting = false;
      state.syntheticMode = false;
      updateControls();
      setNote($("gpsMessage"), "위치 권한이 거부되었습니다. 브라우저·OS 설정에서 이 사이트의 위치 권한을 허용한 뒤 다시 시작하세요. 권한이 거부된 동안에는 위치를 수집하지 않습니다.", "error");
      if (wasCollecting) {
        api("/api/v1/elders/" + state.elderId + "/location/collection", { method: "POST", body: JSON.stringify({ active: false }) })
          .catch(function () {})
          .then(function () { refreshStatus(); });
      }
      return;
    }
    if (code === 2) {
      setNote($("gpsMessage"), "현재 위치를 확인할 수 없습니다(측위 불가/신호 약함). 위치 감시는 유지하며 다음 갱신을 기다립니다.", "error");
    } else if (code === 3) {
      setNote($("gpsMessage"), "위치 확인 시간이 초과되었습니다. 위치 감시는 유지하며 다음 갱신을 기다립니다.", "");
    } else {
      setNote($("gpsMessage"), "위치 서비스 오류가 발생했습니다. 잠시 후 다시 시도하세요.", "error");
    }
  }

  function stopLocalOnly() {
    clearWatch();
    state.collecting = false;
    state.syntheticMode = false;
  }

  // ------------------------------------------------------------ actions
  async function ensureConsentAndCollection() {
    if (!state.serverConsent) {
      await api("/api/v1/elders/" + state.elderId + "/consent", {
        method: "PUT",
        body: JSON.stringify({ scope: "location", granted: true }),
      });
      state.serverConsent = true;
    }
    await api("/api/v1/elders/" + state.elderId + "/location/collection", {
      method: "POST",
      body: JSON.stringify({ active: true }),
    });
  }

  async function startFlow() {
    if (!$("consentCheck").checked) return;
    if (!state.gpsAvailable) {
      setNote($("gpsMessage"), "이 주소에서는 실제 GPS를 사용할 수 없습니다. HTTPS 주소로 접속하거나 합성 위치 시험을 사용하세요.", "error");
      return;
    }
    state.starting = true;
    updateControls();
    try {
      await ensureConsentAndCollection();
      state.collecting = true;
      state.syntheticMode = false;
      state.latestFix = null;
      state.lastAttemptAtMs = 0;
      setNote($("gpsMessage"), "위치 권한을 요청하고 있습니다. 브라우저 팝업에서 허용해 주세요.", "ok");
      startWatch();
      await refreshStatus();
    } catch (err) {
      state.collecting = false;
      setNote($("gpsMessage"), "시작하지 못했습니다: " + errText(err), "error");
    } finally {
      state.starting = false;
      updateControls();
    }
  }

  async function stopFlow(silent) {
    const was = state.collecting;
    stopLocalOnly();
    if (was) {
      try {
        await api("/api/v1/elders/" + state.elderId + "/location/collection", {
          method: "POST",
          body: JSON.stringify({ active: false }),
        });
      } catch (err) {
        if (!silent) setNote($("gpsMessage"), "중단 요청 실패: " + errText(err), "error");
      }
    }
    if (!silent) setNote($("gpsMessage"), "위치 수집을 중단했습니다. 동의는 유지되며, 완전히 철회하려면 ‘동의 철회·삭제’를 누르세요.", "ok");
    updateControls();
    await refreshStatus();
  }

  async function withdrawFlow() {
    const was = state.collecting;
    stopLocalOnly();
    state.starting = true;
    updateControls();
    try {
      if (state.serverConsent || was) {
        await api("/api/v1/elders/" + state.elderId + "/consent", {
          method: "PUT",
          body: JSON.stringify({ scope: "location", granted: false }),
        });
      }
      state.serverConsent = false;
      $("consentCheck").checked = false;
      state.latestFix = null;
      renderLocalFix(null);
      setNote($("gpsMessage"), "위치 동의를 철회하고 저장된 위치를 삭제했습니다.", "ok");
      await refreshStatus();
    } catch (err) {
      setNote($("gpsMessage"), "철회하지 못했습니다: " + errText(err), "error");
    } finally {
      state.starting = false;
      updateControls();
    }
  }

  async function sendSynthetic() {
    if (!state.config || !state.config.allow_synthetic) return;
    if (!$("consentCheck").checked) {
      $("synthMessage").textContent = "합성 위치를 보내려면 먼저 동의 체크가 필요합니다.";
      return;
    }
    if (state.collecting) {
      $("synthMessage").textContent = "먼저 현재 위치 수집을 중단하세요.";
      return;
    }
    const lat = Number($("synthLat").value);
    const lng = Number($("synthLng").value);
    const acc = Number($("synthAccuracy").value);
    if (!isFinite(lat) || !isFinite(lng) || lat < -90 || lat > 90 || lng < -180 || lng > 180 || !isFinite(acc) || acc < 0) {
      $("synthMessage").textContent = "위도·경도·정확도 값을 확인하세요.";
      return;
    }
    state.starting = true;
    updateControls();
    try {
      await ensureConsentAndCollection();
      state.collecting = true;
      state.syntheticMode = true;
      state.latestFix = null;
      renderLocalFix(null);
      const data = await api("/api/v1/elders/" + state.elderId + "/location", {
        method: "POST",
        body: JSON.stringify({ lat: lat, lng: lng, accuracy_m: acc, captured_at: new Date().toISOString(), source: "synthetic" }),
      });
      state.lastLocalSendAtMs = Date.now();
      setNote($("gpsMessage"), "합성 위치를 전송했습니다(실제 GPS 아님). 수집 상태를 유지하므로 중단하려면 ‘전송 중단’을 누르세요.", "ok");
      $("synthMessage").textContent = "합성 위치 1건 전송 완료 · 서버 저장 시각 " + fmtTime(data.received_at_ms);
      await refreshStatus();
    } catch (err) {
      stopLocalOnly();
      setNote($("gpsMessage"), "합성 위치 전송 실패: " + errText(err), "error");
    } finally {
      state.starting = false;
      updateControls();
    }
  }

  // ------------------------------------------------------------ server status
  async function refreshStatus() {
    if (state.pollBusy) return;
    state.pollBusy = true;
    try {
      const data = await api("/api/v1/gps/status?elder_id=" + state.elderId);
      state.status = data;
      state.serverActive = !!data.collection.active;
      if (state.serverConsent !== data.consent.granted) {
        state.serverConsent = !!data.consent.granted;
        if (!state.starting) $("consentCheck").checked = !!data.consent.granted;
      }
      if (state.collecting && !state.starting && !data.collection.active) {
        stopLocalOnly();
        setNote($("gpsMessage"), "서버에서 수집이 중단되어 위치 감시를 멈췄습니다.", "");
      }
      renderStatus(data);
      updateControls();
    } catch (_) {
      setPill($("linkPill"), "서버 연결 끊김", "red");
      $("linkMessage").textContent = "시험 서버에 연결할 수 없습니다. 노트북 서버(8014)와 같은 핫스팟인지 확인하세요.";
    } finally {
      state.pollBusy = false;
    }
  }

  function renderSensor(side) {
    const s = state.status && state.status.sensors ? state.status.sensors[side] : null;
    const suffix = side;
    const stateEl = $("state" + suffix);
    const map = { ok: ["정상", "green"], delayed: ["지연", "amber"], offline: ["끊김", "red"], none: ["없음", "gray"] };
    const st = s && map[s.state] ? map[s.state] : ["없음", "gray"];
    setPill(stateEl, st[0], st[1]);
    if (!s || !s.present) {
      $("device" + suffix).textContent = s && s.device_id ? s.device_id : "—";
      $("seq" + suffix).textContent = "—";
      $("age" + suffix).textContent = "—";
      $("rssi" + suffix).textContent = "—";
      $("rate" + suffix).textContent = "—";
      $("basis" + suffix).textContent = "—";
      $("dup" + suffix).textContent = "—";
      return;
    }
    $("device" + suffix).textContent = s.device_id || "—";
    $("seq" + suffix).textContent = "#" + s.seq;
    $("age" + suffix).textContent = fmtAge(s.age_ms) + " 전";
    $("rssi" + suffix).textContent = s.rssi === null || s.rssi === undefined ? "—" : s.rssi + " dBm";
    $("rate" + suffix).textContent = s.sample_count + "행 · " + (s.rate_ok ? "50Hz 확인" : "간격 주의") + (s.alert ? " · no_motion" : "");
    $("basis" + suffix).textContent = s.time_basis === "ntp" ? "NTP" : (s.time_basis === "receive_time_est" ? "수신 시각(근사)" : (s.time_basis || "—"));
    $("dup" + suffix).textContent = (s.duplicates || 0) + "건";
  }

  function renderStatus(data) {
    $("serverClock").textContent = "서버 시각 " + fmtTime(data.server_ms);
    const cfg = state.config || {};
    const info = cfg.elders && cfg.elders[String(state.elderId)];
    const devices = info && info.devices ? info.devices.join(", ") : "매핑 없음";
    $("targetHint").textContent = "연결 기기: " + devices + " · 시험 서버가 이 대상자의 양발 센서와 스마트폰 위치를 같은 번호로 묶습니다.";

    const link = data.link;
    const linkMap = {
      linked: ["연결됨", "green"],
      no_consent: ["동의 전", "gray"],
      paused: ["수집 중단", "amber"],
      no_sensors: ["센서 없음", "gray"],
      sensors_waiting: ["센서 대기", "amber"],
      location_stale: ["위치 오래됨", "amber"],
    };
    const lm = linkMap[link.state] || ["확인 중", "gray"];
    setPill($("linkPill"), lm[0], lm[1]);
    $("linkMessage").textContent = link.location_basis === "synthetic_test"
      ? "합성 위치(테스트 전용)와 양발 센서가 연결되었습니다. 실제 GPS 위치가 아닙니다."
      : link.message;
    $("skewL").textContent = fmtSkew(link.time_skew_ms ? link.time_skew_ms.L : null);
    $("skewR").textContent = fmtSkew(link.time_skew_ms ? link.time_skew_ms.R : null);
    const basisMap = { consented_location: "동의한 현재 위치", synthetic_test: "합성 위치(테스트)", dong_center: "동 중심(폴백)", none: "없음" };
    $("locationBasis").textContent = basisMap[link.location_basis] || "없음";
    const bases = [];
    if (data.sensors.L && data.sensors.L.present) bases.push(data.sensors.L.time_basis);
    if (data.sensors.R && data.sensors.R.present) bases.push(data.sensors.R.time_basis);
    let skewHint = "시각차 = 위치 측정 시각 − 슬리퍼 마지막 샘플 시각(양발 모두 있을 때 표시).";
    if (bases.some((b) => b === "receive_time_est")) skewHint += " ‘수신 시각(근사)’은 uptime 시계라 서버 도착 시각으로 근사한 값입니다.";
    $("skewHint").textContent = skewHint;

    renderSensor("L");
    renderSensor("R");
    if (link.state === "linked") {
      $("sensorMessage").textContent = "왼발·오른발 모두 " + cfg.sensor_fresh_s + "초 이내 수신 중이며, 위치·동의·수집 상태가 연결되었습니다.";
    } else if (data.sensors.L && data.sensors.R && data.sensors.L.present && data.sensors.R.present && (!data.sensors.L.rate_ok || !data.sensors.R.rate_ok)) {
      $("sensorMessage").textContent = "수신은 되지만 50Hz·1초 묶음 기준(50행, 0.9~1.1초)과 다른 묶음이 있습니다. 펌웨어 전송 간격을 확인하세요.";
    } else {
      $("sensorMessage").textContent = "양발이 모두 수신되고 위치가 최신이면 ‘연결됨’이 됩니다. 각 슬리퍼의 SERVER_URL은 이 서버의 8014 포트를 가리켜야 합니다.";
    }

    const loc = data.location;
    const consent = data.consent.granted;
    const active = data.collection.active;
    let cstate;
    if (!consent) cstate = "동의 전(수집 안 함)";
    else if (!active) cstate = "수집 중단(동의 유지)";
    else cstate = loc.source === "synthetic" ? "합성 테스트 수집 중" : "수집 중";
    $("collectionState").textContent = cstate;
    $("accuracyText").textContent = loc.has_location ? loc.accuracy_m + "m (기준 " + loc.max_accuracy_m + "m 이하)" : "—";
    $("lastCapturedText").textContent = loc.has_location ? fmtTime(loc.captured_at_ms) : "—";
    $("lastSentText").textContent = loc.has_location ? fmtTime(loc.received_at_ms) : "—";
    $("locationAgeText").textContent = loc.has_location
      ? fmtAge(loc.age_ms) + (loc.expired ? " · 만료됨" : loc.fresh ? " · 최신" : " · 오래됨")
      : "—";

    let gpsText, gpsColor;
    if (state.collecting) {
      if (state.syntheticMode) { gpsText = "합성 테스트"; gpsColor = "amber"; }
      else if (loc.has_location && !loc.fresh) { gpsText = "위치 오래됨"; gpsColor = "amber"; }
      else { gpsText = "전송 중"; gpsColor = "green"; }
    } else if (state.serverConsent) {
      if (loc.has_location && loc.stale && active) { gpsText = "위치 오래됨"; gpsColor = "amber"; }
      else { gpsText = "수집 중단"; gpsColor = "amber"; }
    } else {
      gpsText = "동의 전"; gpsColor = "gray";
    }
    setPill($("gpsPill"), gpsText, gpsColor);

    if (consent && active && loc.has_location && !loc.fresh) {
      // 로컬 GPS 메시지가 오류/안내를 표시 중이 아니면 서버 기준 오래된 위치를 알린다.
      if (!$("gpsMessage").textContent) setNote($("gpsMessage"), "저장된 위치가 오래되었습니다(" + fmtAge(loc.age_ms) + " 전). 새 위치 갱신을 기다리거나 전송을 다시 시작하세요.", "");
    }

    // 동의 위치가 준비되면 주변 시설 미리보기를 자동 갱신한다(10초 제한).
    const key = link.location_basis + ":" + (loc.captured_at_ms || 0);
    if ((link.location_basis === "consented_location" || link.location_basis === "synthetic_test") && (Date.now() - state.lastNearbyAt > 10000 || key !== state.lastNearbyKey)) {
      loadNearby(true);
    }
  }

  // ------------------------------------------------------------ nearby preview
  async function loadNearby(auto) {
    if (state.nearbyBusy) return;
    state.nearbyBusy = true;
    try {
      const data = await api("/api/v1/places/nearby?elder_id=" + state.elderId + "&radius_m=1500");
      const basisMap = { consented_location: "동의한 현재 위치 기준", synthetic_test: "합성 위치 기준(테스트 전용)", dong_center: "동 중심 기준(폴백)", none: "위치 기준 없음" };
      $("nearbyBasis").textContent = (basisMap[data.location_basis] || "위치 기준 없음") + " · 반경 " + data.radius_m + "m · " + data.count + "곳 (공개 샘플 데이터)";
      const list = $("nearbyList");
      list.replaceChildren();
      for (const item of data.items) {
        const li = document.createElement("li");
        const top = document.createElement("div");
        top.className = "facility-top";
        const name = document.createElement("span");
        name.className = "facility-name";
        name.textContent = item.name || "이름 없음";
        const dist = document.createElement("span");
        dist.className = "facility-dist";
        dist.textContent = item.distance_m + "m";
        top.append(name, dist);
        const meta = document.createElement("p");
        meta.className = "facility-meta";
        const metaParts = [];
        if (item.address) metaParts.push(item.address);
        if (item.days || item.time) metaParts.push([item.days, item.time].filter(Boolean).join(" · "));
        if (item.phone) metaParts.push(item.phone);
        meta.textContent = metaParts.join(" / ");
        li.append(top, meta);
        list.appendChild(li);
      }
      let msg = "";
      if (!data.items.length) {
        if (data.location_basis === "none") msg = "동의한 최신 위치가 없고 준비된 동 중심 좌표도 없어 조회할 수 없습니다. 위치 전송을 시작하거나 동의 위치를 갱신하세요.";
        else msg = "반경 " + data.radius_m + "m 안에 샘플 공개 시설이 없습니다.";
      } else if (data.location_basis === "consented_location") {
        msg = "동의한 현재 위치를 서버 내부에서만 거리 계산에 사용했습니다. 개인 좌표는 이 목록에 없습니다.";
      } else if (data.location_basis === "synthetic_test") {
        msg = "합성 위치는 테스트 전용입니다. 실제 추천 문맥에는 쓰지 않으며, 이 미리보기 목록에 개인 좌표는 없습니다.";
      } else {
        msg = "동의한 최신 위치가 없어 동 중심 좌표로 폴백했습니다.";
      }
      $("nearbyMessage").textContent = msg;
      state.lastNearbyAt = Date.now();
      const loc = state.status ? state.status.location : null;
      state.lastNearbyKey = state.status ? state.status.link.location_basis + ":" + ((loc && loc.captured_at_ms) || 0) : "";
    } catch (err) {
      if (!auto) $("nearbyMessage").textContent = "주변 시설을 불러오지 못했습니다: " + errText(err);
    } finally {
      state.nearbyBusy = false;
    }
  }

  // ------------------------------------------------------------ elder switch / init
  async function syncForElder(initial) {
    try {
      let data = await api("/api/v1/gps/status?elder_id=" + state.elderId);
      if (data.collection.active) {
        // 새로 연 화면에는 이전 수집 세션이 남아 있을 수 있으므로 서버 수집 상태를 내린다.
        try {
          await api("/api/v1/elders/" + state.elderId + "/location/collection", { method: "POST", body: JSON.stringify({ active: false }) });
          data = await api("/api/v1/gps/status?elder_id=" + state.elderId);
        } catch (_) { /* 상태 표시는 계속 */ }
      }
      state.serverConsent = !!data.consent.granted;
      $("consentCheck").checked = !!data.consent.granted;
      state.status = data;
      renderStatus(data);
      updateControls();
    } catch (err) {
      setPill($("linkPill"), "서버 연결 끊김", "red");
      $("linkMessage").textContent = errText(err);
      updateControls();
    }
  }

  async function applyElder() {
    const raw = $("elderInput").value.trim();
    const id = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isInteger(id) || id < 1 || id > 1000000000) {
      $("targetHint").textContent = "대상자 번호는 1 이상의 정수여야 합니다.";
      return;
    }
    if (state.collecting) await stopFlow(true);
    state.elderId = id;
    state.latestFix = null;
    state.lastAttemptAtMs = 0;
    state.lastLocalSendAtMs = 0;
    state.serverConsent = null;
    state.collecting = false;
    state.syntheticMode = false;
    state.pendingFix = null;
    clearWatch();
    renderLocalFix(null);
    setNote($("gpsMessage"), "", "");
    $("synthMessage").textContent = "";
    $("nearbyList").replaceChildren();
    $("nearbyBasis").textContent = "동의 위치가 유효하면 그 위치 기준, 아니면 준비된 동 중심 기준으로 조회합니다.";
    $("nearbyMessage").textContent = "";
    state.lastNearbyAt = 0;
    state.lastNearbyKey = "";
    try {
      const url = new URL(window.location.href);
      url.searchParams.set("elder", String(id));
      window.history.replaceState(null, "", url.toString());
    } catch (_) { /* ignore */ }
    await syncForElder(false);
  }

  async function init() {
    $("startBtn").addEventListener("click", startFlow);
    $("stopBtn").addEventListener("click", function () { stopFlow(false); });
    $("withdrawBtn").addEventListener("click", withdrawFlow);
    $("synthSendBtn").addEventListener("click", sendSynthetic);
    $("nearbyBtn").addEventListener("click", function () { loadNearby(false); });
    $("applyElderBtn").addEventListener("click", applyElder);
    $("refreshBtn").addEventListener("click", function () { refreshStatus(); });
    $("consentCheck").addEventListener("change", updateControls);
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) return;
      if (state.collecting && !state.syntheticMode && state.watchId !== null) {
        startWatch(); // 화면 잠금/백그라운드 후 돌아오면 새 위치를 다시 요청한다.
        setNote($("gpsMessage"), "화면이 다시 활성화되어 새 위치를 요청합니다.", "ok");
      }
      refreshStatus();
    });

    state.gpsAvailable = !!(window.isSecureContext && navigator.geolocation);
    try {
      state.config = await api("/api/v1/gps/config");
    } catch (err) {
      $("notice").className = "banner danger";
      $("notice").textContent = "시험 서버 설정을 불러오지 못했습니다. 서버(포트 8014)가 실행 중인지 확인하세요.";
      updateControls();
      return;
    }
    const q = new URLSearchParams(window.location.search).get("elder");
    const qid = q && /^\d+$/.test(q) ? Number(q) : null;
    const ids = Object.keys(state.config.elders || {}).map(Number);
    state.elderId = (qid && ids.includes(qid)) ? qid : Number(state.config.default_elder_id) || 9;
    $("elderInput").value = String(state.elderId);
    updateNotice();
    updateControls();
    await syncForElder(true);
    setInterval(function () {
      if (!document.hidden) refreshStatus();
    }, 1000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();

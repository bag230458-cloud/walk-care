/* 효자신 v3 연동 웹 — 앱 부트스트랩·해시 라우터 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;
  const root = document.getElementById("app");

  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [pathPart, queryPart] = raw.split("?");
    const segs = pathPart
      .split("/")
      .filter(Boolean)
      .map((s) => {
        try {
          return decodeURIComponent(s);
        } catch (e) {
          return s;
        }
      });
    const params = {};
    new URLSearchParams(queryPart || "").forEach((v, k) => {
      params[k] = v;
    });
    if (!segs.length || segs[0] === "login") return { name: "login", params };
    if (segs[0] === "elder") return { name: "elder", params };
    if (segs[0] === "guardian") {
      if (segs[1] === "service" && segs[2]) return { name: "guardian", params: { view: "detail", itemId: segs[2] } };
      return { name: "guardian", params: { view: "list" } };
    }
    if (segs[0] === "worker") {
      if (segs[1] === "elder" && segs[2]) return { name: "worker", params: { page: "elder", elderId: segs[2] } };
      if (segs[1] === "case" && segs[2]) return { name: "worker", params: { page: "case", caseId: segs[2] } };
      if (segs[1] === "review") return { name: "worker", params: { page: "review", caseId: segs[2] || null } };
      if (segs[1] === "requests") return { name: "worker", params: { page: "requests" } };
      if (segs[1] === "cases") return { name: "worker", params: { page: "cases" } };
      if (segs[1] === "tools") return { name: "worker", params: { page: "tools" } };
      return { name: "worker", params: { page: "today" } };
    }
    if (segs[0] === "admin") {
      if (segs[1] === "elder" && segs[2]) return { name: "admin", params: { page: "elder", elderId: segs[2] } };
      if (segs[1] === "tools") return { name: "admin", params: { page: "tools" } };
      return { name: "admin", params: { page: "today" } };
    }
    return { name: "login", params };
  }

  function homeFor(role) {
    return HY.ROLE_HOME[role] || "#/login";
  }

  async function mountView(name, route) {
    if (HY.state.view && typeof HY.state.view.destroy === "function") {
      try {
        HY.state.view.destroy();
      } catch (e) {
        /* ignore */
      }
    }
    HY.state.view = null;
    root.innerHTML = "";
    document.body.dataset.role = name;
    const view = HY.views[name];
    if (!view) {
      root.innerHTML = `<div class="fatal-screen"><h1>화면을 찾을 수 없어요</h1><button class="btn btn-primary" onclick="location.hash='#/login'">로그인으로</button></div>`;
      return;
    }
    try {
      const handle = await view.mount(root, route);
      if (handle) {
        handle.routeName = name;
        HY.state.view = handle;
      }
    } catch (err) {
      console.error("view mount error", err);
      root.innerHTML = `<div class="fatal-screen"><h1>화면을 불러오지 못했어요</h1><p>${esc(HY.errorText(err))}</p><button class="btn btn-primary" onclick="location.reload()">다시 시도</button></div>`;
    }
  }

  async function navigate() {
    let route = parseHash();
    HY.state.route = route;
    const account = HY.state.account;
    if (!account) {
      if (route.name !== "login") {
        history.replaceState(null, "", "#/login");
        route = { name: "login", params: {} };
        HY.state.route = route;
      }
      if (HY.state.view && HY.state.view.routeName === "login") return;
      await mountView("login", route);
      return;
    }
    if (route.name === "login") {
      const home = homeFor(account.role);
      history.replaceState(null, "", home);
      return navigate();
    }
    if (route.name !== account.role) {
      const home = homeFor(account.role);
      if (location.hash !== home) {
        history.replaceState(null, "", home);
        return navigate();
      }
      route = { name: account.role, params: {} };
      HY.state.route = route;
    }
    if (HY.state.view && HY.state.view.routeName === route.name && typeof HY.state.view.update === "function") {
      HY.state.view.update(route);
      return;
    }
    await mountView(route.name, route);
  }

  HY.go = function (hash) {
    if (location.hash === hash) navigate();
    else location.hash = hash;
  };

  HY.onLoggedIn = function (account) {
    HY.state.account = account;
    const home = homeFor(account.role);
    if (location.hash === home) navigate();
    else location.hash = home;
  };

  HY.onUnauthorized = function () {
    HY.session.clear();
    HY.state.account = null;
    HY.toast("로그인이 만료되었어요. 다시 로그인해 주세요.", "warn");
    if (location.hash !== "#/login") location.hash = "#/login";
    else navigate();
  };

  HY.logout = function () {
    HY.session.clear();
    HY.state.account = null;
    if (location.hash !== "#/login") location.hash = "#/login";
    else navigate();
  };

  async function boot() {
    window.addEventListener("hashchange", navigate);
    let resizeTimer = null;
    window.addEventListener("resize", () => {
      if (resizeTimer) window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(() => {
        const r = HY.state.route;
        if (!r || !HY.state.view || typeof HY.state.view.update !== "function") return;
        if (r.name === "worker" && r.params && r.params.page === "review") HY.state.view.update(r);
      }, 180);
    });
    try {
      const session = HY.session.get();
      if (session && session.token) {
        HY.state.account = await HY.loadMe();
      }
    } catch (e) {
      HY.session.clear();
      HY.state.account = null;
    }
    if (!HY.state.account) {
      if (location.hash !== "#/login") history.replaceState(null, "", "#/login");
      await navigate();
      return;
    }
    const home = homeFor(HY.state.account.role);
    const parsed = parseHash();
    if (parsed.name !== HY.state.account.role) history.replaceState(null, "", home);
    await navigate();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();

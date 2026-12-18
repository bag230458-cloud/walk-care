from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from simulator import build_packet

SHOT = ROOT / "ml" / "reports" / "screenshots"
SHOT.mkdir(parents=True, exist_ok=True)

ROLES = ("operator", "elder", "guardian")
FIELDS = ("participant", "session", "version", "state", "label", "model", "model_version", "connection", "connection_label")
REQUIRED_CHECKS = (
    "replay_started_and_model_inferred",
    "auto_refresh_operator_changed",
    "operator_has_four_models",
    "elder_shows_model_state",
    "guardian_shows_model_state",
    "three_screens_share_state",
    "connection_loss_detected_in_ui",
    "connection_recovered_in_ui",
    "consultation_draft_preserved_during_polling",
    "latency_all_three_screens_updated",
)


def chrome_path() -> str:
    candidates = sorted(Path.home().glob("Library/Caches/ms-playwright/chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
    if not candidates:
        raise RuntimeError("로컬 Chromium 실행 파일을 찾지 못했습니다.")
    return str(candidates[-1])


def login(page, base, account):
    page.goto(base + "/", wait_until="domcontentloaded")
    page.locator(f'[data-account="{account}"]').click()
    page.wait_for_timeout(1200)


def wait_for_model_text(page, max_sec=15):
    deadline = time.time() + max_sec
    while time.time() < deadline:
        text = page.locator("body").inner_text()
        if ("현재 걷고 있어요" in text or "현재 서 있어요" in text) and "모델별 실시간 추론 비교" in text:
            return True
        page.wait_for_timeout(300)
    return False


def dom_text(scenes: dict, role: str) -> str:
    page = scenes[role]["page"]
    if role == "operator":
        loc = page.locator(".rt-participant-card").filter(has_text="가상 참여자 B").first
    elif role == "elder":
        loc = page.locator('[data-realtime-slot="elder"]').first
    else:
        loc = page.locator('[data-realtime-slot="guardian"]').first
    if loc.count() == 0:
        return ""
    return loc.inner_text()


def collect_view(scenes: dict, role: str) -> dict | None:
    """기존 UI를 수정하지 않고, 브라우저 세션의 /api/realtime 응답과 실제 DOM 텍스트를 함께 읽는다."""
    page = scenes[role]["page"]
    data = page.evaluate("async () => (await fetch('/api/realtime')).json()")
    snap = None
    participant_id = None
    display_name = None
    if role == "operator":
        entry = next((p for p in (data.get("participants") or []) if p.get("participant_id") == "B"), None)
        if entry is not None:
            snap = entry.get("realtime")
            participant_id = entry.get("participant_id")
            display_name = entry.get("display_name")
    elif role == "elder":
        snap = data.get("realtime")
        participant_id = data.get("participant_id") or (snap or {}).get("participant_id")
    else:
        snap = data.get("realtime")
        participant_id = (data.get("participant") or {}).get("id") or (snap or {}).get("participant_id")
    if not snap:
        return None
    display = snap.get("display") or {}
    ml = snap.get("ml") or {}
    model_version = ml.get("model_version") or display.get("model_version") or ""
    version = "|".join([snap.get("session_id") or "", snap.get("last_packet_at") or "", str(snap.get("packet_count", "")), model_version])
    text = dom_text(scenes, role)
    return {
        "participant": participant_id or "",
        "participant_name": display_name or "",
        "session": snap.get("session_id") or "",
        "version": version,
        "state": display.get("state") or "",
        "label": display.get("label") or "",
        "model": snap.get("active_model") or ml.get("model") or "",
        "model_version": model_version,
        "connection": snap.get("connection_status") or "",
        "connection_label": snap.get("connection_label") or "",
        "text": text,
        "visible": {
            "session": bool(snap.get("session_id") and snap.get("session_id") in text),
            "state_label": bool(display.get("label") and display.get("label") in text),
            "model_version": bool(model_version and model_version in text),
            "connection": bool(snap.get("connection_label") and snap.get("connection_label") in text),
        },
    }


def compare_views(views: dict[str, dict] | None) -> tuple[bool, dict]:
    if not views or any(role not in views or not views[role] for role in ROLES):
        return False, {"missing_role": True}
    comparison = {}
    all_equal = True
    for field in FIELDS:
        values = {role: views[role].get(field, "") for role in ROLES}
        equal = len(set(values.values())) == 1
        comparison[field] = {"equal": equal, "values": values}
        all_equal = all_equal and equal
    participant_ok = views["operator"].get("participant") == "B"
    visible_ok = True
    visible_detail = {}
    for role in ROLES:
        vis = views[role].get("visible") or {}
        role_ok = bool(vis.get("state_label") and vis.get("model_version") and vis.get("connection"))
        if role == "operator":
            role_ok = role_ok and bool(vis.get("session"))
        visible_detail[role] = {**vis, "ok": role_ok}
        visible_ok = visible_ok and role_ok
    comparison["participant_B"] = participant_ok
    comparison["visible_fields"] = visible_detail
    comparison["visible_ok"] = visible_ok
    return bool(all_equal and participant_ok and visible_ok), comparison


def wait_for_three_screen_convergence(scenes: dict, max_sec: float = 3.0) -> tuple[bool, dict, dict]:
    deadline = time.time() + max_sec
    last_views = None
    last_cmp: dict = {}
    while time.time() < deadline:
        views = {role: collect_view(scenes, role) for role in ROLES}
        if all(views.values()):
            ok, cmp = compare_views(views)
            last_views, last_cmp = views, cmp
            if ok:
                return True, views, cmp
        time.sleep(0.08)
    return False, last_views or {}, last_cmp


def compact_views(views: dict[str, dict]) -> dict:
    return {role: {k: v for k, v in data.items() if k != "text"} for role, data in views.items() if data}


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    token = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("WALKCARE_DEVICE_TOKEN", "demo-device-token")
    out: dict = {"base_url": base, "ok": False, "checks": {}, "screenshots": [], "required_checks": list(REQUIRED_CHECKS)}
    scenes: dict = {}
    browser = None
    exit_code = 1
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=chrome_path())
            for role, account, viewport in (("operator", "sw_kim", {"width": 1440, "height": 1000}), ("elder", "elder_b", {"width": 1100, "height": 1100}), ("guardian", "guardian_b", {"width": 1100, "height": 1100})):
                ctx = browser.new_context(viewport=viewport)
                page = ctx.new_page()
                login(page, base, account)
                scenes[role] = {"ctx": ctx, "page": page, "account": account}
            operator = scenes["operator"]["page"]
            elder = scenes["elder"]["page"]
            guardian = scenes["guardian"]["page"]

            operator.locator('#replay-card').scroll_into_view_if_needed()
            operator.locator('#replay-speed').select_option("4")
            operator.locator('[data-action="replay-start"]').click()
            if not wait_for_model_text(operator, max_sec=20):
                operator.screenshot(path=str(SHOT / "operator_error.png"), full_page=True)
                raise RuntimeError("운영자 화면에서 모델 추론 결과가 나타나지 않았습니다.")
            out["checks"]["replay_started_and_model_inferred"] = True

            first_text = operator.locator(".realtime-operator-card").inner_text()
            operator.wait_for_timeout(2600)
            second_text = operator.locator(".realtime-operator-card").inner_text()
            out["checks"]["auto_refresh_operator_changed"] = first_text != second_text

            operator.locator('[data-action="replay-pause"]').click()
            operator.wait_for_timeout(250)
            converged, views, comparison = wait_for_three_screen_convergence(scenes, max_sec=2.5)
            state_el = views.get("elder", {}).get("text", "")
            state_gu = views.get("guardian", {}).get("text", "")
            state_op = views.get("operator", {}).get("text", "")
            out["checks"]["operator_has_four_models"] = operator.locator(".rt-model-table tbody tr").count() == 4
            out["checks"]["elder_shows_model_state"] = ("현재 걷고 있어요" in state_el) or ("현재 서 있어요" in state_el)
            out["checks"]["guardian_shows_model_state"] = ("현재 걷고 있어요" in state_gu) or ("현재 서 있어요" in state_gu)
            out["checks"]["three_screens_share_state"] = bool(converged)
            out["three_screen_comparison"] = comparison
            out["three_screen_snapshot"] = compact_views(views)
            out["checks"]["three_screen_texts"] = {"operator_excerpt": state_op[:700], "elder_excerpt": state_el[:500], "guardian_excerpt": state_gu[:500], "session": views.get("elder", {}).get("session"), "version": views.get("elder", {}).get("version")}

            operator.screenshot(path=str(SHOT / "operator_dashboard_replay.png"), full_page=True)
            operator.locator("#replay-card").screenshot(path=str(SHOT / "operator_replay_controls.png"))
            operator.locator(".rt-operator-grid article").nth(1).screenshot(path=str(SHOT / "operator_realtime_models.png"))
            elder.screenshot(path=str(SHOT / "elder_realtime.png"), full_page=True)
            guardian.screenshot(path=str(SHOT / "guardian_realtime.png"), full_page=True)
            out["screenshots"] = [
                "ml/reports/screenshots/operator_dashboard_replay.png",
                "ml/reports/screenshots/operator_replay_controls.png",
                "ml/reports/screenshots/operator_realtime_models.png",
                "ml/reports/screenshots/elder_realtime.png",
                "ml/reports/screenshots/guardian_realtime.png",
            ]

            operator.wait_for_timeout(7500)
            loss_text = operator.locator(".rt-operator-grid article").nth(1).inner_text()
            out["checks"]["connection_loss_detected_in_ui"] = ("연결 끊김" in loss_text) or ("수신 지연" in loss_text)
            operator.screenshot(path=str(SHOT / "operator_connection_lost.png"), full_page=True)
            out["screenshots"].append("ml/reports/screenshots/operator_connection_lost.png")

            operator.locator('[data-action="replay-resume"]').click()
            operator.wait_for_timeout(1800)
            recovered_text = operator.locator(".rt-operator-grid article").nth(1).inner_text()
            out["checks"]["connection_recovered_in_ui"] = ("연결됨" in recovered_text) and (("현재 걷고 있어요" in recovered_text) or ("현재 서 있어요" in recovered_text))
            operator.screenshot(path=str(SHOT / "operator_reconnected.png"), full_page=True)
            out["screenshots"].append("ml/reports/screenshots/operator_reconnected.png")

            operator.locator('[data-action="replay-stop"]').click()
            operator.wait_for_timeout(500)

            operator.locator('[data-action="open-case"]').first.click()
            operator.wait_for_timeout(1000)
            draft_text = "상담 초안 유지 테스트: 요즘 식당까지 가는 길이 불편해지셨나요?"
            operator.locator("#consult-text").fill(draft_text)
            operator.wait_for_timeout(3200)
            out["checks"]["consultation_draft_preserved_during_polling"] = operator.locator("#consult-text").input_value() == draft_text
            operator.screenshot(path=str(SHOT / "operator_consultation_draft_preserved.png"), full_page=True)
            out["screenshots"].append("ml/reports/screenshots/operator_consultation_draft_preserved.png")
            operator.locator('[data-action="back-dashboard"]').first.click()
            operator.wait_for_timeout(1200)

            # API response latency
            sw = requests.Session()
            assert sw.post(base + "/api/login", json={"account_id": "sw_kim"}).status_code == 200
            api_latencies = []
            for _ in range(5):
                t0 = time.perf_counter()
                sw.get(base + "/api/realtime")
                api_latencies.append((time.perf_counter() - t0) * 1000.0)
            out["api_realtime_latency_ms"] = {"mean": sum(api_latencies) / len(api_latencies), "max": max(api_latencies), "samples": api_latencies}

            # End-to-end UI latency: send a fresh 2-second simulator stream to B, then measure server receipt -> visible DOM update.
            device_headers = {"X-Device-Token": token}
            session_id = f"ui-latency-{uuid.uuid4().hex[:8]}"
            pair_id = f"UI-LATENCY-PAIR-{uuid.uuid4().hex[:4]}"
            reg = requests.post(
                base + "/api/sensor/sessions",
                headers=device_headers,
                json={"session_id": session_id, "participant_id": "B", "device_pair_id": pair_id, "source": "sensor_simulator", "wear_state": "worn", "measurement_active": True},
            )
            if reg.status_code != 200:
                raise RuntimeError(f"지연 측정용 세션 등록 실패: {reg.status_code} {reg.text[:200]}")
            # 이전 화면 상태와 다른 라벨이 나오도록 시나리오를 선택한다(연결 끊김 상태면 standing을 목표로 함).
            before_rt = sw.get(base + "/api/realtime").json()
            before_b = next((p for p in before_rt.get("participants", []) if p.get("participant_id") == "B"), None)
            before_state = ((before_b or {}).get("realtime") or {}).get("display", {}).get("state")
            latency_scenario = "normal" if before_state == "standing" else "still"
            out["latency_baseline_state"] = before_state
            out["latency_scenario"] = latency_scenario
            base_ms = (int(time.time() * 1000) // 1000) * 1000
            post_ms = []
            last_resp = None
            for second in range(2):
                for side in ("left", "right"):
                    payload = build_packet(session_id=session_id, participant_id="B", device_pair_id=pair_id, side=side, seq=second, t0_ms=base_ms + second * 1000, scenario=latency_scenario)
                    t0 = time.perf_counter()
                    resp = requests.post(base + "/api/sensor/packets", headers=device_headers, json=payload)
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    if resp.status_code != 200:
                        raise RuntimeError(f"지연 측정용 패킷 전송 실패: {resp.status_code} {resp.text[:200]}")
                    post_ms.append(elapsed)
                    last_resp = resp.json()
            snapshot = last_resp["snapshot"]
            ml = snapshot.get("ml") or {}
            display = snapshot.get("display") or {}
            target_version = "|".join([session_id, snapshot.get("last_packet_at") or "", str(snapshot.get("packet_count", "")), ml.get("model_version") or ""])
            target_label = display.get("label") or ""
            target_connection_label = snapshot.get("connection_label") or ""
            target_model_version = ml.get("model_version") or ""
            server_received_ms = int(last_resp["server_received_at_ms"])
            pending = set(ROLES)
            display_latency_ms: dict[str, float | None] = {role: None for role in ROLES}
            dom_snapshot: dict[str, dict] = {}
            deadline = time.time() + 8.0
            while pending and time.time() < deadline:
                now_ms = time.time() * 1000.0
                for role in list(pending):
                    text = dom_text(scenes, role)
                    if target_label and target_connection_label and target_model_version and target_label in text and target_connection_label in text and target_model_version in text:
                        display_latency_ms[role] = now_ms - server_received_ms
                        dom_snapshot[role] = {"visible": True, "target_label": target_label, "target_connection_label": target_connection_label, "target_model_version": target_model_version}
                        pending.remove(role)
                if pending:
                    time.sleep(0.03)
            out["latency"] = {
                "note": "server_received_at_ms는 패킷 수신 직후 서버 시각, 화면 반영은 각 브라우저 DOM에 목표 상태 라벨·연결 라벨·모델 버전이 실제 표시된 시점. 1초 polling 때문에 화면 반영 지연은 polling 대기 시간을 포함한다.",
                "session_id": session_id,
                "target_version": target_version,
                "target_state": display.get("state"),
                "target_label": target_label,
                "server_received_at_ms": server_received_ms,
                "server_packet_processing_ms": last_resp.get("server_processing_ms"),
                "api_packet_post_ms_samples": post_ms,
                "api_packet_post_ms_mean": sum(post_ms) / len(post_ms),
                "api_realtime_get_ms_mean": out["api_realtime_latency_ms"]["mean"],
                "api_realtime_get_ms_max": out["api_realtime_latency_ms"]["max"],
                "server_receive_to_browser_dom_ms": display_latency_ms,
                "browser_dom_snapshot": dom_snapshot,
                "all_three_updated": len(pending) == 0,
            }
            out["checks"]["latency_all_three_screens_updated"] = len(pending) == 0
            out["last_snapshot_active_model"] = snapshot.get("active_model")
            out["last_snapshot_last_inference_ms"] = ml.get("inference_ms")
            out["model_inference_ms"] = {k: v.get("inference_ms") for k, v in (snapshot.get("ml_models") or {}).items()}
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            if browser is not None:
                for scene in scenes.values():
                    try:
                        scene["ctx"].close()
                    except Exception:
                        pass
                browser.close()
        except Exception:
            pass
        failed = [name for name in REQUIRED_CHECKS if not out["checks"].get(name)]
        out["failed_required_checks"] = failed
        out["ok"] = bool(not failed and "error" not in out)
        (SHOT / "ui_verification.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        printable = {k: v for k, v in out.items() if k != "checks"} | {"checks": {k: v for k, v in out["checks"].items() if k != "three_screen_texts"}}
        print(json.dumps(printable, ensure_ascii=False, indent=2))
        exit_code = 0 if out["ok"] else 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

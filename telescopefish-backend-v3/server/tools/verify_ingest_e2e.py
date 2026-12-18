#!/usr/bin/env python3
"""Isolated HTTP E2E verification for v3 slipper ingest -> /live query.

SYNTHETIC TEST SIGNAL ONLY — separate from real device measurements.
Requires a dedicated isolated server/schema; never run against the shared presentation DB.
Passwords/device keys are read from environment variables and never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request


def request(method: str, url: str, payload: dict | None = None, headers: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json"} if payload is not None else {}
    req_headers.update(headers or {})
    request_obj = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(request_obj, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


def parse_keys(raw: str) -> dict[str, str]:
    out = {}
    for item in raw.split(","):
        if ":" in item:
            device_id, key = item.strip().split(":", 1)
            if device_id and key:
                out[device_id] = key
    return out


def synthetic_batch(device_id: str, side: str, boot: int, seq: int, t0_ms: int, peak: int = 1800) -> dict:
    samples = [[i * 20, 0, 0, 4096, 0, 0, 0, 200, 100] for i in range(50)]
    samples[4][7] = peak
    events = [{"type": "heel_strike", "t": 100}, {"type": "ball_load", "t": 200}, {"type": "toe_off", "t": 700}]
    return {
        "device_id": device_id,
        "side": side,
        "fw": "synthetic-test",
        "boot": boot,
        "hz": 50,
        "seq": seq,
        "t0_ms": t0_ms,
        "clock": "ntp",
        "rssi": -50,
        "samples": samples,
        "events": events,
        "minute": None,
        "alert": None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8199/api/v1")
    parser.add_argument("--elder", type=int, default=9)
    parser.add_argument("--username", default="worker1")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    keys = parse_keys(os.environ.get("DEVICE_KEYS", ""))
    password = os.environ.get("DEMO_PASSWORD", "")
    if not keys.get("SL01-L") or not keys.get("SL01-R") or not password:
        print(json.dumps({"ok": False, "error": "missing DEVICE_KEYS or DEMO_PASSWORD env"}))
        return 2

    checks: dict[str, object] = {"synthetic": True, "url": base}

    def check(name: str, condition: bool, detail=None) -> None:
        checks[name] = {"ok": bool(condition), "detail": detail}

    status, health = request("GET", f"{base}/health")
    check("health", status == 200 and health.get("ok") is True, health)

    status, login = request("POST", f"{base}/auth/login", {"username": args.username, "password": password})
    token = login.get("token") if isinstance(login, dict) else None
    check("worker_login", status == 200 and bool(token))
    auth = {"Authorization": f"Bearer {token}"}

    live_url = f"{base}/elders/{args.elder}/live"
    status, live0 = request("GET", live_url, headers=auth)
    check("live_initial", status == 200 and live0.get("L") is None and live0.get("R") is None and live0.get("received_at") is None, {k: live0.get(k) for k in ("hz", "window_s", "source", "received_at", "L", "R", "deviation")})

    t0 = int(time.time() * 1000) - 980
    left = synthetic_batch("SL01-L", "L", 777001, 1, t0, peak=1500)
    status, wrong = request("POST", f"{base}/ingest/batch", left, {"X-Device-Key": "wrong-key"})
    check("auth_wrong_key_401", status == 401)
    status, missing = request("POST", f"{base}/ingest/batch", left)
    check("auth_missing_key_401", status == 401)

    status, stored = request("POST", f"{base}/ingest/batch", left, {"X-Device-Key": keys["SL01-L"]})
    check("left_stored", status == 200 and stored.get("stored") is True and stored.get("duplicate") is False, stored)
    status, dup = request("POST", f"{base}/ingest/batch", left, {"X-Device-Key": keys["SL01-L"]})
    check("duplicate_true", status == 200 and dup.get("stored") is True and dup.get("duplicate") is True, dup)

    status, live1 = request("GET", live_url, headers=auth)
    check("partial_one_side", status == 200 and live1.get("L") is not None and live1.get("R") is None and live1.get("received_at"), {"source": live1.get("source"), "L_len": len((live1.get("L") or {}).get("heel", [])), "R": live1.get("R"), "max_heel": max((live1.get("L") or {}).get("heel") or [0]), "deviation": live1.get("deviation")})

    right = synthetic_batch("SL01-R", "R", 777002, 1, t0, peak=1600)
    status, right_resp = request("POST", f"{base}/ingest/batch", right, {"X-Device-Key": keys["SL01-R"]})
    check("right_stored", status == 200 and right_resp.get("stored") is True, right_resp)
    status, live2 = request("GET", live_url, headers=auth)
    check("both_sides", status == 200 and live2.get("L") is not None and live2.get("R") is not None, {"L": live2.get("L") is not None, "R": live2.get("R") is not None})

    # Stop sending: after 3s without new rows both sides must be null, received_at stays as last receipt.
    time.sleep(3.3)
    status, live3 = request("GET", live_url, headers=auth)
    check("stale_both_null", status == 200 and live3.get("L") is None and live3.get("R") is None and live3.get("received_at") is not None, {"L": live3.get("L"), "R": live3.get("R"), "received_at": live3.get("received_at")})

    # Recover with new seq and poll 1s apart to confirm /live updates.
    updated = []
    for step in (2, 3):
        t_send = int(time.time() * 1000) - 980
        peak = 2000 + step * 500
        for device_id, side, boot in (("SL01-L", "L", 777001), ("SL01-R", "R", 777002)):
            payload = synthetic_batch(device_id, side, boot, step, t_send, peak=peak)
            status, resp = request("POST", f"{base}/ingest/batch", payload, {"X-Device-Key": keys[device_id]})
            if status != 200 or not resp.get("stored"):
                check(f"recover_store_{side}_{step}", False, resp)
        status, live = request("GET", live_url, headers=auth)
        updated.append(
            {
                "step": step,
                "received_at": live.get("received_at"),
                "L_max": max((live.get("L") or {}).get("heel") or [0]),
                "R_max": max((live.get("R") or {}).get("heel") or [0]),
            }
        )
        time.sleep(1.05)
    ok_recover = (
        len(updated) == 2
        and updated[0]["L_max"] > 0 and updated[0]["R_max"] > 0
        and updated[0]["L_max"] != updated[1]["L_max"]
        and updated[0]["received_at"] != updated[1]["received_at"]
    )
    check("recover_and_1s_refresh", ok_recover, updated)

    all_ok = all(isinstance(v, dict) and v.get("ok") for v in checks.values() if isinstance(v, dict))
    output = {"ok": all_ok, "note": "SYNTHETIC TEST DATA ONLY — NOT REAL DEVICE MEASUREMENTS", "checks": checks}
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

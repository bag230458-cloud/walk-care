#!/usr/bin/env python3
"""SYNTHETIC TEST SIGNAL ONLY — not real device measurements.

Sends v3 slipper batches (9-column samples, 50Hz, 1s) to POST /api/v1/ingest/batch.
Device keys are read from the DEVICE_KEYS environment variable, never CLI args.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request

BANNER = "SYNTHETIC TEST DATA — NOT MEASURED ON A REAL SLIPPER"
MODES = {
    "walk": (1100, 650),
    "slow": (1700, 1100),
    "stand": (0, 0),
    "tilt": (0, 0),
}


def parse_keys(raw: str) -> dict[str, str]:
    out = {}
    for item in raw.split(","):
        if ":" in item:
            device_id, key = item.strip().split(":", 1)
            if device_id and key:
                out[device_id] = key
    return out


def build_events(mode: str, second_index: int, t0_ms: int) -> list[dict]:
    period, stance = MODES[mode]
    if period == 0:
        return []
    events = []
    for k in range(second_index - 2, second_index + 3):
        if k < 0:
            continue
        heel = k * period + 200
        for kind, abs_ms in (("heel_strike", heel), ("ball_load", heel + 100), ("toe_off", heel + stance)):
            rel = abs_ms - second_index * 1000
            if 0 <= rel <= 999:
                events.append({"type": kind, "t": rel})
    return sorted(events, key=lambda item: item["t"])


def build_batch(device_id: str, side: str, boot: int, seq: int, mode: str, t0_ms: int) -> dict:
    period, stance = MODES[mode]
    second_index = seq - 1
    samples = []
    for i in range(50):
        t = i * 20
        abs_ms = second_index * 1000 + t
        loading = period > 0 and (abs_ms % period) < stance
        if mode == "stand":
            heel, ball = 1600, 1300
        elif loading:
            heel = 1800 if (abs_ms % period) < max(150, stance // 3) else 900
            ball = 1200
        else:
            heel, ball = 120, 80
        ax = 20 if loading else 0
        ay = 0
        az = 4096
        gx = 40 if loading else 0
        gy = 0
        gz = 0
        samples.append([t, ax, ay, az, gx, gy, gz, heel, ball])
    minute = None
    if seq % 60 == 0:
        minute = {
            "start_ms": t0_ms - 59_000,
            "steps": 54 if mode in ("walk", "slow") else 0,
            "still_s": 0 if mode in ("walk", "slow") else 60,
            "worn": mode in ("walk", "slow", "stand"),
        }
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
        "events": build_events(mode, second_index, t0_ms),
        "minute": minute,
        "alert": None,
    }


def post_json(url: str, payload: dict, key: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Device-Key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body}


def main() -> int:
    parser = argparse.ArgumentParser(description=BANNER)
    parser.add_argument("--url", default="http://127.0.0.1:8013/api/v1/ingest/batch")
    parser.add_argument("--sides", default="LR")
    parser.add_argument("--mode", choices=sorted(MODES), default="walk")
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--boot", type=int, default=424242)
    parser.add_argument("--realtime", action="store_true")
    args = parser.parse_args()
    print(BANNER)
    keys = parse_keys(os.environ.get("DEVICE_KEYS", ""))
    targets = [(f"SL01-{side}", side) for side in args.sides.upper() if f"SL01-{side}" in keys]
    if not targets:
        print("no SL01-L/SL01-R device keys in DEVICE_KEYS")
        return 2
    start_ms = int(time.time() * 1000)
    for seq in range(1, args.seconds + 1):
        for device_id, side in targets:
            t0_ms = start_ms + (seq - 1) * 1000
            status, body = post_json(args.url, build_batch(device_id, side, args.boot, seq, args.mode, t0_ms), keys[device_id])
            print(json.dumps({"synthetic": True, "device_id": device_id, "seq": seq, "status": status, "body": body}, ensure_ascii=False))
        if args.realtime and seq < args.seconds:
            time.sleep(1.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

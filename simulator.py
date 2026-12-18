from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

SCENARIOS = (
    "normal",
    "slow",
    "still",
    "seated",
    "one_side_missing",
    "transmission_stop",
    "recovery",
    "left_right_diff",
)


def _profile(abs_ms: int, side: str, scenario: str) -> tuple[float, float, float, float, float, float, float, float, float]:
    gravity = 9.80665
    side_phase = 0.0 if side == "left" else math.pi
    t_sec = abs_ms / 1000.0
    if scenario in ("still", "seated"):
        if scenario == "still":
            heel = ball = 0.8
        elif 200 <= (abs_ms % 1000) < 500:
            heel = ball = 0.8
        else:
            heel = ball = 0.0
        ax = 0.03 * math.sin(2 * math.pi * 1.7 * t_sec + side_phase)
        ay = 0.02 * math.cos(2 * math.pi * 2.3 * t_sec + side_phase)
        az = gravity + 0.02 * math.sin(2 * math.pi * 0.9 * t_sec + side_phase)
        gx = 0.02 + 0.012 * math.sin(2 * math.pi * 1.1 * t_sec + side_phase)
        gy = 0.01 * math.cos(2 * math.pi * 1.4 * t_sec + side_phase)
        gz = 0.008 * math.sin(2 * math.pi * 2.0 * t_sec)
        return ax, ay, az, heel, ball, gx, gy, gz, 0.0
    if scenario == "left_right_diff" and side == "right":
        return 0.02 * math.sin(2 * math.pi * 1.2 * t_sec + side_phase), 0.0, gravity, 0.15, 0.15, 0.03, 0.01, 0.005, 0.0

    slow = scenario == "slow"
    cycle = 2000 if slow else 1000
    offset = 100 if side == "left" else (1100 if slow else 600)
    phase = (abs_ms - offset) % cycle
    gyro_amp = 6.0
    acc_amp = 10.0
    if phase < 100:
        heel = ball = 0.0
        gyro_mag = 0.8 * gyro_amp
    elif phase < 160:
        heel, ball, gyro_mag = 0.8, 0.4, 0.9 * gyro_amp
    elif phase < 260:
        heel, ball, gyro_mag = 0.4, 0.8, gyro_amp
    elif phase < 360:
        heel, ball, gyro_mag = 0.4, 0.8, 0.7 * gyro_amp
    else:
        heel = ball = 0.0
        gyro_mag = 0.55 * gyro_amp
    gait_hz = 0.5 if slow else 1.0
    ax = acc_amp * math.sin(2 * math.pi * gait_hz * t_sec + side_phase) + 0.3 * math.sin(2 * math.pi * 7.0 * t_sec)
    ay = 0.7 * acc_amp * math.cos(2 * math.pi * gait_hz * t_sec + side_phase)
    az = gravity + 0.8 * acc_amp * math.sin(4 * math.pi * gait_hz * t_sec + side_phase)
    gx = gyro_mag
    gy = 0.5 * gyro_mag * math.sin(2 * math.pi * gait_hz * t_sec + side_phase)
    gz = 0.3 * gyro_mag
    return ax, ay, az, heel, ball, gx, gy, gz, 0.0

def build_packet(
    *,
    session_id: str,
    participant_id: str,
    device_pair_id: str,
    side: str,
    seq: int,
    t0_ms: int,
    scenario: str,
) -> dict[str, Any]:
    rows = []
    device_id = f"esp32c3-{session_id}-{side}"
    for rel_ms in range(0, 1000, 20):
        abs_ms = t0_ms + rel_ms
        ax, ay, az, heel, ball, gx, gy, gz, _ = _profile(abs_ms, side, scenario)
        rows.append([rel_ms, heel, ball, None, None, ax, ay, az, gx, gy, gz])
    return {
        "format_version": "v1",
        "session_id": session_id,
        "device_pair_id": device_pair_id,
        "participant_id": participant_id,
        "side": side,
        "device_id": device_id,
        "boot_id": "sim-boot-001",
        "seq": seq,
        "t0_ms": t0_ms,
        "rows": rows,
    }


class ApiClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token = token

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Device-Token": self.token,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                detail = json.loads(body).get("error", {})
                message = detail.get("message") or body
            except json.JSONDecodeError:
                message = body
            raise RuntimeError(f"HTTP {exc.code}: {message}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"서버 연결 실패: {exc.reason}") from exc


def _schedule(args: argparse.Namespace) -> list[tuple[float, bool]]:
    if args.scenario == "transmission_stop":
        return [(float(i), True) for i in range(max(1, args.send_seconds))]
    if args.scenario == "recovery":
        send_times = [0.0, 1.0, 2.0, 6.0, 7.0, 8.0]
        return [(t, True) for t in send_times] + [(3.0, False), (4.0, False), (5.0, False)]
    return [(float(i), True) for i in range(max(1, args.seconds))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="가상 슬리퍼 v1 원시 데이터를 서버 API로 전송하는 시뮬레이터")
    parser.add_argument("--base-url", default=os.environ.get("WALKCARE_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.environ.get("WALKCARE_DEVICE_TOKEN", ""))
    parser.add_argument("--participant", default="B")
    parser.add_argument("--device-pair", default=None)
    parser.add_argument("--session-id", default=None)
    parser.add_argument("--scenario", choices=SCENARIOS, default="normal")
    parser.add_argument("--seconds", type=int, default=12, help="일반 시나리오 전송 시간(초)")
    parser.add_argument("--send-seconds", type=int, default=2, help="전송 중단 시나리오의 전송 시간(초)")
    parser.add_argument("--hold-seconds", type=int, default=8, help="전송 중단 후 대기 시간(초)")
    parser.add_argument("--wear-state", choices=("worn", "not_worn", "unconfirmed"), default="worn")
    args = parser.parse_args(argv)

    if not args.token:
        print("WALKCARE_DEVICE_TOKEN 또는 --token 이 필요합니다. (값은 출력하지 않습니다)", file=sys.stderr)
        return 2
    session_id = args.session_id or f"sim-{args.participant}-{int(time.time())}"
    device_pair_id = args.device_pair or f"SIM-PAIR-{args.participant}"
    client = ApiClient(args.base_url, args.token)
    try:
        client.post(
            "/api/sensor/sessions",
            {
                "session_id": session_id,
                "participant_id": args.participant,
                "device_pair_id": device_pair_id,
                "source": "sensor_simulator",
                "measurement_active": True,
                "wear_state": args.wear_state,
                "closed": False,
            },
        )
    except RuntimeError as exc:
        print(f"세션 등록 실패: {exc}", file=sys.stderr)
        return 1
    print(f"[simulator] scenario={args.scenario} participant={args.participant} pair={device_pair_id} session={session_id}")
    print("[simulator] raw v1 packets are sent to /api/sensor/packets (not daily observations)")

    schedule = sorted(_schedule(args))
    start_base_ms = (int(time.time() * 1000) // 1000) * 1000
    start_mono = time.monotonic()
    seq = {"left": 0, "right": 0}
    try:
        for at_second, should_send in schedule:
            delay = at_second - (time.monotonic() - start_mono)
            if delay > 0:
                time.sleep(delay)
            if not should_send:
                print(f"[simulator] t={at_second:.0f}s no packets (전송 중단)")
                continue
            t0_ms = start_base_ms + int(round(at_second)) * 1000
            sides = ["left"] if args.scenario == "one_side_missing" else ["left", "right"]
            sent = []
            for side in sides:
                packet = build_packet(
                    session_id=session_id,
                    participant_id=args.participant,
                    device_pair_id=device_pair_id,
                    side=side,
                    seq=seq[side],
                    t0_ms=t0_ms,
                    scenario=args.scenario,
                )
                try:
                    result = client.post("/api/sensor/packets", packet)
                except RuntimeError as exc:
                    print(f"패킷 전송 실패(side={side}): {exc}", file=sys.stderr)
                    return 1
                seq[side] += 1
                sent.append(f"{side}:{packet['seq']}:{'ok' if result.get('accepted') else 'dup/conflict'}")
            print(f"[simulator] t={at_second:.0f}s sent {' '.join(sent)}")
        if args.scenario == "transmission_stop" and args.hold_seconds > 0:
            print(f"[simulator] no packets for {args.hold_seconds}s (연결 지연/끊김 확인)")
            time.sleep(args.hold_seconds)
    except KeyboardInterrupt:
        print("\n[simulator] stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

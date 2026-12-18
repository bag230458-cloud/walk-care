"""장시간 가속 시뮬레이션: 증분 처리 vs 전체 재계산 기준 성능·상태 크기 비교.

실제 하드웨어 실측이 아니라 합성 시뮬레이터 패킷을 가속 전송한 측정이다.
"""
from __future__ import annotations

import argparse
import json
import math
import resource
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import realtime, sensor_incremental
from app.service import WalkCareService
from simulator import build_packet

MODEL_DIR = ROOT / "ml" / "models"
OUT = ROOT / "ml" / "experiments" / "performance"
BASE_MS = 1_700_000_000_000


def rss_mb() -> float:
    value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return value / (1024.0 * 1024.0) if sys.platform == "darwin" else value / 1024.0


def pctl(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return float(ordered[min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1))))) ])


def summarize_times(times_ms: list[float], packets_per_chunk: int):
    total = len(times_ms)
    chunks = []
    for start in range(0, total, packets_per_chunk):
        part = times_ms[start : start + packets_per_chunk]
        if part:
            chunks.append({"packet_from": start + 1, "packet_to": start + len(part), "mean_ms": sum(part) / len(part), "p95_ms": pctl(part, 0.95), "max_ms": max(part)})
    return {
        "packets": total,
        "mean_ms": sum(times_ms) / total if total else None,
        "median_ms": pctl(times_ms, 0.50),
        "p95_ms": pctl(times_ms, 0.95),
        "max_ms": max(times_ms) if times_ms else None,
        "chunks": chunks,
    }


def worker_incremental(seconds: int) -> dict:
    tmp = tempfile.mkdtemp(prefix="walkcare-perf-")
    db_path = Path(tmp) / "perf.db"
    svc = WalkCareService(db_path, device_token="perf", model_dir=MODEL_DIR)
    svc.initialize()
    session_id = "perf-inc"
    pair = "PERF-PAIR"
    svc.register_sensor_session(
        {
            "session_id": session_id,
            "participant_id": "B",
            "device_pair_id": pair,
            "source": "sensor_simulator",
            "wear_state": "worn",
            "measurement_active": True,
        }
    )
    rebuild = {"n": 0}
    original_rebuild = svc._rebuild_sensor_state

    def counted(*args, **kwargs):
        rebuild["n"] += 1
        return original_rebuild(*args, **kwargs)

    svc._rebuild_sensor_state = counted
    times: list[float] = []
    state_sizes: list[dict] = []
    packets_per_chunk = 120  # 60초(양발 2패킷/초)
    try:
        for sec in range(seconds):
            for side in ("left", "right"):
                payload = build_packet(session_id=session_id, participant_id="B", device_pair_id=pair, side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal")
                t0 = time.perf_counter()
                svc.ingest_sensor_packet(payload)
                times.append((time.perf_counter() - t0) * 1000.0)
            if (sec + 1) % 60 == 0:
                with svc._read() as conn:
                    row = conn.execute("SELECT LENGTH(state_json) AS n, state_json FROM sensor_session_state WHERE session_id=?", (session_id,)).fetchone()
                    state = json.loads(row["state_json"])
                state_sizes.append(
                    {
                        "seconds": sec + 1,
                        "state_json_bytes": int(row["n"]),
                        "tail_windows": len(state.get("tail_windows") or {}),
                        "feature_buffer_left": len((state.get("feature_series") or {}).get("left") or []),
                        "pressure_buffer_left": len((state.get("pressure_series") or {}).get("left") or []),
                        "minute_buckets": len(state.get("minute_buckets") or {}),
                    }
                )
        snap = svc.get_sensor_session_snapshot(session_id)
        db_bytes = db_path.stat().st_size if db_path.exists() else 0
        result = {
            "mode": "incremental",
            "simulated_seconds": seconds,
            "model_dir_used": True,
            "rebuild_calls": rebuild["n"],
            "processing_ms": summarize_times(times, 60),
            "state_sizes": state_sizes,
            "final": {
                "steps_total": snap["steps"]["total"],
                "valid_seconds": snap["valid_seconds"],
                "window_count": snap["window_count"],
                "packet_count": snap["packet_count"],
                "quality": snap["quality"],
                "display_state": snap["display"]["state"],
                "db_file_bytes": db_bytes,
                "peak_rss_mb": rss_mb(),
            },
        }
    finally:
        svc.close()
        shutil.rmtree(tmp, ignore_errors=True)
    return result


def worker_full(seconds: int) -> dict:
    # 기존 전체 재계산 방식(패킷마다 전체 sensor_packets를 다시 평가)의 CPU 비용 추정.
    tmp = tempfile.mkdtemp(prefix="walkcare-full-")
    db_path = Path(tmp) / "perf.db"
    svc = WalkCareService(db_path, device_token="perf", model_dir=MODEL_DIR)
    svc.initialize()
    session_id = "perf-full"
    pair = "PERF-FULL-PAIR"
    svc.register_sensor_session(
        {
            "session_id": session_id,
            "participant_id": "B",
            "device_pair_id": pair,
            "source": "sensor_simulator",
            "wear_state": "worn",
            "measurement_active": True,
        }
    )
    packets: list[dict] = []
    times: list[float] = []
    now = "2026-12-18T00:00:00+00:00"
    try:
        for sec in range(seconds):
            for side in ("left", "right"):
                raw = build_packet(session_id=session_id, participant_id="B", device_pair_id=pair, side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal")
                packets.append(
                    {
                        "session_id": session_id,
                        "side": side,
                        "device_id": raw["device_id"],
                        "boot_id": raw["boot_id"],
                        "seq": sec,
                        "t0_ms": raw["t0_ms"],
                        "device_pair_id": pair,
                        "rows_json": json.dumps(raw["rows"]),
                        "wear_state": "worn",
                        "measuring": 1,
                        "meta_json": "{}",
                    }
                )
                session = {
                    "session_id": session_id,
                    "participant_id": "B",
                    "device_pair_id": pair,
                    "source": "sensor_simulator",
                    "measurement_active": 1,
                    "wear_state": "worn",
                    "closed": 0,
                    "packet_count": len(packets),
                    "duplicate_count": 0,
                    "conflict_count": 0,
                    "last_packet_at": now,
                    "replay_source": "",
                    "replay_file": "",
                    "replay_participant_id": "",
                }
                calibration = {"required": False, "status": "simulation", "label": "시뮬레이터 · 실측 보정 아님", "sides": {}, "note": ""}
                t0 = time.perf_counter()
                realtime.evaluate_session(session, packets, ml_runner=svc.model_runner, model_runtime=svc.model_runtime, calibration=calibration)
                times.append((time.perf_counter() - t0) * 1000.0)
        result = {
            "mode": "full_recompute_baseline",
            "simulated_seconds": seconds,
            "model_dir_used": True,
            "processing_ms": summarize_times(times, 60),
            "final": {"packet_list_len": len(packets), "peak_rss_mb": rss_mb()},
        }
    finally:
        svc.close()
        shutil.rmtree(tmp, ignore_errors=True)
    return result


def run_worker(mode: str, seconds: int) -> dict:
    cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", mode, str(seconds)]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=True)
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", choices=("incremental", "full"), default=None)
    parser.add_argument("seconds", nargs="?", type=int, default=0)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.worker == "incremental":
        print(json.dumps(worker_incremental(args.seconds), ensure_ascii=False))
        return 0
    if args.worker == "full":
        print(json.dumps(worker_full(args.seconds), ensure_ascii=False))
        return 0
    incremental_results = []
    for sec in (60, 120, 240, 480, 900):
        print(f"[perf] incremental {sec}s...", flush=True)
        incremental_results.append(run_worker("incremental", sec))
    full_results = []
    for sec in (30, 60, 120, 240):
        print(f"[perf] full baseline {sec}s...", flush=True)
        full_results.append(run_worker("full", sec))
    payload = {
        "note": "합성 시뮬레이터 가속 전송(양발 2패킷/초) 기준. 실제 아두이노·네트워크 실측 아님. full_recompute_baseline은 패킷마다 전체 패킷 목록을 evaluate_session으로 다시 평가한 기존 방식의 CPU 비용 추정(DB 쓰기 제외).",
        "incremental": incremental_results,
        "full_recompute_baseline": full_results,
    }
    (OUT / "long_run_incremental.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = []
    for group, key in ((incremental_results, "incremental"), (full_results, "full_baseline")):
        for item in group:
            rows.append(
                {
                    "mode": key,
                    "simulated_seconds": item["simulated_seconds"],
                    "packets": item["processing_ms"]["packets"],
                    "mean_ms": item["processing_ms"]["mean_ms"],
                    "p95_ms": item["processing_ms"]["p95_ms"],
                    "max_ms": item["processing_ms"]["max_ms"],
                    "state_json_bytes": (item.get("state_sizes") or [{}])[-1].get("state_json_bytes"),
                    "peak_rss_mb": item["final"].get("peak_rss_mb"),
                    "steps_total": item["final"].get("steps_total"),
                }
            )
    import csv

    with (OUT / "long_run_incremental.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

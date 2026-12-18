from __future__ import annotations

import math
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.signal import butter, sosfilt

from .imu_contract import IMU_SOURCE_FS_HZ, IMU_TARGET_FS_HZ

USECOLS = [
    "Timestamp", "Activity",
    "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1",
    "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2",
]
SOS = butter(4, 20.0, btype="low", fs=80.0, output="sos")
ACTIVITY_LABELS = {0: "standing", 1: "walking", 2: "stairs_up", 3: "stairs_down", 4: "elevator_up", 5: "elevator_down"}


class ReplayController:
    def __init__(self, service: Any):
        self.service = service
        self.root = Path(__file__).resolve().parent.parent
        self.data_root = self.root / "ml" / "data" / "raw" / "SIMUL-dataset-master" / "data" / "by-person"
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stop_event = threading.Event()
        self._status: dict[str, Any] = {
            "state": "idle",
            "session_id": None,
            "participant_id": None,
            "simul_participant_id": None,
            "file": None,
            "speed": 1.0,
            "tick": 0,
            "total_ticks": 0,
            "current_time_sec": 0.0,
            "evaluation_label": None,
            "started_at": None,
            "ended_at": None,
            "last_error": None,
            "evaluation_note": "정답 라벨은 모델 입력에 사용하지 않고 재생 평가용으로만 표시",
        }

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def catalog(self) -> dict[str, Any]:
        if not self.data_root.is_dir():
            return {"participants": [], "note": "SIMUL 원본 데이터가 없습니다. ml/data/download_simul.sh를 실행해 주세요."}
        participants = []
        for pdir in sorted(self.data_root.iterdir(), key=lambda p: int(p.name) if p.name.isdigit() else 10**9):
            if not pdir.is_dir() or not pdir.name.isdigit():
                continue
            files = [p.name for p in sorted(pdir.glob("*.csv"))]
            if files:
                participants.append({"participant_id": int(pdir.name), "files": files})
        return {"participants": participants, "source_label": "SIMUL 공개 데이터 (IMU 전용, 압력 없음)"}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _causal_resample(self, data: np.ndarray) -> np.ndarray:
        filtered = sosfilt(SOS, data, axis=0)
        n_out = int(math.floor((len(filtered) - 1) * IMU_TARGET_FS_HZ / IMU_SOURCE_FS_HZ)) + 1
        out = np.empty((n_out, data.shape[1]), dtype=np.float64)
        for k in range(n_out):
            u = k * float(IMU_SOURCE_FS_HZ) / float(IMU_TARGET_FS_HZ)
            i0 = int(math.floor(u))
            frac = u - i0
            out[k] = filtered[0] if i0 == 0 else filtered[i0] + frac * (filtered[i0] - filtered[i0 - 1])
        return out

    def _load_file(self, path: Path) -> dict[str, np.ndarray]:
        df = pd.read_csv(path, usecols=USECOLS, skipinitialspace=True)
        arrays = {
            "accel_left": df[["AccelX_1", "AccelY_1", "AccelZ_1"]].to_numpy(dtype=float),
            "gyro_left": df[["GyroX_1", "GyroY_1", "GyroZ_1"]].to_numpy(dtype=float),
            "accel_right": df[["AccelX_2", "AccelY_2", "AccelZ_2"]].to_numpy(dtype=float),
            "gyro_right": df[["GyroX_2", "GyroY_2", "GyroZ_2"]].to_numpy(dtype=float),
        }
        act_raw = df["Activity"].to_numpy(dtype=int)
        converted = {k: self._causal_resample(v) for k, v in arrays.items()}
        length = min(len(v) for v in converted.values())
        for k in converted:
            converted[k] = converted[k][:length]
        act_idx = np.minimum((np.arange(length) * IMU_SOURCE_FS_HZ / IMU_TARGET_FS_HZ).astype(int), len(act_raw) - 1)
        converted["activity"] = act_raw[act_idx]
        return converted

    def _set_status(self, **updates: Any) -> None:
        with self._lock:
            self._status.update(updates)

    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("요청 본문은 객체여야 합니다.")
        target_participant = str(payload.get("participant_id") or "B").strip()
        try:
            simul_pid = int(payload.get("simul_participant_id"))
        except (TypeError, ValueError):
            raise ValueError("simul_participant_id가 필요합니다.")
        file_value = payload.get("file")
        if not isinstance(file_value, str) or not file_value or Path(file_value).name != file_value or not file_value.endswith(".csv"):
            raise ValueError("허용된 기록 파일 이름이 필요합니다.")
        try:
            speed = float(payload.get("speed", 1.0))
        except (TypeError, ValueError):
            speed = 1.0
        speed = max(0.5, min(4.0, speed))
        path = (self.data_root / str(simul_pid) / file_value).resolve()
        if not path.is_file() or self.data_root.resolve() not in path.parents:
            raise ValueError("선택한 SIMUL 참여자/파일을 찾을 수 없습니다.")
        self.stop()
        arrays = self._load_file(path)
        length = len(arrays["accel_left"])
        total_ticks = length // int(IMU_TARGET_FS_HZ)
        if total_ticks < 1:
            raise ValueError("재생할 수 있는 1초 이상 구간이 없습니다.")
        session_id = f"replay-{simul_pid}-{time.time_ns()}"
        self.service.register_sensor_session(
            {
                "session_id": session_id,
                "participant_id": target_participant,
                "device_pair_id": f"REPLAY-PAIR-{target_participant}",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
                "closed": False,
                "replay_source": "simul_public_imu",
                "replay_file": file_value,
                "replay_participant_id": str(simul_pid),
            }
        )
        with self._lock:
            self._stop_event = threading.Event()
            self._pause_event = threading.Event()
            self._pause_event.set()
            self._status = {
                "state": "running",
                "session_id": session_id,
                "participant_id": target_participant,
                "simul_participant_id": simul_pid,
                "file": file_value,
                "speed": speed,
                "tick": 0,
                "total_ticks": total_ticks,
                "current_time_sec": 0.0,
                "evaluation_label": None,
                "started_at": self._now(),
                "ended_at": None,
                "last_error": None,
                "evaluation_note": "정답 라벨은 모델 입력에 사용하지 않고 재생 평가용으로만 표시",
            }
            self._thread = threading.Thread(target=self._run, args=(session_id, simul_pid, file_value, arrays, total_ticks, speed), daemon=True)
            self._thread.start()
        return self.status()

    def _run(self, session_id: str, simul_pid: int, file_value: str, arrays: dict[str, np.ndarray], total_ticks: int, speed: float) -> None:
        base_ms = (int(time.time() * 1000) // 1000) * 1000
        left_device = f"simul-replay-{simul_pid}-left"
        right_device = f"simul-replay-{simul_pid}-right"
        pair_id = f"REPLAY-PAIR-{self.status().get('participant_id')}"
        interval = 1.0 / speed
        try:
            for tick in range(total_ticks):
                if self._stop_event.is_set():
                    break
                while not self._pause_event.is_set():
                    if self._stop_event.wait(0.05):
                        break
                if self._stop_event.is_set():
                    break
                started = time.monotonic()
                t0_ms = base_ms + tick * 1000
                start_idx = tick * 50
                end_idx = start_idx + 50
                for side, accel_key, gyro_key, device in (
                    ("left", "accel_left", "gyro_left", left_device),
                    ("right", "accel_right", "gyro_right", right_device),
                ):
                    rows = []
                    acc = arrays[accel_key][start_idx:end_idx]
                    gyr = arrays[gyro_key][start_idx:end_idx]
                    for i in range(len(acc)):
                        rows.append(
                            [
                                i * 20,
                                0.0,
                                0.0,
                                None,
                                None,
                                float(acc[i, 0]),
                                float(acc[i, 1]),
                                float(acc[i, 2]),
                                float(gyr[i, 0]),
                                float(gyr[i, 1]),
                                float(gyr[i, 2]),
                            ]
                        )
                    self.service.ingest_sensor_packet(
                        {
                            "format_version": "v1",
                            "session_id": session_id,
                            "device_pair_id": pair_id,
                            "side": side,
                            "device_id": device,
                            "boot_id": "replay-boot-001",
                            "seq": tick,
                            "t0_ms": t0_ms,
                            "rows": rows,
                        }
                    )
                label_code = int(arrays["activity"][min(end_idx - 1, len(arrays["activity"]) - 1)])
                self._set_status(
                    tick=tick + 1,
                    current_time_sec=(tick + 1) / 1.0,
                    evaluation_label=ACTIVITY_LABELS.get(label_code, f"other_{label_code}"),
                )
                remaining = interval - (time.monotonic() - started)
                while remaining > 0 and not self._stop_event.is_set():
                    chunk = min(0.05, remaining)
                    if self._stop_event.wait(chunk):
                        break
                    if not self._pause_event.is_set():
                        self._pause_event.wait(0.05)
                    else:
                        remaining -= chunk
            with self._lock:
                if self._stop_event.is_set():
                    self._status.update(state="stopped", ended_at=self._now())
                else:
                    self._status.update(state="finished", ended_at=self._now(), tick=total_ticks, current_time_sec=float(total_ticks))
        except Exception as exc:
            with self._lock:
                self._status.update(state="error", ended_at=self._now(), last_error=f"{type(exc).__name__}: {exc}")

    def pause(self) -> dict[str, Any]:
        with self._lock:
            if self._status.get("state") == "running":
                self._pause_event.clear()
                self._status["state"] = "paused"
            return dict(self._status)

    def resume(self) -> dict[str, Any]:
        with self._lock:
            if self._status.get("state") == "paused":
                self._pause_event.set()
                self._status["state"] = "running"
            return dict(self._status)

    def stop(self) -> dict[str, Any]:
        thread = None
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._stop_event.set()
                self._pause_event.set()
                thread = self._thread
            elif self._status.get("state") in ("running", "paused"):
                self._status.update(state="stopped", ended_at=self._now())
        if thread is not None:
            thread.join(timeout=2.0)
            with self._lock:
                self._thread = None
                if self._status.get("state") in ("running", "paused"):
                    self._status.update(state="stopped", ended_at=self._now())
        return self.status()

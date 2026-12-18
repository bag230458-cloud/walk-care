"""2A/2B 자동 시험: v1 묶음 검증·중복/충돌·짝짓기·걸음/정지 검출."""
from __future__ import annotations

import copy
import math

from app.slipper import detect_steps, pair_bundle, validate_row

ROW = [0, 0.0, 0.0, None, None, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]


def frame(abs_ms, heel=0.0, ball=0.0, gyro=0.0):
    # gx=gyro 이면 각속도 크기 = |gyro| (합성 정규화 값)
    return (abs_ms, heel, ball, gyro)


def frames_50hz(start_ms, end_ms, fn):
    out = []
    t = start_ms
    while t < end_ms:
        value = fn(t)
        out.append((t, *value))
        t += 20
    return out


def make_bundle(
    left_frames,
    right_frames,
    *,
    start_ms=0,
    end_ms=2000,
    closed=True,
    wear=True,
    wear_intervals=None,
    pair_id="TEST-PAIR-01",
    session_id="sess-test-01",
    t0_shift=None,
):
    """프레임 목록을 1초 단위 v1 패킷으로 나눈다."""
    t0_shift = t0_shift or {"left": 0, "right": 0}
    packets = []
    for side, frames in (("left", left_frames), ("right", right_frames)):
        by_window = {}
        for abs_ms, heel, ball, gyro in frames:
            w = int(abs_ms // 1000) * 1000
            by_window.setdefault(w, []).append((abs_ms, heel, ball, gyro))
        for seq, (w, items) in enumerate(sorted(by_window.items())):
            t0 = w - t0_shift[side]
            if t0_shift[side]:
                t0 = w
            packets.append(
                {
                    "format_version": "v1",
                    "session_id": session_id,
                    "device_pair_id": pair_id,
                    "side": side,
                    "device_id": f"esp32c3-{side}-demo",
                    "boot_id": "boot-001",
                    "seq": seq,
                    "t0_ms": t0,
                    "rows": [
                        [abs_ms - t0 + t0_shift[side], heel, ball, None, None, 0.0, 0.0, 0.0, gyro, 0.0, 0.0]
                        for abs_ms, heel, ball, gyro in items
                    ],
                }
            )
    if wear_intervals is None:
        wear_intervals = [{"start_ms": start_ms, "end_ms": end_ms, "worn": True}] if wear else []
    return {
        "session_id": session_id,
        "device_pair_id": pair_id,
        "test_meta": {
            "closed": closed,
            "observation_start_ms": start_ms,
            "observation_end_ms": end_ms,
            "wear_intervals": wear_intervals,
        },
        "packets": packets,
    }


def zero_frames(start_ms, end_ms):
    return frames_50hz(start_ms, end_ms, lambda t: (0.0, 0.0, 0.0))


def keyed_frames(abs_ms, heel, ball, gyro):
    return (abs_ms, heel, ball, gyro)


# ---------------------------------------------------------------- 2A
def test_v1_11_columns_zero_valid_and_10_columns_rejected():
    assert validate_row(ROW) == []
    zero_row = [0, 0, 0, None, None, 0, 0, 0, 0, 0, 0]
    assert validate_row(zero_row) == []
    errors = validate_row(ROW[:10])
    assert errors and "11칸" in errors[0]
    assert validate_row([0, 0, 0, 0, None, 0, 0, 0, 0, 0, 0])  # 4번째는 null이어야 함
    assert validate_row([0, 0, 0, None, None, 0, 0, 0, 0, 0, None])  # 마지막 누락


def test_packet_10_columns_rejected_but_valid_packets_survive():
    bundle = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000)
    bad = copy.deepcopy(bundle["packets"][0])
    bad["seq"] = 99
    bad["rows"] = [r[:10] for r in bad["rows"]]
    bundle["packets"].append(bad)
    result = pair_bundle(bundle)
    assert len(result["rejected"]) == 1
    assert "11칸" in result["rejected"][0]["errors"][0]
    assert result["pairing_status"] == "incomplete"  # 거절 패킷이 있으면 마감 시 불완전
    assert result["summary"]["window_count"] == 1


def test_50hz_two_seconds_complete_and_sample_count_separate_from_time_range():
    bundle = make_bundle(zero_frames(0, 2000), zero_frames(0, 2000), end_ms=2000)
    result = pair_bundle(bundle)
    assert result["pairing_status"] == "complete"
    assert result["summary"]["left_samples"] == 100
    assert result["summary"]["right_samples"] == 100
    assert result["summary"]["window_count"] == 2
    assert result["summary"]["complete_windows"] == 2
    assert result["summary"]["time_range_ok"] is True
    assert all(w["time_range_ok"] for w in result["windows"])


def test_retransmission_duplicate_removed_after_byte_and_out_of_order_rows():
    bundle = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000)
    dup_left = copy.deepcopy(bundle["packets"][0])
    dup_left["rows"] = list(reversed(dup_left["rows"]))  # 같은 내용, 행 순서만 다름
    dup_right = copy.deepcopy(bundle["packets"][1])
    bundle["packets"] = [dup_left, dup_right] + bundle["packets"]
    result = pair_bundle(bundle)
    assert len(result["duplicates"]) == 2
    assert result["conflicts"] == []
    assert result["pairing_status"] == "complete"
    assert result["summary"]["left_samples"] == 50
    assert result["summary"]["right_samples"] == 50


def test_same_key_different_content_is_conflict_and_not_silently_chosen():
    bundle = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000)
    conflicting = copy.deepcopy(bundle["packets"][0])
    conflicting["rows"][0][1] = 0.8
    bundle["packets"].append(conflicting)
    result = pair_bundle(bundle)
    assert len(result["conflicts"]) == 1
    assert result["conflicts"][0]["key"]["seq"] == 0
    assert result["conflicts"][0]["key"]["side"] == "left"
    assert result["pairing_status"] == "incomplete"
    assert result["summary"]["left_samples"] == 0  # 충돌 키의 패킷은 사용하지 않음
    assert "중복 키 내용 충돌" in result["reasons"]


def test_out_of_order_packets_sorted_by_t0_plus_relative_ms():
    bundle = make_bundle(zero_frames(0, 2000), zero_frames(0, 2000), end_ms=2000)
    bundle["packets"] = list(reversed(bundle["packets"]))
    result = pair_bundle(bundle)
    assert result["pairing_status"] == "complete"
    assert result["summary"]["complete_windows"] == 2
    assert result["out_of_order_packets"] >= 1
    times = [s["abs_ms"] for s in result["samples"]]
    assert times == sorted(times)


def test_left_right_one_second_offset_is_not_paired():
    # 왼발은 [0,2000), 오른발은 1초 늦게 시작해 [0,2000) 관찰 범위에서 한쪽만 있는 창이 생김
    left = zero_frames(0, 2000)
    right = zero_frames(1000, 2000)
    bundle = make_bundle(left, right, start_ms=0, end_ms=2000)
    result = pair_bundle(bundle)
    assert result["pairing_status"] == "incomplete"
    assert result["windows"][0]["status"] == "incomplete"
    assert "오른발 누락" in result["windows"][0]["reason"]
    # 두 번째 창은 양발이 있으나 오른발이 [1000,2000) 전체를 채워 완전한 1초 창
    assert result["windows"][1]["status"] == "complete"
    assert result["summary"]["complete_windows"] == 1
    assert result["summary"]["incomplete_windows"] == 1


def test_evenly_distributed_49_51_rows_is_complete():
    def make_rows(counts, start_offset=0):
        rows = []
        for bin_idx, count in enumerate(counts):
            for j in range(count):
                abs_ms = start_offset + bin_idx * 100 + j * (90.0 / max(1, count))
                rows.append(frame(abs_ms))
        return rows

    left_counts = [5, 5, 5, 5, 5, 5, 5, 5, 5, 4]  # 49
    right_counts = [5, 5, 5, 5, 5, 5, 5, 5, 5, 6]  # 51
    bundle = make_bundle(make_rows(left_counts), make_rows(right_counts), start_ms=0, end_ms=1000)
    result = pair_bundle(bundle)
    assert result["pairing_status"] == "complete"
    assert result["summary"]["left_samples"] == 49
    assert result["summary"]["right_samples"] == 51
    assert result["summary"]["total_samples"] == 100
    assert result["summary"]["time_range_ok"] is True
    assert result["windows"][0]["left_count"] == 49
    assert result["windows"][0]["right_count"] == 51


def test_front_half_50_rows_fails_time_range_even_though_count_is_50():
    def front_loaded():
        rows = []
        for bin_idx in range(5):  # [0,500)ms에만 50개
            for j in range(10):
                rows.append(frame(bin_idx * 100 + j * 9))
        return rows

    bundle = make_bundle(front_loaded(), front_loaded(), start_ms=0, end_ms=1000)
    result = pair_bundle(bundle)
    assert result["summary"]["left_samples"] == 50
    assert result["summary"]["right_samples"] == 50
    assert result["summary"]["time_range_ok"] is False
    assert result["pairing_status"] == "incomplete"
    w = result["windows"][0]
    assert w["status"] == "incomplete"
    assert w["missing_bins_left"] == [5, 6, 7, 8, 9]
    assert w["missing_bins_right"] == [5, 6, 7, 8, 9]


def test_one_side_only_is_pending_until_explicit_close_then_incomplete():
    bundle = make_bundle(zero_frames(0, 1000), [], start_ms=0, end_ms=1000, closed=False)
    pending = pair_bundle(bundle)
    assert pending["pairing_status"] == "pending"
    assert pending["windows"][0]["status"] == "pending"
    assert "한쪽 발만" in pending["windows"][0]["reason"]
    bundle["test_meta"]["closed"] = True
    closed = pair_bundle(bundle)
    assert closed["pairing_status"] == "incomplete"
    assert closed["windows"][0]["status"] == "incomplete"
    assert "오른발 누락" in closed["windows"][0]["reason"]


def test_wear_metadata_is_outside_rows_and_missing_metadata_not_assumed_worn():
    bundle = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000, wear=False)
    result = detect_steps(bundle)
    assert result["quality"] == "insufficient"
    assert result["valid_seconds"] == 0
    assert result["steps"]["total"] == 0
    assert any("착용" in r for r in result["reasons"])


def test_mixed_device_pairs_or_sessions_are_not_cross_paired():
    pairs = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000)
    pairs.pop("device_pair_id")
    pairs["packets"][0]["device_pair_id"] = "TEST-PAIR-A"
    pairs["packets"][1]["device_pair_id"] = "TEST-PAIR-B"
    pair_result = pair_bundle(pairs)
    assert pair_result["pairing_status"] == "incomplete"
    assert any("서로 다른 기기 쌍" in error for error in pair_result["errors"])
    assert pair_result["summary"]["total_samples"] == 0
    assert pair_result["windows"][0]["status"] == "incomplete"

    sessions = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000)
    sessions.pop("session_id")
    sessions["packets"][0]["session_id"] = "sess-a"
    sessions["packets"][1]["session_id"] = "sess-b"
    session_result = pair_bundle(sessions)
    assert session_result["pairing_status"] == "incomplete"
    assert any("서로 다른 세션" in error for error in session_result["errors"])
    assert session_result["summary"]["total_samples"] == 0
    assert session_result["windows"][0]["status"] == "incomplete"


def test_same_key_with_different_device_pair_is_conflict_not_duplicate():
    bundle = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000)
    bundle.pop("device_pair_id")
    bundle["packets"][0]["device_pair_id"] = "TEST-PAIR-A"
    bundle["packets"][1]["device_pair_id"] = "TEST-PAIR-A"
    conflict = copy.deepcopy(bundle["packets"][0])
    conflict["device_pair_id"] = "TEST-PAIR-B"
    bundle["packets"].append(conflict)
    result = pair_bundle(bundle)
    assert len(result["conflicts"]) == 1
    assert result["duplicates"] == []
    assert result["summary"]["left_samples"] == 0
    assert result["pairing_status"] == "incomplete"


# ---------------------------------------------------------------- 2B
def test_one_step_across_one_second_boundary_with_initial_release():
    left = zero_frames(0, 2000)
    right = zero_frames(0, 2000)

    def left_event(t):
        if 960 <= t < 1020:
            if t < 980:
                return (0.8, 0.4, 0.0)  # 뒤꿈치 0.8로 접촉 시작
            if t < 1000:
                return (0.8, 0.8, 0.7)  # 발볼 0.8 + 각속도 0.7
            return (0.8, 0.8, 0.2)  # 1초 경계를 넘어 접촉 지속
        if 1020 <= t < 1040:
            return (0.0, 0.0, 0.0)  # 해제
        return (0.0, 0.0, 0.0)

    left = frames_50hz(0, 2000, left_event)
    result = detect_steps(make_bundle(left, right, end_ms=2000))
    assert result["final"] is True
    assert result["quality"] == "valid"
    assert result["steps"] == {"left": 1, "right": 0, "total": 1}
    assert result["stationary_seconds"] == 0
    assert result["valid_seconds"] == 2
    assert len([e for e in result["events"] if e["type"] == "step"]) == 1
    # 1초 경계를 넘어도 해제 시 한 번만 셈
    assert result["events"][0]["released_ms"] == 1020.0


def test_alternating_two_steps_left_and_right():
    def left_event(t):
        if 300 <= t < 360:
            return (0.8, 0.4, 0.0)
        if 360 <= t < 400:
            return (0.4, 0.8, 0.7)
        if 400 <= t < 420:
            return (0.0, 0.0, 0.0)
        return (0.0, 0.0, 0.0)

    def right_event(t):
        if 1100 <= t < 1160:
            return (0.8, 0.4, 0.0)
        if 1160 <= t < 1200:
            return (0.4, 0.8, 0.7)
        if 1200 <= t < 1220:
            return (0.0, 0.0, 0.0)
        return (0.0, 0.0, 0.0)

    left = frames_50hz(0, 2000, left_event)
    right = frames_50hz(0, 2000, right_event)
    result = detect_steps(make_bundle(left, right, end_ms=2000))
    assert result["quality"] == "valid"
    assert result["steps"] == {"left": 1, "right": 1, "total": 2}
    assert result["stationary_seconds"] == 0


def test_same_pressure_without_rotation_is_zero_steps():
    def left_event(t):
        if 300 <= t < 360:
            return (0.8, 0.4, 0.0)
        if 360 <= t < 400:
            return (0.4, 0.8, 0.0)  # 발볼 0.8이지만 각속도 0
        if 400 <= t < 420:
            return (0.0, 0.0, 0.0)
        return (0.0, 0.0, 0.0)

    left = frames_50hz(0, 1000, left_event)
    right = zero_frames(0, 1000)
    result = detect_steps(make_bundle(left, right, end_ms=1000))
    assert result["quality"] == "valid"
    assert result["steps"] == {"left": 0, "right": 0, "total": 0}
    assert result["stationary_seconds"] == 0


def test_both_feet_still_one_second_is_zero_steps_and_one_stationary_second():
    left = frames_50hz(0, 1000, lambda t: (0.8, 0.8, 0.05))
    right = frames_50hz(0, 1000, lambda t: (0.8, 0.8, 0.05))
    result = detect_steps(make_bundle(left, right, end_ms=1000))
    assert result["quality"] == "valid"
    assert result["steps"] == {"left": 0, "right": 0, "total": 0}
    assert result["stationary_seconds"] == 1
    assert result["valid_seconds"] == 1


def test_stationary_requires_every_sample_both_feet_pressure_and_low_rotation():
    def left_fn(t):
        return (0.8, 0.8, 0.05)

    def right_fn(t):
        return (0.8, 0.8, 0.05 if t != 500 else 0.11)  # 한 샘플만 회전 큼

    result = detect_steps(make_bundle(frames_50hz(0, 1000, left_fn), frames_50hz(0, 1000, right_fn), end_ms=1000))
    assert result["stationary_seconds"] == 0
    assert result["steps"]["total"] == 0


def test_missing_while_in_contact_drops_contact_and_does_not_count_resumed_contact():
    # 0~1초: 왼발 접촉 시작, 해제 없이 창 종료
    left_w0 = []
    for t in range(0, 1000, 20):
        if t >= 800:
            left_w0.append(frame(t, 0.8, 0.8, 0.7))
        else:
            left_w0.append(frame(t))
    # 1~2초: 오른발 데이터 누락(창 불완전)
    # 2~3초: 왼발이 발볼 0.8·각속도 0.7로 재개 후 해제 — 초기 해제 확인 전이므로 이 접촉은 미확인
    left_w2 = []
    for t in range(2000, 3000, 20):
        if t < 2100:
            left_w2.append(frame(t, 0.4, 0.8, 0.7))
        elif t < 2120:
            left_w2.append(frame(t, 0.0, 0.0, 0.0))
        else:
            left_w2.append(frame(t))
    right_w0 = zero_frames(0, 1000)
    right_w2 = zero_frames(2000, 3000)
    bundle = make_bundle(left_w0 + left_w2, right_w0 + right_w2, start_ms=0, end_ms=3000)
    result = detect_steps(bundle)
    assert result["steps"]["left"] == 0
    assert result["steps"]["total"] == 0
    assert result["valid_seconds"] == 2
    assert result["insufficient_seconds"] == 1
    assert result["quality"] == "insufficient"
    assert result["unconfirmed_contacts_dropped"] >= 1
    assert result["conflicts"] == []


def test_new_contact_after_release_following_missing_is_counted():
    # 누락 후 해제를 먼저 확인하고 그다음 새 접촉은 정상적으로 셀 수 있어야 한다.
    left_w0 = frames_50hz(0, 1000, lambda t: (0.8, 0.8, 0.7) if t >= 800 else (0.0, 0.0, 0.0))
    left_w2 = []
    for t in range(2000, 3000, 20):
        if t < 2040:
            left_w2.append(frame(t, 0.0, 0.0, 0.0))  # 해제 확인
        elif 2300 <= t < 2360:
            left_w2.append(frame(t, 0.8, 0.4, 0.0))
        elif 2360 <= t < 2400:
            left_w2.append(frame(t, 0.4, 0.8, 0.7))
        elif 2400 <= t < 2420:
            left_w2.append(frame(t, 0.0, 0.0, 0.0))
        else:
            left_w2.append(frame(t))
    bundle = make_bundle(
        left_w0 + left_w2,
        zero_frames(0, 1000) + zero_frames(2000, 3000),
        start_ms=0,
        end_ms=3000,
    )
    result = detect_steps(bundle)
    assert result["steps"] == {"left": 1, "right": 0, "total": 1}
    assert result["quality"] == "insufficient"  # 누락 창이 있으므로 전체 품질은 불충분
    assert result["valid_seconds"] == 2


def test_incomplete_window_breaks_contact_and_is_not_filled_with_zero():
    # 첫 창에서 접촉 중, 둘째 창은 범위 미달(앞 절반만 샘플) -> 접촉 중단
    left_w0 = frames_50hz(0, 1000, lambda t: (0.0, 0.0, 0.0))
    right_w0 = zero_frames(0, 1000)
    left_front = frames_50hz(0, 500, lambda t: (0.0, 0.0, 0.0))
    right_front = frames_50hz(0, 500, lambda t: (0.0, 0.0, 0.0))
    bundle = make_bundle(left_w0 + left_front, right_w0 + right_front, start_ms=0, end_ms=2000)
    result = detect_steps(bundle)
    assert result["valid_seconds"] == 1
    assert result["insufficient_seconds"] == 1
    assert result["quality"] == "insufficient"
    assert result["window_count"] == 2


def test_conflict_marks_quality_insufficient_even_if_other_window_complete():
    bundle = make_bundle(zero_frames(0, 1000), zero_frames(0, 1000), end_ms=1000)
    conflict = copy.deepcopy(bundle["packets"][0])
    conflict["rows"][0][1] = 0.8
    bundle["packets"].append(conflict)
    result = detect_steps(bundle)
    assert result["conflicts"]
    assert result["quality"] == "insufficient"
    assert result["steps"]["total"] == 0


def test_seated_pressure_cycles_without_rotation_are_zero_steps():
    def left_fn(t):
        if 200 <= t < 300 or 500 <= t < 600:
            return (0.8, 0.8, 0.0)
        return (0.0, 0.0, 0.0)

    result = detect_steps(
        make_bundle(frames_50hz(0, 1000, left_fn), zero_frames(0, 1000), end_ms=1000)
    )
    assert result["quality"] == "valid"
    assert result["steps"] == {"left": 0, "right": 0, "total": 0}
    assert result["stationary_seconds"] == 0


def test_slipper_removed_and_put_back_requires_initial_release():
    left_w0 = frames_50hz(0, 1000, lambda t: (0.8, 0.8, 0.7) if t >= 200 else (0.0, 0.0, 0.0))

    def left_after(t):
        if t < 2100:
            return (0.4, 0.8, 0.7)
        if 2300 <= t < 2360:
            return (0.8, 0.4, 0.0)
        if 2360 <= t < 2400:
            return (0.4, 0.8, 0.7)
        return (0.0, 0.0, 0.0)

    bundle = make_bundle(
        left_w0 + frames_50hz(2000, 3000, left_after),
        zero_frames(0, 1000) + zero_frames(2000, 3000),
        start_ms=0,
        end_ms=3000,
        wear_intervals=[
            {"start_ms": 0, "end_ms": 1000, "worn": True},
            {"start_ms": 1000, "end_ms": 2000, "worn": False},
            {"start_ms": 2000, "end_ms": 3000, "worn": True},
        ],
    )
    result = detect_steps(bundle)
    assert result["steps"] == {"left": 1, "right": 0, "total": 1}
    assert result["valid_seconds"] == 2
    assert result["insufficient_seconds"] == 1
    assert result["quality"] == "insufficient"
    assert result["unconfirmed_contacts_dropped"] >= 1


def test_mixed_device_pair_or_session_does_not_produce_steps():
    def left_fn(t):
        if 200 <= t < 260:
            return (0.8, 0.4, 0.0)
        if 260 <= t < 300:
            return (0.4, 0.8, 0.7)
        return (0.0, 0.0, 0.0)

    left = frames_50hz(0, 1000, left_fn)

    pairs = make_bundle(left, zero_frames(0, 1000), end_ms=1000)
    pairs.pop("device_pair_id")
    pairs["packets"][0]["device_pair_id"] = "TEST-PAIR-A"
    pairs["packets"][1]["device_pair_id"] = "TEST-PAIR-B"
    pair_result = detect_steps(pairs)
    assert pair_result["steps"]["total"] == 0
    assert pair_result["quality"] == "insufficient"
    assert any("서로 다른 기기 쌍" in reason for reason in pair_result["reasons"])

    sessions = make_bundle(left, zero_frames(0, 1000), end_ms=1000)
    sessions.pop("session_id")
    sessions["packets"][0]["session_id"] = "sess-a"
    sessions["packets"][1]["session_id"] = "sess-b"
    session_result = detect_steps(sessions)
    assert session_result["steps"]["total"] == 0
    assert session_result["quality"] == "insufficient"
    assert any("서로 다른 세션" in reason for reason in session_result["reasons"])


def test_minute_buckets_report_steps_stationary_and_insufficient_separately():
    def left_fn(t):
        if t < 60000:
            return (0.8, 0.8, 0.05)
        if t < 60020:
            return (0.0, 0.0, 0.0)
        if t < 60060:
            return (0.8, 0.4, 0.0)
        if t < 60100:
            return (0.4, 0.8, 0.7)
        return (0.0, 0.0, 0.0)

    def right_fn(t):
        if t < 60000:
            return (0.8, 0.8, 0.05)
        return (0.0, 0.0, 0.0)

    measured = detect_steps(
        make_bundle(
            frames_50hz(59000, 61000, left_fn),
            frames_50hz(59000, 61000, right_fn),
            start_ms=59000,
            end_ms=61000,
        )
    )
    assert measured["steps"] == {"left": 1, "right": 0, "total": 1}
    assert measured["valid_seconds"] == 2
    assert measured["stationary_seconds"] == 1
    assert measured["insufficient_seconds"] == 0
    assert [m["minute_start_ms"] for m in measured["minute_buckets"]] == [0, 60000]
    stationary_minute, step_minute = measured["minute_buckets"]
    assert stationary_minute["steps"] == {"left": 0, "right": 0, "total": 0}
    assert stationary_minute["stationary_seconds"] == 1
    assert stationary_minute["valid_seconds"] == 1
    assert stationary_minute["insufficient_seconds"] == 0
    assert stationary_minute["quality"] == "valid"
    assert step_minute["steps"] == {"left": 1, "right": 0, "total": 1}
    assert step_minute["stationary_seconds"] == 0
    assert step_minute["valid_seconds"] == 1
    assert step_minute["quality"] == "valid"

    missing = detect_steps(
        make_bundle(
            zero_frames(120000, 121000),
            [],
            start_ms=120000,
            end_ms=121000,
            closed=True,
        )
    )
    assert missing["steps"]["total"] == 0
    assert missing["valid_seconds"] == 0
    assert missing["stationary_seconds"] == 0
    assert missing["insufficient_seconds"] == 1
    assert missing["quality"] == "insufficient"
    bucket = missing["minute_buckets"][0]
    assert bucket["minute_start_ms"] == 120000
    assert bucket["steps"]["total"] == 0
    assert bucket["stationary_seconds"] == 0
    assert bucket["valid_seconds"] == 0
    assert bucket["insufficient_seconds"] == 1
    assert bucket["quality"] == "insufficient"
    assert any("오른발 누락" in reason for reason in bucket["reasons"])

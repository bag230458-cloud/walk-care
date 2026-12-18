"""3단계: 개인별 일별 걸음 수 통계 판정(시연용 규칙).

실측·재생·가상 자료를 섞지 않기 위해 이 모듈은 입력으로 받은 한 시리즈만 계산한다.
비교(Z, S, 연속 횟수)는 반올림 전 원값으로 수행한다.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any, Iterable

STATUS_FORMING = "형성 중"
STATUS_HOLD = "판정 보류"
STATUS_NORMAL = "평소 범위"
STATUS_OBSERVE = "하락 관찰"
STATUS_CHECK = "안부 확인"

QUALITY_VALID = "valid"
QUALITY_MISSING = "missing"
QUALITY_INSUFFICIENT = "insufficient"
QUALITY_NOT_SCHEDULED = "not_scheduled"

MIN_BASELINE = 5
MAX_BASELINE = 28
Z_THRESHOLD = -3.5
S_THRESHOLD = 4.0


class ActivityInputError(ValueError):
    pass


def _parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ActivityInputError(f"날짜 형식이 올바르지 않음: {value!r}") from exc
    raise ActivityInputError(f"날짜 형식이 올바르지 않음: {value!r}")


def _format_number(value: float) -> str:
    return f"{value:.2f}"


def _normalize_record(record: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ActivityInputError("일별 기록은 객체여야 함")
    day = _parse_date(record.get("date"))
    scheduled = record.get("scheduled", True)
    if not isinstance(scheduled, bool):
        raise ActivityInputError("scheduled는 불리언이어야 함")
    quality = record.get("quality", QUALITY_VALID)
    if quality not in (QUALITY_VALID, QUALITY_MISSING, QUALITY_INSUFFICIENT, QUALITY_NOT_SCHEDULED):
        raise ActivityInputError(f"알 수 없는 관측 품질: {quality!r}")
    if not scheduled or quality == QUALITY_NOT_SCHEDULED:
        return {"date": day, "scheduled": False, "quality": QUALITY_NOT_SCHEDULED, "steps": None}
    if quality in (QUALITY_MISSING, QUALITY_INSUFFICIENT):
        return {"date": day, "scheduled": True, "quality": quality, "steps": None}
    steps = record.get("steps")
    if isinstance(steps, bool) or not isinstance(steps, int) or steps < 0:
        raise ActivityInputError("유효 관측의 steps는 0 이상의 정수여야 함(0은 유효)")
    return {"date": day, "scheduled": True, "quality": QUALITY_VALID, "steps": steps}


def _stats(values: list[int]) -> tuple[float, float, float]:
    m = float(median(values))
    deviations = [abs(v - m) for v in values]
    mad = float(median(deviations))
    n = len(values)
    variance = sum((v - m) ** 2 for v in values) / (n - 1)
    sigma = math.sqrt(variance)
    return m, mad, sigma


def _terminate_segment(
    baseline: list[int],
    frozen_baseline: list[int] | None,
    pending: list[int],
    alert_in_segment: bool,
    *,
    reason_kind: str,
    recovery_value: int | None = None,
) -> tuple[list[int], str]:
    """열린 관찰 구간을 종료하고 기준선을 반환한다.

    - 결측/예정 아님: 미경보 구간의 보류값은 반영, 경보 구간 값은 제외.
    - 회복: 미경보 구간은 보류값 전체(회복일 포함)를 반영.
            경보 구간은 경보 값들을 제외하고 회복일 1회만 반영.
    """
    if frozen_baseline is None:
        return baseline[-MAX_BASELINE:], "none"
    if reason_kind == "late_alert_close" and recovery_value is not None:
        # 경보 뒤 회복: 경보 구간의 값은 제외하고 회복일만 한 번 반영
        return (list(frozen_baseline) + [recovery_value])[-MAX_BASELINE:], "recovery_after_alert"
    if alert_in_segment:
        return list(frozen_baseline)[-MAX_BASELINE:], "alert_excluded"
    if reason_kind == "recovery":
        # pending에는 회복일이 이미 한 번 들어 있다.
        return (list(frozen_baseline) + list(pending))[-MAX_BASELINE:], "pending_included"
    return (list(frozen_baseline) + list(pending))[-MAX_BASELINE:], "pending_included"


def evaluate_activity(
    records: Iterable[dict[str, Any]],
    *,
    start_date: Any | None = None,
    end_date: Any | None = None,
    final_through: Any | None = None,
) -> dict[str, Any]:
    """날짜순으로 일별 판정을 수행한다.

    records: [{"date": "YYYY-MM-DD", "steps": 1600, "quality": "valid", "scheduled": true}, ...]
    - 같은 날짜 중복 입력은 첫 번째만 사용하고 무시한다(정정은 호출자가 이전 상태부터 재계산).
    - start_date와 end_date 사이에 행이 없는 날은 예정된 결측으로 채운다.
    - scheduled=false / quality=not_scheduled 행은 '관측 예정 아님'으로 연속성을 끊는다.
    - final_through가 있으면 그 날짜까지만 처리한다(그 이후는 진행 중/미도래로 제외).
    """
    normalized: list[dict[str, Any]] = []
    seen_dates: set[date] = set()
    duplicates_ignored: list[str] = []
    for raw in records:
        rec = _normalize_record(raw)
        if rec["date"] in seen_dates:
            duplicates_ignored.append(rec["date"].isoformat())
            continue
        seen_dates.add(rec["date"])
        normalized.append(rec)
    if not normalized:
        return {
            "items": [],
            "activity_signals": [],
            "device_checks": [],
            "duplicates_ignored": [],
            "final_state": {"baseline": [], "open_segment": False},
        }
    normalized.sort(key=lambda r: r["date"])
    start = _parse_date(start_date) if start_date is not None else normalized[0]["date"]
    end = _parse_date(end_date) if end_date is not None else normalized[-1]["date"]
    if final_through is not None:
        through = _parse_date(final_through)
        if end > through:
            end = through
        normalized = [r for r in normalized if start <= r["date"] <= through]
    elif end < start:
        raise ActivityInputError("end_date가 start_date보다 빠름")
    if end < start:
        return {
            "items": [],
            "activity_signals": [],
            "device_checks": [],
            "duplicates_ignored": duplicates_ignored,
            "final_state": {"baseline": [], "open_segment": False},
        }
    by_date = {r["date"]: r for r in normalized if start <= r["date"] <= end}
    days = (end - start).days + 1

    baseline: list[int] = []
    frozen_baseline: list[int] | None = None
    pending: list[int] = []
    alert_in_segment = False
    s_value = 0.0
    prev_z_streak = 0
    prev_d_streak = 0
    missing_streak = 0

    items: list[dict[str, Any]] = []
    activity_signals: list[str] = []
    device_checks: list[str] = []
    transitions: list[dict[str, Any]] = []

    for offset in range(days):
        day = start + timedelta(days=offset)
        iso = day.isoformat()
        rec = by_date.get(day)
        if rec is None:
            rec = {"date": day, "scheduled": True, "quality": QUALITY_MISSING, "steps": None}
        day_index = offset + 1
        baseline_used = baseline[-MAX_BASELINE:]
        m_for_day: float | None = float(median(baseline_used)) if baseline_used else None
        base_result: dict[str, Any] = {
            "date": iso,
            "day_index": day_index,
            "scheduled": rec["scheduled"],
            "observation_quality": "관측 예정 아님",
            "steps": None,
            "m": m_for_day,
            "x": None,
            "decrease_rate_pct": None,
            "z": None,
            "d": None,
            "s": 0.0,
            "z_streak": 0,
            "d_streak": 0,
            "baseline_days": len(baseline_used),
            "activity_status": STATUS_HOLD,
            "activity_signal": False,
            "signal_rules": [],
            "signal_type": None,
            "device_check": False,
            "device_check_new": False,
            "missing_streak": missing_streak,
            "segment_state": "none",
            "reason": "",
            "next_action": "",
        }

        # 관측 예정이 아닌 날: 열린 구간을 결측처럼 종료하고 연속성을 끊는다. 기기 누락으로 세지 않음.
        if not rec["scheduled"]:
            if frozen_baseline is not None:
                baseline, end_kind = _terminate_segment(
                    baseline, frozen_baseline, pending, alert_in_segment, reason_kind="break"
                )
                transitions.append({"date": iso, "type": "segment_end", "detail": end_kind, "cause": "not_scheduled"})
                frozen_baseline = None
                pending = []
                alert_in_segment = False
                s_value = 0.0
                prev_z_streak = 0
                prev_d_streak = 0
            missing_streak = 0
            base_result.update(
                {
                    "observation_quality": "관측 예정 아님",
                    "m": float(median(baseline[-MAX_BASELINE:])) if baseline else None,
                    "baseline_days": len(baseline[-MAX_BASELINE:]),
                    "activity_status": STATUS_HOLD,
                    "missing_streak": 0,
                    "reason": "관측 예정이 아닌 날 — 기기 누락으로 세지 않고 연속성 종료",
                    "next_action": "없음",
                }
            )
            items.append(base_result)
            continue

        # 결측(행 없음 또는 관측 불충분): 활동 판정 보류, 열린 구간 종료, 기기 확인 별도.
        if rec["quality"] in (QUALITY_MISSING, QUALITY_INSUFFICIENT):
            if frozen_baseline is not None:
                baseline, end_kind = _terminate_segment(
                    baseline, frozen_baseline, pending, alert_in_segment, reason_kind="break"
                )
                transitions.append({"date": iso, "type": "segment_end", "detail": end_kind, "cause": "missing"})
                frozen_baseline = None
                pending = []
                alert_in_segment = False
                s_value = 0.0
                prev_z_streak = 0
                prev_d_streak = 0
            missing_streak += 1
            device_check = missing_streak >= 2
            device_check_new = missing_streak == 2
            if device_check_new:
                device_checks.append(iso)
            quality_label = "관측 불충분" if rec["quality"] == QUALITY_INSUFFICIENT else "데이터 없음"
            reason = (
                f"결측 {missing_streak}일 — 활동 판정 보류(데이터 없음)"
                if missing_streak == 1
                else f"달력상 연속 결측 {missing_streak}일 — 기기 확인 필요(활동 판정 보류)"
            )
            base_result.update(
                {
                    "observation_quality": quality_label,
                    "m": float(median(baseline[-MAX_BASELINE:])) if baseline else None,
                    "baseline_days": len(baseline[-MAX_BASELINE:]),
                    "activity_status": STATUS_HOLD,
                    "signal_type": "device_check" if device_check else None,
                    "device_check": device_check,
                    "device_check_new": device_check_new,
                    "missing_streak": missing_streak,
                    "reason": reason,
                    "next_action": "기기 연결·착용 상태 확인" if device_check else "다음 관측 확인",
                }
            )
            items.append(base_result)
            continue

        # 유효 관측(0걸음 포함)
        x = int(rec["steps"])
        missing_streak = 0
        rate = 100.0 * (m_for_day - x) / m_for_day if (m_for_day is not None and m_for_day > 0) else None
        base_result.update(
            {
                "observation_quality": "유효",
                "steps": x,
                "x": x,
                "m": m_for_day,
                "decrease_rate_pct": rate,
                "missing_streak": 0,
            }
        )

        # 기준선 형성 중(이전 유효일 5일 미만)
        if len(baseline_used) < MIN_BASELINE:
            baseline.append(x)
            baseline = baseline[-MAX_BASELINE:]
            # 형성 중에는 누적/연속 횟수를 초기화한다.
            frozen_baseline = None
            pending = []
            alert_in_segment = False
            s_value = 0.0
            prev_z_streak = 0
            prev_d_streak = 0
            base_result.update(
                {
                    "activity_status": STATUS_FORMING,
                    "reason": f"기준선 형성 중 ({len(baseline_used)}/{MIN_BASELINE}일)",
                    "next_action": "관측 계속",
                    "baseline_days": len(baseline_used),
                }
            )
            items.append(base_result)
            continue

        m, mad, sigma = _stats(baseline_used)
        base_result["m"] = m
        base_result["decrease_rate_pct"] = 100.0 * (m - x) / m if m > 0 else None

        # MAD 또는 표본표준편차 0: 판정 보류, 누적/연속 초기화, 오늘 값은 다음 기준선에 반영
        if mad == 0.0 or sigma == 0.0:
            if frozen_baseline is not None:
                # 정상적으로는 동결 중 기준선의 MAD/σ가 0이 될 수 없지만 방어적으로 종료한다.
                baseline, end_kind = _terminate_segment(
                    baseline, frozen_baseline, pending, alert_in_segment, reason_kind="break"
                )
                transitions.append({"date": iso, "type": "segment_end", "detail": end_kind, "cause": "zero_spread"})
            frozen_baseline = None
            pending = []
            alert_in_segment = False
            s_value = 0.0
            prev_z_streak = 0
            prev_d_streak = 0
            baseline.append(x)
            baseline = baseline[-MAX_BASELINE:]
            base_result.update(
                {
                    "activity_status": STATUS_HOLD,
                    "reason": "기준선 변동 없음(MAD 또는 σ=0) — 판정 보류",
                    "next_action": "추세 관찰",
                    "s": 0.0,
                    "z_streak": 0,
                    "d_streak": 0,
                }
            )
            items.append(base_result)
            continue

        z = 0.6745 * (x - m) / mad
        d = (m - x) / sigma - 0.5
        z_streak_candidate = prev_z_streak + 1 if z <= Z_THRESHOLD else 0
        d_streak_candidate = prev_d_streak + 1 if d > 0 else 0

        if frozen_baseline is None:
            s_new = max(0.0, s_value + d)
            should_open = s_new > 0.0 or z <= Z_THRESHOLD
            if not should_open:
                baseline.append(x)
                baseline = baseline[-MAX_BASELINE:]
                prev_z_streak = z_streak_candidate
                prev_d_streak = d_streak_candidate
                base_result.update(
                    {
                        "z": z,
                        "d": d,
                        "s": 0.0,
                        "z_streak": z_streak_candidate,
                        "d_streak": d_streak_candidate,
                        "activity_status": STATUS_NORMAL,
                        "reason": "평소 범위 — 기준선 유지",
                        "next_action": "정기 관찰",
                    }
                )
                items.append(base_result)
                continue

            # 새 관찰 구간 시작: 직전 기준선을 동결하고 오늘부터 보류값으로 보관
            frozen_baseline = list(baseline)
            pending = [x]
            s_value = s_new
            alert_in_segment = False
            prev_z_streak = z_streak_candidate
            prev_d_streak = d_streak_candidate
            transitions.append({"date": iso, "type": "segment_open", "detail": "baseline_frozen", "s": s_value})
            if z <= Z_THRESHOLD:
                reason = f"급락 1일째(Z={_format_number(z)}) — 달력상 2일 연속 관찰 필요"
            elif s_value > S_THRESHOLD:
                reason = f"누적 하락 첫날 S={_format_number(s_value)}>4 — 단발성 오경보 방지를 위해 관찰만"
            else:
                reason = f"하락 관찰 — 기준선 동결, S={_format_number(s_value)}"
            base_result.update(
                {
                    "z": z,
                    "d": d,
                    "s": s_value,
                    "z_streak": z_streak_candidate,
                    "d_streak": d_streak_candidate,
                    "activity_status": STATUS_OBSERVE,
                    "segment_state": "open",
                    "reason": reason,
                    "next_action": "추세 관찰(연속 신호 또는 회복 확인)",
                }
            )
            items.append(base_result)
            continue

        # 이미 열린 관찰 구간: 동결 기준선으로 판정
        s_new = max(0.0, s_value + d)
        prev_z_streak = z_streak_candidate
        prev_d_streak = d_streak_candidate
        rapid = z_streak_candidate >= 2
        cumulative = d_streak_candidate >= 2 and s_new > S_THRESHOLD
        signal = rapid or cumulative
        rules: list[str] = []
        if rapid:
            rules.append("rapid_drop")
        if cumulative:
            rules.append("cumulative_decline")
        recovered = (x >= m) or (s_new == 0.0 and z > Z_THRESHOLD)

        if signal:
            pending.append(x)
            s_value = s_new
            alert_in_segment = True
            activity_signals.append(iso)
            reason_parts: list[str] = []
            if rapid:
                reason_parts.append(f"Z≤-3.5 달력상 {z_streak_candidate}일 연속(Z={_format_number(z)})")
            if cumulative:
                reason_parts.append(f"d>0 {d_streak_candidate}일 연속·S={_format_number(s_new)}>4")
            base_result.update(
                {
                    "z": z,
                    "d": d,
                    "s": s_new,
                    "z_streak": z_streak_candidate,
                    "d_streak": d_streak_candidate,
                    "activity_status": STATUS_CHECK,
                    "activity_signal": True,
                    "signal_rules": rules,
                    "signal_type": "activity_check",
                    "segment_state": "open",
                    "reason": " + ".join(reason_parts) + " — 활동 확인 신호",
                    "next_action": "안부 확인 질문 및 상담 검토",
                }
            )
            items.append(base_result)
            continue

        if recovered:
            pending_with_today = pending + [x]
            if alert_in_segment:
                baseline, end_kind = _terminate_segment(
                    baseline,
                    frozen_baseline,
                    pending_with_today,
                    True,
                    reason_kind="late_alert_close",
                    recovery_value=x,
                )
                reason = "회복 — 경보 구간 값 제외, 회복일 1회 반영"
            else:
                baseline, end_kind = _terminate_segment(
                    baseline,
                    frozen_baseline,
                    pending_with_today,
                    False,
                    reason_kind="recovery",
                )
                reason = "회복 — 보류값과 회복일을 기준선에 1회 반영"
            transitions.append({"date": iso, "type": "segment_end", "detail": end_kind, "cause": "recovery"})
            frozen_baseline = None
            pending = []
            alert_in_segment = False
            s_before_reset = s_value
            s_value = s_new
            # 종료 시 동결·S·연속 횟수 초기화
            s_value = 0.0
            prev_z_streak = 0
            prev_d_streak = 0
            base_result.update(
                {
                    "z": z,
                    "d": d,
                    "s": 0.0,
                    "z_streak": 0,
                    "d_streak": 0,
                    "activity_status": STATUS_NORMAL,
                    "segment_state": "closed",
                    "reason": reason,
                    "next_action": "정기 관찰",
                }
            )
            # 디버그용으로 리셋 전 CUSUM을 남기지 않고, 필요 시 내부 전이 기록에만 남긴다.
            transitions.append({"date": iso, "type": "recovery", "s_before_reset": s_before_reset})
            items.append(base_result)
            continue

        # 신호도 회복도 아님: 보류값 유지, 구간 계속
        pending.append(x)
        s_value = s_new
        base_result.update(
            {
                "z": z,
                "d": d,
                "s": s_value,
                "z_streak": z_streak_candidate,
                "d_streak": d_streak_candidate,
                "activity_status": STATUS_OBSERVE,
                "segment_state": "open",
                "reason": (
                    f"하락 관찰 — S={_format_number(s_value)}, "
                    f"d연속 {d_streak_candidate}일, Z연속 {z_streak_candidate}일"
                ),
                "next_action": "추세 관찰(연속 신호 또는 회복 확인)",
            }
        )
        items.append(base_result)

    return {
        "items": items,
        "activity_signals": activity_signals,
        "device_checks": device_checks,
        "duplicates_ignored": duplicates_ignored,
        "transitions": transitions,
        "final_state": {
            "baseline": baseline[-MAX_BASELINE:],
            "open_segment": frozen_baseline is not None,
            "s": s_value,
            "z_streak": prev_z_streak,
            "d_streak": prev_d_streak,
            "missing_streak": missing_streak,
        },
    }


def evaluate_daily(record: dict[str, Any]) -> dict[str, Any]:
    """단일 일별 레코드 편의 래퍼(시리즈가 1일뿐인 경우)."""
    result = evaluate_activity([record], start_date=record["date"], end_date=record["date"])
    return result["items"][0]

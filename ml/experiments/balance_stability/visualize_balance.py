"""분석 결과를 한글 라벨 그래프로 시각화한다 (진단/성능 주장 아님)."""
from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

from balance_features import detect_contact_events

SIDE_KO = {"left": "왼발", "right": "오른발"}
QUALITY_KO = {"valid": "유효", "limited": "제한적", "unavailable": "산출 불가", "blocked": "차단", "diagnostic_only": "진단용"}


def setup_korean_font() -> str | None:
    candidates = (
        "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/Library/Fonts/AppleGothic.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    )
    for fp in candidates:
        if Path(fp).exists():
            try:
                font_manager.fontManager.addfont(fp)
                plt.rcParams["font.family"] = font_manager.FontProperties(fname=fp).get_name()
                plt.rcParams["axes.unicode_minus"] = False
                return fp
            except Exception:
                continue
    plt.rcParams["axes.unicode_minus"] = False
    return None


def _rel_sec(t_ms: np.ndarray, first_ms: float | None = None) -> np.ndarray:
    t = np.asarray(t_ms, dtype=np.float64)
    base = float(t[0]) if first_ms is None else float(first_ms)
    return (t - base) / 1000.0


def _save(fig: plt.Figure, out_path: Path, *, tight: bool = True) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.text(
        0.5, 0.008, "탐색적 분석 · 임상 진단 아님 · 품질 게이트를 통과한 지표만 RAG 근거로 사용",
        ha="center", va="bottom", fontsize=8.5, color="#6b7280",
    )
    if tight:
        fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def _channel_state(t_ms: np.ndarray, values: Any, cfg: dict[str, Any], gap_threshold_ms: float) -> np.ndarray | None:
    if values is None:
        return None
    arr = np.asarray(values, dtype=np.float64)
    if len(arr) != len(t_ms):
        return None
    return detect_contact_events(
        t_ms, arr, float(cfg["contact_high_adc"]), float(cfg["contact_low_adc"]),
        float(cfg["contact_min_ms"]), gap_threshold_ms=float(gap_threshold_ms),
    )["state"]


def _plot_pressure_contacts(t_ms: np.ndarray, feet: dict[str, Any], analysis: dict[str, Any], out_path: Path) -> Path:
    cfg = analysis["config"]
    first_ms = analysis["time"]["t_ms_first"]
    t_sec = _rel_sec(t_ms, first_ms)
    gaps = analysis["time"].get("gaps") or []
    sides = [s for s in ("left", "right") if feet.get(s) and (feet[s].get("heel") is not None or feet[s].get("ball") is not None)]
    if not sides:
        fig, ax = plt.subplots(figsize=(10, 3))
        ax.axis("off")
        ax.text(0.5, 0.5, "압력 데이터가 없어 접촉 상태를 표시할 수 없습니다.", ha="center", va="center", fontsize=13)
        ax.set_title("압력 원시값·접촉 상태")
        return _save(fig, out_path)
    n_rows = 2 * len(sides)
    fig, axes = plt.subplots(n_rows, 1, figsize=(13.5, 2.6 * n_rows), sharex=True)
    if n_rows == 1:
        axes = [axes]
    sat = float(cfg["saturation_adc"])
    for idx, side in enumerate(sides):
        ax_p = axes[2 * idx]
        ax_s = axes[2 * idx + 1]
        foot = feet[side]
        side_analysis = (analysis["sides"].get(side) or {})
        for part, color in (("heel", "#a55a0a"), ("ball", "#7c3aed")):
            values = foot.get(part)
            if values is None:
                continue
            arr = np.asarray(values, dtype=np.float64)
            ax_p.plot(t_sec, arr, linewidth=0.75, color=color, label=f"{part} ADC")
            state = _channel_state(t_ms, arr, cfg, analysis["time"]["gap_threshold_ms"])
            if state is not None:
                offset = 0.0 if part == "heel" else -0.18
                ax_s.step(t_sec, state.astype(float) * 0.75 + offset, where="post", linewidth=0.85, color=color, label=f"{part} 접촉 상태")
        ax_p.axhline(sat, color="#b91c1c", linestyle="--", linewidth=0.9, label="ADC 4095 포화")
        ax_p.set_ylim(-100, sat + 180)
        ax_p.set_ylabel("ADC 원시값")
        heel_q = (side_analysis.get("heel") or {})
        ball_q = (side_analysis.get("ball") or {})
        title = f"{SIDE_KO[side]} 압력 원시값과 접촉 상태"
        ax_p.set_title(title, fontsize=11)
        text = (
            f"heel: {heel_q.get('quality', '산출 불가')} · 포화 {heel_q.get('saturation_ratio') if heel_q.get('saturation_ratio') is not None else 'NA'} · "
            f"ball: {ball_q.get('quality', '산출 불가')} · 포화 {ball_q.get('saturation_ratio') if ball_q.get('saturation_ratio') is not None else 'NA'}"
        )
        ax_p.text(0.99, 0.95, text, transform=ax_p.transAxes, ha="right", va="top", fontsize=8, color="#374151",
                  bbox={"facecolor": "white", "edgecolor": "#d1d5db", "alpha": 0.85})
        ax_p.grid(alpha=0.22)
        ax_p.legend(loc="lower left", fontsize=7.5, ncol=3)
        ax_s.set_ylim(-0.35, 1.05)
        ax_s.set_yticks([0, 1], ["해제", "접촉"])
        ax_s.set_ylabel("접촉 상태")
        ax_s.grid(alpha=0.2)
        for g in gaps:
            for ax in (ax_p, ax_s):
                ax.axvspan(_rel_sec(np.array([g["from_ms"]]), first_ms)[0], _rel_sec(np.array([g["to_ms"]]), first_ms)[0],
                           color="#ef4444", alpha=0.16)
    axes[-1].set_xlabel("기록 시작 후 시간 (초)")
    fig.suptitle("압력 원시값·접촉 상태 · 결측/시간 gap은 붉은 음영", fontsize=13)
    return _save(fig, out_path)


def _plot_pairing_gait(analysis: dict[str, Any], out_path: Path) -> Path:
    fig, axes = plt.subplots(2, 2, figsize=(13.5, 8))
    first_ms = analysis["time"]["t_ms_first"]
    side_colors = {"left": "#1f6b4f", "right": "#2e5d7a"}
    available_sides: list[str] = []
    ax = axes[0, 0]
    width = 0.2
    x_positions = np.arange(4)
    labels = ["기존 쌍", "기존 교차주기\n(제외)", "새 유효 쌍", "재연결"]
    for s_idx, side in enumerate(("left", "right")):
        side_data = analysis["sides"].get(side) or {}
        if not side_data.get("available"):
            continue
        pair = side_data.get("heel_ball_pattern") or {}
        comp = pair.get("legacy_pairing_comparison") or {}
        if not comp:
            continue
        available_sides.append(side)
        vals = [
            comp.get("legacy_pair_count", 0) or 0,
            comp.get("legacy_cross_cycle_pair_count", 0) or 0,
            comp.get("new_valid_pair_count", 0) or 0,
            comp.get("reassigned_valid_pair_count", 0) or 0,
        ]
        ax.bar(x_positions + (s_idx - 0.5) * width, vals, width=width, label=SIDE_KO[side], color=side_colors[side], alpha=0.88)
        for x, v in zip(x_positions + (s_idx - 0.5) * width, vals):
            ax.text(x, v + 0.15, str(int(v)), ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x_positions, labels)
    ax.set_ylabel("쌍 개수")
    ax.set_title("heel-ball 쌍: 기존 방식 vs 동일 보행 주기 게이트")
    ax.grid(axis="y", alpha=0.25)
    if available_sides:
        ax.legend(fontsize=8)
    else:
        ax.text(0.5, 0.5, "heel-ball 쌍 데이터 없음", transform=ax.transAxes, ha="center", va="center")

    ax = axes[0, 1]
    any_pair = False
    for side in ("left", "right"):
        side_data = analysis["sides"].get(side) or {}
        if not side_data.get("available"):
            continue
        pair = side_data.get("heel_ball_pattern") or {}
        pairs = pair.get("pairs") or []
        rejected = pair.get("rejected_pairs") or []
        if pairs:
            any_pair = True
            ax.scatter([_rel_sec(np.array([p["heel_start_ms"]]), first_ms)[0] for p in pairs],
                       [p["delay_ms"] for p in pairs], s=24, color=side_colors[side], alpha=0.8,
                       label=f"{SIDE_KO[side]} 유효 쌍")
        crosses = [r for r in rejected if r.get("reason") == "ball_onset_not_before_next_heel_onset"]
        if crosses:
            any_pair = True
            ax.scatter([_rel_sec(np.array([r["heel_start_ms"]]), first_ms)[0] for r in crosses],
                       [r["candidate_delay_ms"] for r in crosses], s=58, marker="X", color="#b91c1c",
                       label=f"{SIDE_KO[side]} 교차주기 제외")
            for r in crosses:
                ax.annotate("다음 heel 먼저", (_rel_sec(np.array([r["heel_start_ms"]]), first_ms)[0], r["candidate_delay_ms"]),
                            textcoords="offset points", xytext=(4, 4), fontsize=7, color="#b91c1c")
    if not any_pair:
        ax.text(0.5, 0.5, "표시할 heel-ball 쌍 없음", transform=ax.transAxes, ha="center", va="center")
    else:
        ax.legend(fontsize=7.5)
    ax.set_xlabel("heel 접촉 시작 (기록 시작 후 초)")
    ax.set_ylabel("ball 접촉 시작 지연 (ms)")
    ax.set_ylim(bottom=0)
    ax.set_title("동일 주기 heel→ball 시작 지연 (제외 쌍은 빨간 X)")
    ax.grid(alpha=0.25)

    ax = axes[1, 0]
    names = []
    medians = []
    means = []
    colors = []
    for side in ("left", "right"):
        side_data = analysis["sides"].get(side) or {}
        if not side_data.get("available"):
            continue
        for part, color in (("heel", "#a55a0a"), ("ball", "#7c3aed")):
            st = (side_data.get(part) or {}).get("contact_duration_ms") or {}
            names.append(f"{SIDE_KO[side]}\n{part}")
            medians.append(st.get("median") or 0.0)
            means.append(st.get("mean") or 0.0)
            colors.append(color)
    if names:
        x = np.arange(len(names))
        ax.bar(x - 0.18, medians, width=0.36, color=colors, alpha=0.92, label="중앙값")
        ax.bar(x + 0.18, means, width=0.36, color=colors, alpha=0.5, hatch="//", label="평균")
        ax.set_xticks(x, names)
        ax.set_ylabel("접촉 지속시간 (ms)")
        ax.set_title("유효 접촉 지속시간 (gap/결측 인접 이벤트 제외)")
        ax.grid(axis="y", alpha=0.25)
        ax.legend(fontsize=8)
    else:
        ax.text(0.5, 0.5, "접촉 지속시간 데이터 없음", transform=ax.transAxes, ha="center", va="center")
        ax.set_title("유효 접촉 지속시간")

    ax = axes[1, 1]
    interval_names = []
    interval_medians = []
    interval_cv = []
    interval_colors = []
    for side in ("left", "right"):
        side_data = analysis["sides"].get(side) or {}
        if not side_data.get("available"):
            continue
        for part, color in (("heel", "#a55a0a"), ("ball", "#7c3aed")):
            st = (side_data.get(part) or {}).get("contact_interval_ms") or {}
            interval_names.append(f"{SIDE_KO[side]}\n{part}")
            interval_medians.append(st.get("median") or 0.0)
            interval_cv.append(st.get("cv"))
            interval_colors.append(color)
    if interval_names:
        x = np.arange(len(interval_names))
        bars = ax.bar(x, interval_medians, color=interval_colors, alpha=0.85)
        for b, cv in zip(bars, interval_cv):
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 10, f"CV {cv:.2f}" if cv is not None else "CV NA",
                    ha="center", va="bottom", fontsize=8)
        ax.set_xticks(x, interval_names)
        ax.set_ylabel("접촉 시작 간격 중앙값 (ms)")
        ax.set_title("접촉 시작 간격 (시간 gap 포함 간격은 제외)")
        ax.grid(axis="y", alpha=0.25)
    else:
        ax.text(0.5, 0.5, "접촉 간격 데이터 없음", transform=ax.transAxes, ha="center", va="center")
        ax.set_title("접촉 시작 간격")
    fig.suptitle("보행 이벤트·heel-ball 쌍·반복 간격 진단", fontsize=13)
    return _save(fig, out_path)


def _plot_gyro(t_ms: np.ndarray, feet: dict[str, Any], analysis: dict[str, Any], out_path: Path) -> Path:
    fig, axes = plt.subplots(2, 1, figsize=(13.5, 7), gridspec_kw={"height_ratios": [3, 1.3]})
    first_ms = analysis["time"]["t_ms_first"]
    t_sec = _rel_sec(t_ms, first_ms)
    ax = axes[0]
    colors = {"left": "#1f6b4f", "right": "#2e5d7a"}
    any_gyro = False
    for side in ("left", "right"):
        foot = feet.get(side) or {}
        gyro = foot.get("gyro_bias_corrected") if foot.get("gyro_bias_corrected") is not None else foot.get("gyro")
        if gyro is None:
            continue
        g = np.asarray(gyro, dtype=np.float64)
        if g.ndim != 2 or g.shape[1] != 3 or len(g) != len(t_ms):
            continue
        mag = np.linalg.norm(g, axis=1)
        if not np.isfinite(mag).any():
            continue
        any_gyro = True
        ax.plot(t_sec, mag, linewidth=0.75, color=colors[side], label=f"{SIDE_KO[side]} |gyro|")
        side_data = analysis["sides"].get(side) or {}
        gyro_a = side_data.get("gyro") or {}
        for stop in gyro_a.get("stop_periods") or []:
            ax.axvspan(_rel_sec(np.array([stop["start_ms"]]), first_ms)[0], _rel_sec(np.array([stop["end_ms"]]), first_ms)[0],
                       color=colors[side], alpha=0.12)
    if any_gyro:
        cfg = analysis["config"]
        ax.axhline(float(cfg["gyro_rest_threshold_rad_s"]), color="#6b7280", linestyle="--", linewidth=0.9, label=f"저회전 후보 기준 {cfg['gyro_rest_threshold_rad_s']} rad/s")
        ax.axhline(float(cfg["gyro_activity_threshold_rad_s"]), color="#b45309", linestyle=":", linewidth=0.9, label=f"활동 기준 {cfg['gyro_activity_threshold_rad_s']} rad/s")
        ax.legend(fontsize=8, ncol=3)
    else:
        ax.text(0.5, 0.5, "자이로 데이터가 없어 표시할 수 없습니다.", transform=ax.transAxes, ha="center", va="center")
    ax.set_ylabel("각속도 크기 (rad/s)")
    ax.set_xlabel("기록 시작 후 시간 (초)")
    ax.set_title("자이로 크기와 저회전 후보 구간 (음영, 독립 관찰로 검증된 '정지' 아님)")
    ax.grid(alpha=0.22)

    ax2 = axes[1]
    labels = []
    rates = []
    counts = []
    bar_colors = []
    for side in ("left", "right"):
        side_data = analysis["sides"].get(side) or {}
        if not side_data.get("available"):
            continue
        align = (side_data.get("gyro") or {}).get("gyro_contact_alignment") or {}
        if not align.get("available"):
            continue
        labels.append(SIDE_KO[side])
        rates.append((align.get("aligned_event_rate") or 0.0) * 100.0)
        counts.append((align.get("aligned_event_count", 0), align.get("contact_events_checked", 0)))
        bar_colors.append(colors[side])
    if labels:
        bars = ax2.bar(labels, rates, color=bar_colors, alpha=0.85)
        for bar, (aligned, checked) in zip(bars, counts):
            ax2.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 1.5,
                     f"{aligned}/{checked}", ha="center", va="bottom", fontsize=8)
        ax2.set_ylim(0, 105)
        ax2.set_ylabel("정렬 비율 (%)")
        ax2.set_title("heel 접촉 ±200ms 내 자이로 활동 기준 충족 비율 (탐색적)")
    else:
        ax2.text(0.5, 0.5, "접촉-자이로 정렬 데이터 없음", transform=ax2.transAxes, ha="center", va="center")
        ax2.set_title("접촉-자이로 정렬")
    ax2.grid(axis="y", alpha=0.25)
    fig.suptitle("자이로 움직임·저회전 후보·접촉 정렬", fontsize=13)
    return _save(fig, out_path)


def _plot_bilateral_design(analysis: dict[str, Any], out_path: Path) -> Path:
    fig, axes = plt.subplots(2, 2, figsize=(13.5, 8))
    bilateral = analysis["bilateral"]
    ax = axes[0, 0]
    if bilateral.get("available"):
        heel_b = bilateral.get("heel_only_support") or {}
        obs_b = bilateral.get("observed_sites_support") or {}
        metrics = [
            ("이중지지", "heel_double_support_ratio", "observed_sites_double_support_ratio"),
            ("왼발 단일지지", "heel_left_single_support_ratio", "observed_sites_left_single_support_ratio"),
            ("오른발 단일지지", "heel_right_single_support_ratio", "observed_sites_right_single_support_ratio"),
        ]
        x = np.arange(len(metrics))
        heel_vals = [(heel_b.get(hk) or 0.0) * 100.0 if heel_b.get(hk) is not None else 0.0 for _, hk, _ in metrics]
        obs_vals = [(obs_b.get(ok) or 0.0) * 100.0 if obs_b.get(ok) is not None else 0.0 for _, _, ok in metrics]
        ax.bar(x - 0.18, heel_vals, width=0.36, color="#a55a0a", alpha=0.88, label="뒤꿈치 접촉만")
        ax.bar(x + 0.18, obs_vals, width=0.36, color="#7c3aed", alpha=0.88, label="heel 또는 ball 두 지점")
        for xi, hv, ov in zip(x, heel_vals, obs_vals):
            ax.text(xi - 0.18, hv + 1.0, f"{hv:.1f}", ha="center", va="bottom", fontsize=7.5)
            ax.text(xi + 0.18, ov + 1.0, f"{ov:.1f}", ha="center", va="bottom", fontsize=7.5)
        ax.set_xticks(x, [m[0] for m in metrics])
        ax.set_ylim(0, 105)
        ax.set_ylabel("관측 샘플 비율 (%)")
        ax.set_title(f"양발 지지 비율 비교 (heel-only 품질: {heel_b.get('quality', 'NA')}, two-site 품질: {obs_b.get('quality', 'NA')})")
        ax.legend(fontsize=7.5)
        note = (
            f"heel 접촉 지속 차이 {bilateral.get('gait_timing', {}).get('left_right_heel_contact_duration_asymmetry_ms')} ms · "
            f"교대 간격 CV {bilateral.get('gait_timing', {}).get('left_right_alternating_step_interval_cv')}"
        )
        ax.text(0.02, 0.95, note, transform=ax.transAxes, va="top", fontsize=8, color="#374151")
    else:
        ax.axis("off")
        ax.text(0.5, 0.55, "양발 지지 비율 계산 불가", ha="center", va="center", fontsize=13)
        ax.text(0.5, 0.42, f"사유: {bilateral.get('reason') or bilateral.get('quality_reasons')}", ha="center", va="center", fontsize=9, color="#b91c1c")
        ax.set_title("양발 지지 비율 비교")
    ax.grid(axis="y", alpha=0.22)

    design = analysis.get("sensor_design_validation") or {}
    design_sides = design.get("sides") or {}
    ax = axes[0, 1]
    categories = ["heel", "ball", "둘 다", "둘 중 하나", "둘 다 아님"]
    keys = ["heel_contact_ratio", "ball_contact_ratio", "both_heel_and_ball_contact_ratio", "either_heel_or_ball_contact_ratio", "neither_contact_ratio"]
    x = np.arange(len(categories))
    shown = False
    for s_idx, side in enumerate(("left", "right")):
        site = (design_sides.get(side) or {}).get("site_effect") or {}
        if not site.get("available"):
            continue
        vals = [(site.get(k) or 0.0) * 100.0 for k in keys]
        ax.bar(x + (s_idx - 0.5) * 0.2, vals, width=0.38, label=SIDE_KO[side], alpha=0.86,
               color={"left": "#1f6b4f", "right": "#2e5d7a"}[side])
        shown = True
    if shown:
        ax.set_xticks(x, categories)
        ax.set_ylabel("관측 샘플 비율 (%)")
        ax.set_ylim(0, 108)
        ax.set_title("측정 위치별 접촉 상태 비율 (두 지점 관측, 발 전체 아님)")
        ax.legend(fontsize=8)
    else:
        ax.text(0.5, 0.5, "측정 위치 민감도 데이터 없음", transform=ax.transAxes, ha="center", va="center")
        ax.set_title("측정 위치별 접촉 상태 비율")
    ax.grid(axis="y", alpha=0.22)

    ax = axes[1, 0]
    names = []
    raw_counts = []
    masked_counts = []
    cols = []
    for side in ("left", "right"):
        ablation = (design_sides.get(side) or {}).get("saturation_ablation") or {}
        for part, color in (("heel", "#a55a0a"), ("ball", "#7c3aed")):
            block = ablation.get(part) or {}
            if not block.get("available"):
                continue
            names.append(f"{SIDE_KO[side]}\n{part}")
            raw_counts.append(block.get("raw_gait_contact_count") or 0)
            masked_counts.append(block.get("masked_gait_contact_count") or 0)
            cols.append(color)
    if names:
        x = np.arange(len(names))
        ax.bar(x - 0.18, raw_counts, width=0.36, color=cols, alpha=0.88, label="원본")
        ax.bar(x + 0.18, masked_counts, width=0.36, color=cols, alpha=0.45, hatch="//", label="포화 샘플 결측 처리 후")
        for xi, rv, mv in zip(x, raw_counts, masked_counts):
            ax.text(xi - 0.18, rv + 0.3, str(rv), ha="center", va="bottom", fontsize=7.5)
            ax.text(xi + 0.18, mv + 0.3, str(mv), ha="center", va="bottom", fontsize=7.5)
        ax.set_xticks(x, names)
        ax.set_ylabel("유효 접촉 이벤트 수")
        ax.set_title("포화 샘플을 결측 처리한 민감도 분석")
        ax.legend(fontsize=8)
    else:
        ax.text(0.5, 0.5, "포화 민감도 데이터 없음", transform=ax.transAxes, ha="center", va="center")
        ax.set_title("포화 민감도 분석")
    ax.grid(axis="y", alpha=0.22)

    ax = axes[1, 1]
    names = []
    sat_vals = []
    quality_labels = []
    cols = []
    for side in ("left", "right"):
        side_data = analysis["sides"].get(side) or {}
        if not side_data.get("available"):
            continue
        for part, color in (("heel", "#a55a0a"), ("ball", "#7c3aed")):
            st = side_data.get(part) or {}
            sat = st.get("saturation_ratio")
            if sat is None:
                continue
            names.append(f"{SIDE_KO[side]}\n{part}")
            sat_vals.append(float(sat) * 100.0)
            quality_labels.append(st.get("quality", "NA"))
            cols.append(color)
    if names:
        bars = ax.bar(names, sat_vals, color=cols, alpha=0.85)
        ax.axhline(float(analysis["config"]["max_saturation_ratio_valid"]) * 100.0, color="#b91c1c", linestyle="--", linewidth=0.9, label="유효 기준 10%")
        ax.axhline(float(analysis["config"]["max_saturation_ratio_limited"]) * 100.0, color="#b45309", linestyle=":", linewidth=0.9, label="제한 기준 30%")
        for bar, q in zip(bars, quality_labels):
            ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 1.5, q, ha="center", va="bottom", fontsize=8)
        ax.set_ylim(0, 108)
        ax.set_ylabel("ADC 4095 포화 비율 (%)")
        ax.set_title("센서별 포화 비율과 품질 상태")
        ax.legend(fontsize=8)
    else:
        ax.text(0.5, 0.5, "포화 품질 데이터 없음", transform=ax.transAxes, ha="center", va="center")
        ax.set_title("센서별 포화 비율과 품질 상태")
    ax.grid(axis="y", alpha=0.22)
    fig.suptitle("양발 지지 기반 구분 · 센서 위치·포화 영향 검증", fontsize=13)
    return _save(fig, out_path)


def _plot_rag_gate(analysis: dict[str, Any], out_path: Path) -> Path:
    rag = analysis["rag_evidence"]
    rows: list[dict[str, Any]] = []
    for item in rag.get("included", []):
        rows.append({
            "group": item["metric_group"], "quality": item.get("quality"),
            "rag": "포함", "reason": "모든 품질·검증 조건 충족",
        })
    for item in rag.get("excluded", []):
        reasons = item.get("reasons") or []
        if isinstance(reasons, str):
            reasons = [reasons]
        rows.append({
            "group": item["metric_group"], "quality": item.get("quality"),
            "rag": "제외", "reason": "; ".join(str(x) for x in reasons),
        })
    line_h_in = 0.165
    title_h_in = 0.40
    header_h_in = 0.42
    bottom_pad_in = 0.45
    for row in rows:
        row["group_wrapped"] = textwrap.fill(row["group"], width=34, break_long_words=True)
        row["reason_wrapped"] = textwrap.fill(row["reason"], width=72, break_long_words=True) if row["reason"] else "-"
        lines = max(len(row["group_wrapped"].splitlines()), len(row["reason_wrapped"].splitlines()), 1)
        row["height_in"] = lines * line_h_in + 0.10
    total_h_in = title_h_in + header_h_in + sum(row["height_in"] for row in rows) + bottom_pad_in
    fig_h_in = max(3.2, total_h_in)
    fig = plt.figure(figsize=(15, fig_h_in))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.axis("off")
    col_x = [0.018, 0.30, 0.415, 0.48]
    y_in = 0.12
    fig.text(0.5, 1 - y_in / fig_h_in, "품질 게이트와 RAG 근거 포함/제외 현황", ha="center", va="top", fontsize=13)
    y_in += title_h_in
    fig.text(
        0.018, 1 - y_in / fig_h_in,
        f"RAG 근거 품질 게이트 — 포함 {len(rag.get('rag_eligible_metric_groups', []))}개 / 제외 {len(rag.get('excluded', []))}개",
        ha="left", va="top", fontsize=10.5,
    )
    y_in += 0.22
    headers = ["지표 그룹", "품질", "RAG", "사유"]
    for x, h in zip(col_x, headers):
        fig.text(x, 1 - y_in / fig_h_in, h, ha="left", va="top", fontsize=9.5)
    y_in += 0.20
    line_y = 1 - y_in / fig_h_in
    ax.plot([0.008, 0.992], [line_y, line_y], transform=fig.transFigure, color="#9ca3af", linewidth=0.8)
    y_in += 0.045
    color_map = {"valid": "#dcfce7", "limited": "#fef3c7", "unavailable": "#e5e7eb", "blocked": "#fecaca", "diagnostic_only": "#dbeafe"}
    y_top_in = y_in
    for row in rows:
        top_in = y_in
        height_in = row["height_in"]
        q_raw = str(row.get("quality"))
        bg = color_map.get(q_raw, "#f3f4f6")
        rect_y = 1 - (top_in + height_in) / fig_h_in
        ax.add_patch(plt.Rectangle((0.006, rect_y), 0.988, height_in / fig_h_in, transform=fig.transFigure,
                                   facecolor=bg, edgecolor="none", alpha=0.65, zorder=0))
        text_y = 1 - (top_in + 0.045) / fig_h_in
        fig.text(col_x[0], text_y, row["group_wrapped"], ha="left", va="top", fontsize=8.2, linespacing=1.15)
        fig.text(col_x[1], text_y, QUALITY_KO.get(q_raw, q_raw), ha="left", va="top", fontsize=8.2)
        fig.text(col_x[2], text_y, row["rag"], ha="left", va="top", fontsize=8.2)
        fig.text(col_x[3], text_y, row["reason_wrapped"], ha="left", va="top", fontsize=7.6, linespacing=1.15)
        y_in += height_in
    if not rows:
        fig.text(0.5, 0.5, "RAG 근거 그룹이 없습니다.", ha="center", va="center", fontsize=11)
    return _save(fig, out_path, tight=False)


def generate_all_figures(
    t_ms: Any,
    feet: dict[str, Any],
    analysis: dict[str, Any],
    out_dir: str | Path,
) -> list[Path]:
    setup_korean_font()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    t = np.asarray(t_ms, dtype=np.float64)
    feet = feet or {}
    paths = [
        _plot_pressure_contacts(t, feet, analysis, out / "01_pressure_contacts.png"),
        _plot_pairing_gait(analysis, out / "02_pairing_gait_timing.png"),
        _plot_gyro(t, feet, analysis, out / "03_gyro_quality.png"),
        _plot_bilateral_design(analysis, out / "04_bilateral_sensor_design.png"),
        _plot_rag_gate(analysis, out / "05_rag_quality_gate.png"),
    ]
    return paths

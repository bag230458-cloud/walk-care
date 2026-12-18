"""뒤꿈치·발볼 압력 두 줄에서 걸음새 지표를 뽑는다. 학습(공개 데이터)과 서버(슬리퍼)가 같은 함수를 쓴다.

센서마다 힘의 크기가 다르므로 크기는 쓰지 않고 닿은 시각만 쓴다.
"""
import numpy as np

HZ = 50  # 슬리퍼 전송 주기. 학습 자료(100Hz)도 여기에 맞춘다.
WINDOW_S = 30
MIN_STRIDES = 12  # 한 발 기준. 이보다 적으면 None
FEATURES = ["stride_s", "stance_pct", "stride_cv_pct", "stance_cv_pct", "stance_diff_pct", "stride_diff_pct", "heel_to_ball_pct"]


def contact(x):
    """센서마다 자기 최댓값의 12%에서 닿음, 6%에서 떨어짐으로 본다."""
    x = np.asarray(x, float)
    lo, hi = np.percentile(x, [5, 95])
    if hi - lo <= 0:
        return np.zeros(len(x), bool)
    level = (x - lo) / (hi - lo)
    state = np.where(level > 0.12, 1, np.where(level < 0.06, 0, -1))
    state[0] = max(state[0], 0)
    last = np.maximum.accumulate(np.where(state >= 0, np.arange(len(x)), 0))
    return state[last] == 1


def _runs(on, hz):
    """0.06초보다 짧은 끊김은 잇고 [시작, 끝) 목록을 돌려준다."""
    edge = np.flatnonzero(np.diff(np.r_[False, on, False].astype(int))).reshape(-1, 2)
    out = []
    for a, b in edge:
        if out and a - out[-1][1] < 0.06 * hz:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out if b - a >= 0.2 * hz]


def _foot(heel, ball, hz):
    h, b = contact(heel), contact(ball)
    on = h | b
    steps = []
    runs = _runs(on, hz)
    for (a, e), (a2, _) in zip(runs, runs[1:]):
        stride, stance = (a2 - a) / hz, (e - a) / hz
        if not 0.6 <= stride <= 2.5 or not 0.3 <= stance / stride <= 0.9:
            continue  # 돌아서기, 멈춤, 검출 실패
        first_ball = np.flatnonzero(b[a:e])
        steps.append((stride, stance, first_ball[0] / hz / stride * 100 if len(first_ball) else np.nan))
    return np.array(steps).reshape(-1, 3)



def _usual(v):
    """중앙값에서 20% 넘게 벗어난 걸음은 돌아서기로 보고 뺀다."""
    return v[np.abs(v - np.median(v)) <= 0.2 * np.median(v)]


def _cv(v):
    v = _usual(v)
    return np.std(v) / np.mean(v) * 100


def extract(l_heel, l_ball, r_heel, r_ball, hz=HZ):
    """한 구간(약 30초)의 지표. 걸음이 모자라면 None."""
    L, R = _foot(l_heel, l_ball, hz), _foot(r_heel, r_ball, hz)
    if len(L) < MIN_STRIDES or len(R) < MIN_STRIDES:
        return None
    # 50Hz에서는 중앙값이 20ms 단위로 끊기므로 평균을 쓴다.
    (ls, lt), (rs, rt) = [[np.mean(_usual(f[:, i])) for i in (0, 1)] for f in (L, R)]
    stride, stance = (ls + rs) / 2, (lt + rt) / 2
    return {
        "stride_s": stride,
        "stance_pct": stance / stride * 100,
        "stride_cv_pct": (_cv(L[:, 0]) + _cv(R[:, 0])) / 2,
        "stance_cv_pct": (_cv(L[:, 1]) + _cv(R[:, 1])) / 2,
        "stance_diff_pct": abs(lt - rt) / stance * 100,
        "stride_diff_pct": abs(ls - rs) / stride * 100,
        "heel_to_ball_pct": np.nanmean(np.r_[L[:, 2], R[:, 2]]),
    }

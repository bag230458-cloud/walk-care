"""B05 analysis constants (demo-1; not field-validated operating thresholds)."""
from __future__ import annotations

WEIGHTS_VERSION = "demo-1"

# Daily validity (data-quality contract, demo-1)
VALID_WEAR_MIN = 60

# Trend / baseline
BASELINE_MAX_DAYS = 28
BASELINE_MIN_DAYS = 5
MAD_FLOOR_RATIO = 0.05
SUDDEN_Z = -3.5
SUDDEN_FIRST_DAY_RATIO = 0.75
SUDDEN_RECOVERY_DAYS = 2
GRADUAL_RECENT_DAYS = 14
GRADUAL_MIN_PRIOR_DAYS = 5
GRADUAL_CUSUM_DRIFT = 0.5
GRADUAL_CUSUM_LIMIT = 4.0
GRADUAL_MIN_RUN = 5
GRADUAL_RECENT_MEDIAN_RATIO = 0.80

# Care score weights (P07)
ACTIVITY_MAX_PTS = 40
ACTIVITY_FULL_DROP_RATIO = 0.60
STABILITY_MAX_PTS = 20
STABILITY_FULL_WORSEN_RATIO = 0.50
WELFARE_GAP_PTS = (30, 15, 0)
WELFARE_GAP_MAX_PTS = 30
WELFARE_GAP_AREAS = (
    "daily_living_mobility",
    "safety_check",
    "social_participation",
    "meal_support",
)
WELFARE_GAP_AREA_LABELS = {
    "daily_living_mobility": "일상생활 및 이동 지원",
    "safety_check": "안전 확인",
    "social_participation": "사회참여",
    "meal_support": "식사 지원",
}
SERVICE_AREA_MAP = {
    "WLF00003191": ("daily_living_mobility", "safety_check"),
    "WLF00001093": ("safety_check",),
    "WLF00003248": ("daily_living_mobility", "safety_check"),
    "WLF00000103": ("daily_living_mobility", "safety_check"),
    "WLF00002518": ("daily_living_mobility", "social_participation"),
    "WLF00001155": ("social_participation",),
    "WLF00006237": ("safety_check",),
    "WLF00005567": ("social_participation",),
}
AREA_KEYWORDS = {
    "meal_support": ("급식", "식사", "도시락", "영양", "밥"),
    "daily_living_mobility": ("돌봄", "방문", "재가", "요양", "이동", "교통", "보행", "장보기", "가사"),
    "safety_check": ("안부", "응급", "안전", "우편", "독거", "모니터링"),
    "social_participation": ("사회", "여가", "일자리", "상담", "외로움", "정신", "문화", "복지관", "교실", "동아리"),
}
ENVIRONMENT_WARNING_PTS = 10
ENVIRONMENT_ADVISORY_PTS = 6
ENVIRONMENT_UNKNOWN_RANGE = (0, 10)
LEVEL_WATCH_MIN = 60
LEVEL_HIGH_MIN = 80
STABILITY_METRICS = ("stride_cv_pct", "stance_diff_pct", "heel_to_ball_ms")

# Gait profile windows
PROFILE_WINDOW_SECONDS = (10, 30)
WINDOW_MIN_STRIDES = {10: 4, 30: 10}
PROFILE_MIN_WINDOWS = {10: 20, 30: 8}
FEATURE_GROUPS = {
    "stride": ("stride_ms", "걸음 간격", "ms"),
    "variation": ("stride_cv_pct", "걸음 간격의 변동", "%"),
    "stance": ("stance_ms", "발이 닿아 있는 시간", "ms"),
    "transfer": ("heel_to_ball_ms", "뒤꿈치에서 발볼까지 걸린 시간", "ms"),
    "balance": ("stance_diff_pct", "좌우 접지 시간 차이", "%"),
}
PROFILE_MAD_FLOORS = {
    "stride_ms": 20.0,
    "stride_cv_pct": 1.0,
    "stance_ms": 20.0,
    "heel_to_ball_ms": 20.0,
    "stance_diff_pct": 3.0,
}
DEVIATION_Z_LIMIT = 3.5
DEVIATION_MIN_GROUPS = 2
DEVIATION_REQUIRED_OUT_GROUPS = 2
LIVE_DEVIATION_WINDOW_S = 10
LIVE_DEVIATION_WINDOWS = 2
LIVE_DEVIATION_STEP_S = 5

# Step quality / pause
MIN_STANCE_MS = 100
MAX_STANCE_MS = 3000
MIN_STRIDE_MS = 400
MAX_STRIDE_MS = 3000
STILL_MIN_S = 50
NIGHT_START_HOUR = 22
NIGHT_END_HOUR = 6

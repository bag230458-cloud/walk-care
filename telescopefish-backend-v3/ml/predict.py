"""gait_model.json으로 걸음새 점수를 계산한다. 표준 라이브러리만 쓴다.

점수는 0~1이고 클수록 불안정한 쪽이다. 질병이나 낙상을 판정하는 값이 아니다.
"""
import json
import math
from pathlib import Path

MODEL = json.loads((Path(__file__).parent / "gait_model.json").read_text(encoding="utf-8"))


def gait_score(features, model=MODEL):
    """features는 features.extract()의 결과. 걸음이 모자라 None이면 None을 그대로 돌려준다."""
    if features is None:
        return None
    z = model["intercept"]
    for name, fill, mean, scale, coef in zip(*(model[k] for k in ("features", "fill", "mean", "scale", "coef"))):
        v = features.get(name)
        v = fill if v is None or math.isnan(v) else v
        z += coef * (v - mean) / scale
    return 1 / (1 + math.exp(-z))

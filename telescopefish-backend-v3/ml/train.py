"""걸음새 분류 모델을 학습하고 평가한다.

자료: PhysioNet "Gait in Parkinson's Disease" 1.0.0 (Open Data Commons Attribution License v1.0)
입력: 한 발 센서 8개 중 슬리퍼와 같은 자리인 뒤꿈치 1개, 엄지 쪽 발볼 1개만 사용, 50Hz로 낮춤
정답: 일어나 걷기 검사(TUG) 12초 이상 (CDC STEADI 기준). 병명은 정답으로 쓰지 않는다.
나누기: 사람 단위. 같은 사람의 구간이 학습과 평가에 함께 들어가지 않는다.

사용법: python ml/train.py <gaitpdb 폴더>
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from features import FEATURES, HZ, WINDOW_S, extract
from predict import gait_score

TUG_LIMIT = 12
SENSITIVITY = 0.8  # 놓치는 사람을 줄이려고 학습 자료에서 80%를 잡는 점을 기준으로 삼는다
src, here = Path(sys.argv[1]), Path(__file__).parent

# --- 자료 읽기: 평소 걷기(01)만. 암산하며 걷기(10), 박자 맞춰 걷기(02~07)는 뺀다
people = pd.read_csv(src / "demographics.txt", sep="\t", usecols=range(12)).dropna(subset=["ID"]).set_index("ID")
rows, windows = [], 0
for path in sorted(src.glob("*_01.txt")):
    pid = path.stem.split("_")[0]
    raw = np.loadtxt(path)[:: 100 // HZ][5 * HZ:]  # 출발 5초는 뺀다
    for i in range(0, len(raw) - WINDOW_S * HZ + 1, WINDOW_S * HZ):
        w = raw[i : i + WINDOW_S * HZ]
        windows += 1
        f = extract(w[:, 1], w[:, 7], w[:, 9], w[:, 15])  # L1, L7, R1, R7
        if f:
            rows.append({"id": pid, **f})
data = pd.DataFrame(rows).join(people[["Study", "Group", "Age", "TUAG"]], on="id").dropna(subset=["TUAG"]).reset_index(drop=True)
data["y"] = (data.TUAG >= TUG_LIMIT).astype(int)
person = data.groupby("id").agg(y=("y", "first"), Study=("Study", "first"), Group=("Group", "first"), Age=("Age", "first"))
print(f"구간 {windows}개 중 TUG 기록이 있고 걸음이 충분한 구간 {len(data)}개, {len(person)}명 (12초 이상 {person.y.sum()}명)")

MODELS = {
    "로지스틱 회귀": lambda: make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000)),
    "랜덤 포레스트": lambda: make_pipeline(SimpleImputer(strategy="median"), RandomForestClassifier(400, min_samples_leaf=8, class_weight="balanced_subsample", random_state=0, n_jobs=-1)),
}


def fit_predict(make, cols, train, test):
    """구간마다 확률을 내고 사람별로 평균한다."""
    tr, te = data[data.id.isin(train)], data[data.id.isin(test)]
    weight = 1 / tr.groupby("id").id.transform("size")  # 오래 걸은 사람이 더 크게 반영되지 않게
    m = make()
    m.fit(tr[cols], tr.y, **{f"{m.steps[-1][0]}__sample_weight": weight})
    out = lambda d: pd.Series(m.predict_proba(d[cols])[:, 1], index=d.id).groupby(level=0).mean()
    return out(te), out(tr)


def cut(scores):
    """학습한 사람들 안에서만 기준점을 정한다."""
    return np.quantile(scores[person.y[scores.index] == 1], 1 - SENSITIVITY)


def cross_validate(make, cols, repeats=10):
    probs, hits = [], []
    for seed in range(repeats):
        p, h = pd.Series(index=person.index, dtype=float), pd.Series(index=person.index, dtype=float)
        strata = person.Study + person.y.astype(str)
        for a, b in StratifiedKFold(5, shuffle=True, random_state=seed).split(person, strata):
            te, tr = fit_predict(make, cols, person.index[a], person.index[b])
            p[te.index], h[te.index] = te, (te >= cut(tr)).astype(float)
        probs.append(p)
        hits.append(h)
    auc = [roc_auc_score(person.y, p) for p in probs]
    mean = pd.concat(probs, axis=1).mean(axis=1)
    rng, boot = np.random.default_rng(0), []
    while len(boot) < 2000:
        i = rng.integers(0, len(person), len(person))
        if 0 < person.y.iloc[i].sum() < len(i):
            boot.append(roc_auc_score(person.y.iloc[i], mean.iloc[i]))
    h = pd.concat(hits, axis=1).mean(axis=1)
    return {"auc": np.mean(auc), "ci95": list(np.percentile(boot, [2.5, 97.5])), "sensitivity": h[person.y == 1].mean(), "specificity": 1 - h[person.y == 0].mean()}


report = {}
print("\n사람 단위 5겹 교차검증 10회")
for name, make in MODELS.items():
    report[name] = r = cross_validate(make, FEATURES)
    print(f"  {name}: AUC {r['auc']:.2f} (95% {r['ci95'][0]:.2f}~{r['ci95'][1]:.2f}), 민감도 {r['sensitivity']:.0%}, 특이도 {r['specificity']:.0%}")
report["나이만"] = r = cross_validate(MODELS["로지스틱 회귀"], ["Age"])
report["나이와 걸음새"] = r2 = cross_validate(MODELS["로지스틱 회귀"], [*FEATURES, "Age"])
print(f"  비교: 나이만 쓴 경우 AUC {r['auc']:.2f}, 나이와 걸음새를 같이 쓴 경우 AUC {r2['auc']:.2f}")

print("\n연구 하나를 통째로 빼고 평가 (다른 환경에서도 되는지)")
report["leave_one_study_out"] = {}
for study in person.Study.unique():
    test = person.index[person.Study == study]
    te, _ = fit_predict(MODELS["로지스틱 회귀"], FEATURES, person.index.difference(test), test)
    report["leave_one_study_out"][study] = auc = roc_auc_score(person.y[te.index], te)
    print(f"  {study}: {len(test)}명, AUC {auc:.2f}")

# --- 전체로 다시 학습해 계수만 저장. 서버는 scikit-learn 없이 계산할 수 있다
model = MODELS["로지스틱 회귀"]().fit(data[FEATURES], data.y, logisticregression__sample_weight=1 / data.groupby("id").id.transform("size"))
impute, scale, lr = [s for _, s in model.steps]
score = pd.Series(model.predict_proba(data[FEATURES])[:, 1], index=data.id).groupby(level=0).mean()
best = report["로지스틱 회귀"]
out = {
    "version": "gait-lr-1", "features": FEATURES, "hz": HZ, "window_s": WINDOW_S,
    "fill": impute.statistics_.round(4).tolist(), "mean": scale.mean_.round(4).tolist(), "scale": scale.scale_.round(4).tolist(),
    "coef": lr.coef_[0].round(4).tolist(), "intercept": round(float(lr.intercept_[0]), 4), "threshold": round(float(cut(score)), 3),
    "trained_on": {"dataset": "PhysioNet gaitpdb 1.0.0", "people": len(person), "positive": int(person.y.sum()), "windows": len(data), "label": f"TUG {TUG_LIMIT}초 이상"},
    "evaluation": {k: (np.round(v, 3).tolist()) for k, v in best.items()}, "leave_one_study_out_auc": {k: round(v, 3) for k, v in report["leave_one_study_out"].items()},
}
saved = [gait_score(r, out) for r in data[FEATURES].to_dict("records")]
assert np.allclose(saved, model.predict_proba(data[FEATURES])[:, 1], atol=1e-3), "저장한 계수와 모델의 결과가 다르다"
out["evaluation"]["auc_age_only"], out["evaluation"]["auc_with_age"] = round(r["auc"], 3), round(r2["auc"], 3)
(here / "gait_model.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("\n영향이 큰 지표:", ", ".join(f"{FEATURES[i]} {lr.coef_[0][i]:+.2f}" for i in np.argsort(-abs(lr.coef_[0]))))

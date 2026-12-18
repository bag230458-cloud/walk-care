# 3A PMData 장기 활동량 분석 및 이상 탐지 검증 보고

## 1. 데이터 출처·라이선스·확보 범위

- 공식 설명: https://datasets.simula.no/pmdata/ — PMData는 Fitbit Versa 2, PMSys, Google Forms로 16명을 약 5개월간 기록한 lifelogging 데이터.
- 데이터 저장소: https://osf.io/vx4bk/
- 라이선스: **Creative Commons Attribution 4.0 International (CC BY 4.0)**. 논문 인용 DOI 10.1145/3339825.3394926.
- 이번 분석에는 참여자 p01~p16의 Fitbit **`steps.json`만** OSF에서 내려받았다(16개, 약 75MB). 사진·설문·Google Forms·PMSys·다른 Fitbit 파일은 다운로드하지 않았다.
- 다운로드 매니페스트: `ml/data/raw/pmdata/download_manifest.json`; 스크립트 `ml/experiments/pmdata_download.py`.

## 2. EDA 및 전처리

- 16명, 파일별 원시 분 단위 레코드 48,629~218,836행. 날짜 범위 2019-11-01~2020-03-31(참여자별 상이).
- 분 단위 `value`는 모두 문자열 숫자 0~219로 결측 문자열/음수는 없었다. Fitbit steps.json의 분 단위 행이 없는 시간은 **누락**으로 보았고 0으로 채우지 않았다. 행이 있으면서 value=0인 분은 **실제 0**으로 보존했다.
- 중복 timestamp: 같은 값 중복은 1개로 합쳤고(중복 초과 행 626개 제거), 서로 다른 값이 같은 시각에 있는 경우가 p01의 2020-03-29에 1일 있어 해당 일자를 임의 선택하지 않고 제외했다.
- **분석용 유효일 기준**: 하루 1,440분 중 분 단위 관측이 **360분(6시간, 25%) 이상**이고 중복 시각 충돌이 없는 날. 이는 PMData 공식·임상 기준이 아니라 분석을 위해 사전에 정한 기준이다.
  - 전체 달력일 2,297일 중 **유효일 2,004일**, 결측일 119일, 관측 불충분 174일, 제외 293일(12.8%).
  - 유효일 관찰 걸음 수(분 단위 합, 누락 분 보정 없음): 평균 11,936.0, 중앙값 11,681, 표준편차 5,980.1, MAD 4,124.0.
  - 참여자별 유효일 수 65(p13)~151(p01, p06). 유효일 평균 걸음 수는 1,931(p16)~16,412(p08)로 참여자 차이가 컸다.
  - 최대 연속 결측 일수는 p13 29일, p03 23일, p12 9일이었다.
- 시간대별(관측 분당 평균 걸음)로 14~17시경 활동이 높고 새벽 0~5시가 낮은 패턴을 확인했으며 요일별 차이는 상대적으로 작았다. 누락 분은 0으로 채우지 않고 관측된 분만 분모로 사용했다.
- 산출물: `processed/daily_steps.csv`, `processed/participant_meta.json`, `results/eda_summary.json`, `results/participant_summary.csv`, `results/hourly_pattern.csv`, `results/weekday_pattern.csv`, `results/hourly_heatmap_values.csv`.

## 3. 개인별 기준선·누수 방지

- 기존 `app/activity.py`와 `app/baseline.py`를 그대로 호출했다: 참여자별 독립, 날짜 오름차순, 직전 최대 28개 유효일 중앙값 m·MAD·표본표준편차 σ, Modified Z, CUSUM, 기존 MAD/σ=0 보류, 결측 처리, 기준선 동결·회복 규칙 변경 없음.
- 유효일만 steps를 넣고 결측/불충분일은 None·quality=missing/insufficient로 전달했다. 실제 0걸음은 quality=valid·steps=0으로 전달했다.
- 시간순 처리로 미래 데이터를 참조하지 않음: 미래 구간 값을 크게 바꿔도 과거 각 일자의 m·z·s·상태가 동일함을 테스트로 확인했다(`tests/test_3a_pmdata.py`).

## 4. 활동량 감소 시나리오

- 대상: PMData 16명 전원. 각 참여자의 전체 기간에서 **사전 고정 규칙**으로 실험 시작일을 선택했다: 직전 유효일 28일 이상 + 시작일부터 7일 연속 유효일 + 8일 관찰 가능. 모델 결과를 보고 시작일을 고르지 않았다. 참여자별 시작일은 `results/scenario_participants.json`.
- 원본 `original_control`과 인위적 주입 데이터를 분리했다(원본 steps는 보존).
  - `original_control`: 동일 기간 원본 유지
  - `drop_20/40/60/80pct_7d`: 각 날짜 원본 steps×(1−0.20/0.40/0.60/0.80)을 7일간 유지, day7 원본
  - `gradual_60pct_7d`: day0 원본×(1−0.60×1/7) … day6 원본×0.40, day7 원본
  - `one_day_drop_60pct_recovery`: day0만 원본×0.40, day1부터 원본
  - `missing_two_days`: day0·day1 quality=missing(steps=None), day2부터 원본
  - `actual_zero_steps`: day0 유효 관측 steps=0, day1부터 원본
- **평가 정의**: 변화 발생일=day0(지연 0일), 7일 이내 탐지=day0부터 day7까지(지연 0~7일) 첫 활동 경보. 8일간 관찰.
- 비교 알고리즘(기존 규칙을 변경하지 않고 기존 산출 필드로 분리): `modified Z 단독`=기존 Z≤−3.5 2일 연속 규칙, `CUSUM 단독`=기존 d>0 2일 연속·S>4 규칙, `MAD+CUSUM 결합`=기존 `activity_signal`.

## 5. 알고리즘 비교 결과 (16명 기준)

| 시나리오 | MAD Z 단독 7일내 | CUSUM 단독 7일내 | 결합 7일내 | 결합 평균 지연(탐지 사례) |
|---|---:|---:|---:|---:|
| 원본 유지 | 0/16 | 2/16 (12.5%) | 2/16 (12.5%) | 4.5일 |
| 20% 급감 | 1/16 (6.3%) | 4/16 (25.0%) | 4/16 (25.0%) | 2.25일 |
| 40% 급감 | 1/16 (6.3%) | 10/16 (62.5%) | 10/16 (62.5%) | 3.80일 |
| 60% 급감 | 2/16 (12.5%) | 15/16 (93.8%) | 15/16 (93.8%) | 2.73일 |
| 80% 급감 | 4/16 (25.0%) | 16/16 (100%) | 16/16 (100%) | 1.94일 |
| 7일 점진 60% | 2/16 (12.5%) | 9/16 (56.3%) | 9/16 (56.3%) | 4.22일 |
| 하루 60% 급감 후 회복 | 0/16 | 3/16 (18.8%) | 3/16 (18.8%) | 2.33일 |
| 2일 연속 결측 | 0/16 | 1/16 (6.3%) | 1/16 (6.3%) | 3.0일 |
| 실제 0걸음 1일 | 0/16 | 3/16 (18.8%) | 3/16 (18.8%) | 1.0일 |

- 결합은 CUSUM 단독과 사실상 동일했다. MAD Z 단독은 Z≤−3.5 2일 연속 조건이 엄격해 20~60% 급감 탐지율이 6.3~12.5%로 낮았고, 60~80% 급감에서는 CUSUM/결합이 93.8~100%를 7일 내 탐지했다. 점진 60% 감소는 9/16(56.3%)이었다.
- 원본 유지 기간에도 p03·p13에서 결합/CUSUM 경보가 발생했다(2/16). 원본에는 실제 이상 정답이 없으므로 이를 오탐으로 단정하지 않고 경보 발생 빈도로 기록했다. 시나리오 결과에서도 원본 동일 기간 경보 사례를 `original_control_alert_in_window`로 분리했다.
- 일시적 하루 급감 후 회복: 주입 기간(day0)에 활동 경보는 0/16이었고, 7일 창 내 경보 3/16 중 2건은 원본 대조 기간 경보(p03·p13), 1건은 원본 대조에 없던 p05의 회복 이후 경보였다(대조 clean 14명 중 1명=7.1%, CUSUM/결합). MAD Z 단독은 0/16.
- 2일 연속 결측: 주입 기간 활동 경보 0/16, 전원 `device_check` 발생(2일 연속 결측 규칙), 7일 창 내 결측 이후 원본 데이터 경보 1/16은 원본 대조 기간에도 경보가 있던 p13 사례로 결측으로 인한 잘못된 활동 경보는 0건이었다.
- 실제 0걸음 1일: 16명 모두 해당일 `quality=유효`, steps=0으로 처리됐고, 주입 당일 활동 경보는 0/16. 이후 원본 경보 3/16(2건은 원본 대조 경보, 1건 p05)이었다.
- 참여자별 결과는 `results/per_participant_detection.csv`, 일별 상세는 `results/scenario_daily_details.csv`, 요약은 `results/algorithm_performance_summary.csv`에 저장했다.

## 6. 그래프 (모두 한글, 원본/실험 데이터 구분)

- `figures/01_participant_activity_timeseries.png` — 참여자별 장기 활동량 시계열(결측 x 표시)
- `figures/02_participant_step_distribution.png` — 개인별 걸음 수 분포
- `figures/03_hourly_activity_heatmap.png` — 시간대별 활동량 히트맵(관측 분당 평균 걸음)
- `figures/04_actual_vs_personal_baseline.png` — 실제 활동량과 개인 기준선 비교(p01 원본)
- `figures/05_sharp_decline_modified_z_example.png` — 인위적 60% 급감 시 Modified Z 변화(p01, 7일 주입)
- `figures/06_gradual_decline_cusum_example.png` — 인위적 7일 점진 감소 시 CUSUM 변화(p01)
- `figures/07_algorithm_detection_rate_comparison.png` — 알고리즘별 7일 내 탐지율 비교
- `figures/08_detection_delay_by_reduction_rate.png` — 감소율별 평균 탐지 지연 비교

## 7. 해석·한계

- PMData에는 복지 위기·낙상 등 실제 이상 여부 정답 라벨이 없다. 따라서 이 결과는 **인위적으로 주입한 활동량 감소에 대한 통계적 탐지 성능**이며 실제 위기 예측 정확도나 임상 성능이 아니다.
- 관측 유효 기준(360분)은 분석용으로 사전 설정한 값이며 Fitbit 착용/동기화 누락이 많은 날을 제외했다. 이 기준을 바꾸면 포함 참여자·일수와 결과가 달라질 수 있다.
- 유효일의 steps는 관측된 분만 합산한 값이므로 관측 시간이 짧은 날은 실제 하루 활동량보다 과소집계될 수 있다. 누락 분을 0으로 채우거나 보정하지 않았다.
- CUSUM/결합은 급감 탐지에는 강했지만 원본에서도 2/16 경보가 있었고 일시적 회복·실제 0걸음 이후 후속 경보 사례가 있었다. MAD Z 단독은 민감도가 낮았다.
- 기존 서비스의 `activity.py`/`baseline.py` 규칙을 변경하지 않았고, CNN-LSTM·오른발 모델·서비스 코드·발표 DB·프론트엔드는 수정하지 않았다.

## 8. 재현 명령

```bash
.venv/bin/python ml/experiments/pmdata_download.py
.venv/bin/python ml/experiments/pmdata/eda_pmdata.py
.venv/bin/python ml/experiments/pmdata/run_scenarios.py
.venv/bin/python ml/experiments/pmdata/make_scenario_figures.py
.venv/bin/python -m pytest -q tests/test_3a_pmdata.py
.venv/bin/python -m pytest -q
```

## 9. 테스트 결과

- 전체 테스트: `.venv/bin/python -m pytest -q` → **142 passed** (기존 138 + `tests/test_3a_pmdata.py` 4개: 전처리 0/누락/불충분/충돌 구분, 시간순 기준선 미래 누수 방지, 시나리오 원본 보존·주입 규칙, PMData 처리 요약).
- 추가 실험에서 발견된 사항: 시나리오 원본 대조 기간에도 p03·p13의 자연 경보가 2건 있었고, 이를 시나리오 탐지와 분리했다. 2일 결측은 활동 경보를 만들지 않고 기기 확인(device_check)만 발생시켰으며, 실제 0걸음은 유효 관찰일로 처리됐다.

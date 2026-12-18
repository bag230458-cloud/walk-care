# 공개 검증·기존 실측 예측 재집계 정정표

> 출처: 기존 예측 CSV만 재집계(`execution_kind = reaggregation_of_existing_prediction_csv_only_no_model_execution`). 모델 재실행 재현성은 `results/reproduction_check.json`에서 별도 확인했다.
> 이 문서의 수치는 공개 SIMUL 검증 또는 정답 없는 실제 파일의 예측 집계이며, 실제 현장 성능(정확도·F1)이 아니다.

## 1. 공개 SIMUL 연속 검증 — 전체 3,776창 기준

- 후보 창: **3776개** (검증 참여자 5명, 8개 파일, true labels: standing 831 / walking 2945)
- 6채널 CNN-LSTM 보류: **7개** (0.1854%)
- 2채널 magnitude CNN-LSTM 보류: **8개** (0.2119%)
- 두 모델 동시 보류: **3개** (0.0794%)
- 둘 중 하나라도 판정(OR): **3773개** — 기존 표의 3,773의 정체
- 두 모델 모두 판정(AND, 실제 공통 구간): **3764개** (true: standing 826 / walking 2938)

### 1.1 기존 표의 3,773 추적

- 위치: `ml/experiments/right_foot/analysis/compare_magnitude_validation.py:142`
  ```python
  common = all_df[all_df["cnn_lstm_6ch_label"].notna() | all_df["mag_2ch_label"].notna()].copy()
  ```
- `OR` 마스크라 두 모델이 모두 보류한 3개 창만 빠진 **3,773**이 만들어졌다. 이를 ‘공통 창’으로 표기한 것이 원인이다.
- `metrics_block`(51~61행)은 `valid = df[df[col].notna()]`로 다시 걸러 accuracy·macro_f1을 계산한다. 그래서 기존 표의 accuracy·macro_f1 값 자체는 각 모델의 own-classified 지표와 같았지만, windows/hold_count/hold_rate는 전체 3,776 기준 보류(7, 8)가 아니라 OR 집합 안의 보류(4, 5)로 표시됐다.
- 실제 공통 구간은 `AND` 마스크 3,764창이며, 그 기준 지표는 1.2의 표에 별도로 계산했다.

### 1.2 정정된 분류 지표 (공개 SIMUL 검증)

| 모델 | 기준 | 분모(판정 창) | 보류(전체 3,776 기준) | 보류율(전체) | 정답 standing/walking | 예측 standing/walking | 혼동행렬 [[TN,FP],[FN,TP]] | Accuracy | Macro F1 |
|---|---|---:|---:|---:|---|---|---|---:|---:|
| 6ch CNN-LSTM | own classified | 3769 | 7 | 0.1854% | 828/2941 | 827/2942 | [[797,31],[30,2911]] | 0.983815 | 0.976387 |
| 6ch CNN-LSTM | both-classified common(AND, 3764) | 3764 | 0 | 0.1854% | 826/2938 | 825/2939 | [[797,29],[28,2910]] | 0.984857 | 0.977888 |
| 2ch magnitude CNN-LSTM | own classified | 3768 | 8 | 0.2119% | 826/2942 | 824/2944 | [[797,29],[27,2915]] | 0.985138 | 0.978273 |
| 2ch magnitude CNN-LSTM | both-classified common(AND, 3764) | 3764 | 0 | 0.2119% | 826/2938 | 822/2942 | [[797,29],[25,2913]] | 0.985654 | 0.979025 |

- `own classified`: 각 모델이 보류하지 않은 창만 분모로 사용(6ch 3,769 / 2ch 3,768). 보류율은 전체 3,776 기준이다.
- `both-classified common(AND)`: 두 모델 모두 보류하지 않은 3,764창을 공통 분모로 사용. 이 표 안에는 보류가 0이다.
- 1D-CNN/CNN-LSTM의 공개 연속 검증 외 다른 지표(안정/전환 구간 등)는 기존 `analysis/REPORT.md` 표를 참고하되, 위 3,773/보류율 정의는 이 정정표를 우선한다.

| 기존 표(OR 3,773 기준) | reported windows | reported classified | reported hold | reported hold rate | reported accuracy | reported macro F1 |
|---|---:|---:|---:|---:|---:|---:|
| cnn_lstm_6ch | 3773 | 3769 | 4 | 0.001060 | 0.983815 | 0.976387 |
| mag_cnn_lstm_2ch | 3773 | 3768 | 5 | 0.001325 | 0.985138 | 0.978273 |

## 2. 실제 오른발 파일(기존 예측 CSV) 재집계 — raw와 bias_corrected 분리

실제 파일 68창, 정답 라벨 없음 → 실측 정확도·F1은 **미산출**이다. 초기 정지 추정 구간이나 모델의 걷기 판정을 정답으로 확대하지 않는다.

| 입력 변형 | 모델 | 확률(walking) min / median / max | argmax(보류 전) standing/walking | 0.70 결과 walking/standing/hold | 보류율 |
|---|---|---|---|---|---:|
| raw | 6ch CNN-LSTM | 0.564313 / 0.941522 / 0.991607 | 0/68 | 47/0/21 | 30.88% |
| raw | 1D-CNN (역전 확인용) | 0.012052 / 0.112031 / 0.637976 | 66/2 | 0/55/13 | 19.12% |
| raw | LR (보조) | 0.000008 / 0.380081 / 0.967524 | 41/27 | 14/32/22 | 32.35% |
| bias_corrected | 6ch CNN-LSTM | 0.578348 / 0.943997 / 0.991537 | 0/68 | 47/0/21 | 30.88% |
| bias_corrected | 1D-CNN (역전 확인용) | 0.012041 / 0.109712 / 0.617073 | 67/1 | 0/55/13 | 19.12% |
| bias_corrected | LR (보조) | 0.000005 / 0.202505 / 0.936945 | 59/9 | 2/45/21 | 30.88% |

- raw 두 딥러닝 모델(6ch CNN-LSTM vs 1D-CNN): 둘 다 판정 **34창**, 불일치 **34창**, 동시 보류 **0창**.
- bias_corrected 두 딥러닝 모델: 둘 다 판정 **34창**, 불일치 **34창**.

### 2.1 기존 보고서와 다른 점 (원본 파일은 보존, 정정은 이 표에 기록)

| 항목 | 기존 보고서 | 재집계(CSV 기준) | 판정 |
|---|---|---|---|
| CNN-LSTM raw walking probability min/median/max | 0.570 / 0.942 / 1.000 | 0.564 / 0.942 / 0.992 | differs |
| 1D-CNN raw argmax before 0.70 (walking/standing) | walking/standing = 0/68 | walking/standing = 2/66 | differs |
| CNN-LSTM raw 0.70 counts (walking/standing/hold) | walking/standing/hold = 47/0/21 | walking/standing/hold = 47/0/21 | match |
| CNN-LSTM bias_corrected 0.70 counts | walking/standing/hold = 47/0/21 | walking/standing/hold = 47/0/21 | match |
| 1D-CNN raw 0.70 counts (walking/standing/hold) | walking/standing/hold = 0/55/13 | walking/standing/hold = 0/55/13 | match |
| 1D-CNN bias_corrected 0.70 counts | walking/standing/hold = 0/55/13 | walking/standing/hold = 0/55/13 | match |
| Both deep models classified / disagree (raw) | both_classified=34, disagree=34 | both_classified=34, disagree=34 | match |
| Both deep models classified / disagree (bias_corrected) | both_classified=34, disagree=34 | both_classified=34, disagree=34 | match |
| CNN-LSTM raw argmax (walking/standing) | walking/standing = 68/0 | walking/standing = 68/0 | match |
| Ground-truth accuracy/F1 on actual free-walking recording | not computed (no independent labels) | not computed (no independent labels) | match |

>- 확률 범위 차이의 원인은 보고서의 반올림·서술 값과 원본 예측 CSV 값의 불일치다. **CSV가 원본**이며 min 0.564313 / median 0.941522 / max 0.991607이다. 0.70 기준 결과(47/0/21)는 동일하다.
>- 1D-CNN의 보류 전 argmax는 66 standing / 2 walking이지만 0.70 기준으로는 55 standing / 0 walking / 13 hold로 기존 보고와 같다. ‘68/68 standing’ 서술을 정정한다.
>- 이 정정표는 raw와 bias_corrected를 섞지 않는다.

## 3. 결론

- 공개 SIMUL 검증에서 6ch CNN-LSTM 보류 7/3,776, 2ch 보류 8/3,776, 동시 보류 3/3,776이 맞다. 기존 3,773은 OR 집합이며 실제 공통(AND)은 3,764이다.
- 실제 오른발 파일의 정확도·F1은 정답이 없어 여전히 **미산출**이다. 이 파일로 모델·임계값을 바꾸지 않는다.
- 새 파일 평가는 `evaluate_field.py`로 하며, 독립 관찰 라벨이 있을 때만 정확도·F1·검출률·전환 지연을 계산한다.

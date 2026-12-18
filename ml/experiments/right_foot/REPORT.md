# 오른발 전용 모델 학습·실제 아두이노 CSV 외부 테스트 보고

## 1. 실험 격리
- 모든 산출물은 `ml/experiments/right_foot/` 아래에만 생성했다. 기존 양발 모델(`ml/models/`), `ml/evaluation/`, 서비스 코드, 발표 DB, 프론트엔드는 수정하지 않았다.
- 기존 SIMUL 참여자 분할(seed 42, train/validation/test)과 기존 처리된 DL 윈도우(2초 100샘플/1초 이동)의 오른발 채널 6개만 사용했다.
- 실측 CSV는 외부 테스트에만 사용했으며 학습·하이퍼파라미터·모델 선택에는 사용하지 않았다.

## 2. 오른발 SIMUL 학습·평가

입력: `(N, 6, 100)` `[right_accel_x/y/z, right_gyro_x/y/z]` (m/s²·rad/s·중력 포함). 정규화 통계는 train 오른발 윈도우에서만 재계산했다.

| 모델 | 입력 | Val Macro F1 | Val Accuracy | Test Macro F1 | Test Accuracy | Test 0.70 보류율 |
|---|---|---:|---:|---:|---:|---:|
| 기존 양발 LR(36특징) | 12ch | 0.999594 | 0.999730 | 0.998467 | 0.998942 | - |
| 기존 양발 1D-CNN | 12ch | 0.999188 | 0.999459 | 0.999694 | 0.999788 | - |
| 기존 양발 CNN-LSTM | 12ch | 0.999594 | 0.999730 | 0.999694 | 0.999788 | - |
| 오른발 전용 LR(22특징) | 6ch | 0.997970 | 0.998648 | 0.996311 | 0.997460 | 0.19% |
| 오른발 전용 1D-CNN | 6ch | 0.997972 | 0.998648 | 0.999081 | 0.999365 | 0.085% |
| 오른발 전용 CNN-LSTM | 6ch | 0.998783 | 0.999189 | 0.998774 | 0.999153 | 0.042% |

- 오른발 전용 모델 중 validation Macro F1은 CNN-LSTM이 가장 높았고 test Macro F1도 0.998774로 높았다. 양발 모델과 비교하면 입력이 절반(한 발)이라 소폭 낮지만 동일 split/test windows에서 높은 성능을 유지했다.
- 오른발 LR 특징은 기존 49개 중 오른발 단독 특징 22개만 사용했다(좌우 차이·상관·좌우 합산 피크율 제외).
- 산출물: `models/right_{cnn_lstm,cnn1d}_best.pt`, `*_state_dict.pt`, `*.onnx`, `models/right_lr.{json,joblib}`, `outputs/right_model_metrics.json`, `data/right_dataset_metadata.json`.

## 3. 실제 아두이노 CSV 전처리·품질

파일: `/Users/<user>/Documents/Codex/2026-12-19/base-<user>-10-farming-ipconfig/outputs/R_시나리오1_20261219_015746.csv` (읽기 전용).

- 3,450행, t_ms 26,001~94,981ms(68.98초), 50Hz 명목. 간격: 19ms 4회, 20ms 3,441회, 21ms 4회 → 최대 20ms 기준 ±1ms 지터, 중복 시각 0, 결측 셀 0, 단조 증가.
- 단위 변환: 가속도 `/4096 × 9.80665` m/s²(±8g, 중력 포함), 각속도 `/65.5 × π/180` rad/s(±500°/s). FSR ADC는 0~4095 그대로 보존하고 kgf로 환산하지 않았다.
- 50Hz 2초(100샘플)/1초 이동 창을 실제 시각 기준(±8ms 허용)으로 구성: **68개 창 모두 유효**, 창 내 최대 타이밍 오차 1ms. 실제 측정 시각은 이동/스냅하지 않았다.
- FSR ADC 포화율: 뒤꿈치 **46.64%**, 발볼 **74.55%**; 평균 ADC heel 1,976.2 / ball 3,822.5.

### 초기 정지 구간·자이로 편향·장착 방향
- 초기 10초(26,001~36,001ms, 500샘플)가 저운동 정지 추정 구간임을 확인(자이로 크기 평균 0.070 rad/s, 최대 0.146 rad/s, 축별 가속도 표준편차 <0.2m/s²). 추정 운동 시작은 약 41,001ms(기록 시작 후 15초 부근).
- 초기 정지 구간 자이로 평균 bias: `[-0.06405, -0.00342, -0.01487] rad/s` (`[-3.67, -0.20, -0.85] deg/s`).
- 정지 구간 평균 중력 벡터: `[-0.796, -0.130, 0.530] g`, 크기 0.965g, z축 기준 기울기 약 56.67°. 센서가 평평하게 장착되지 않았고 SIMUL 오른발 좌표계와 축 방향이 동일한지 확인되지 않았다. 축 회전은 임의로 적용하지 않았다. 이 장착 방향 차이가 실측 추론 불일치의 주요 원인 후보이다.

## 4. 실제 데이터 추론 결과 (정답 라벨 없음)

오른발 전용 모델에 시간 순서대로 68개 창을 입력했다. 임계값 0.70 미만은 `hold`(low_confidence)다.

| 모델/입력 | walking | standing | hold | 주요 전환 (창 종료 sec) |
|---|---:|---:|---:|---|
| CNN-LSTM raw | 47 | 0 | 21 | hold→walking 15.98, walking→hold 35.98, hold→walking 42.98 |
| CNN-LSTM bias corrected | 47 | 0 | 21 | 동일 |
| 1D-CNN raw | 0 | 55 | 13 | standing 중심, hold 반복 |
| 1D-CNN bias corrected | 0 | 55 | 13 | 동일 |
| LR raw | 14 | 32 | 22 | 잦은 전환 |
| LR bias corrected | 2 | 45 | 21 | 대부분 standing/hold |

- 원본 vs bias 보정: CNN-LSTM은 확률 평균 절대차 0.0046·라벨 변화 0; 1D-CNN은 0.0039·argmax 1창 변화·라벨 변화 0; LR은 평균 0.1375·라벨 25창 변화·argmax 18창 변화. 자이로 bias 보정은 DL보다 LR 특징에 더 크게 영향했다.
- 세 모델이 모두 같은 상태로 예측한 창은 raw/bias 모두 **0/68**; 보류가 있는 창은 raw 52/68, bias 46/68. 모델 간 불일치가 매우 크다.
- **실측 자유 보행에는 직접 기록한 걸음 수·구간 정답 라벨이 없으므로 실측 정확도·F1은 계산하지 않았다.** 위 상태는 모델 추정이며 정답 라벨이 아니다.

## 5. 압력센서와 모델 예측의 시간적 관계 (탐색적)

- CNN-LSTM raw walking 판정 47창 평균: heel 1,327.6 ADC(포화 30.1%), ball 3,702.8 ADC(포화 63.6%).
- hold 판정 21창 평균: heel 3,354.9 ADC(포화 81.8%), ball 4,084.9 ADC(포화 98.2%). 초기 정지 구간에서 두 FSR이 4095에 가깝게 포화되어 있었고, 모델 walking 확률이 낮은 동안 높은 압력/포화가 관찰됐다.
- 창 단위 탐색 상관: walking 확률과 heel_mean ADC r≈-0.683(지연 0초), ball_mean ADC r≈-0.645(0초), heel 포화율 r≈-0.705(0초), ball 포화율 r≈-0.848(지연 +1초). 이는 **상관 탐색값이며 정확도·인과·보행 정답 근거가 아니다.** 포화율이 높아 압력 크기 비교는 신뢰할 수 없다.
- 실제 보행 이벤트 검증 제안:
  1. 독립 정답: 동시 촬영 영상/발표자가 직접 계수한 구간별 걸음 수와 서 있기 구간을 시간 태그와 함께 기록.
  2. 압력 이벤트: 현장에서 센서별 무부하/착용/보행 ADC를 재측정하고, 포화되지 않은 접촉 시작·해제 시점(heel_strike/toe_off)만 이벤트로 추출. 포화 구간은 하중 비율·체중 추정에서 제외.
  3. 정렬 검증: IMU 각속도 피크/모델 상태 전환 시각과 압력 접촉·해제 이벤트의 지연을 ±허용 창으로 비교해 이벤트 단위 precision/recall/delay를 산출(압력 자체를 정답으로 두지 않음).
  4. 장착 방향 확인: 정지 중 중력 벡터로 축 방향·기울기를 확인하고 SIMUL 오른발 좌표계와 맞춘 뒤 재수집. 좌우/전후/상하 축 매핑과 착용 위치를 기록.
  5. IMU·압력·모델 시계열을 같은 시간축에서 시각화해 전환 누락·지연을 검토.

## 6. 그래프 경로

모든 그래프는 `ml/experiments/right_foot/figures/`에 저장:
- `01_actual_right_accel_timeseries.png` — 실제 오른발 가속도 시계열
- `02_actual_right_gyro_timeseries.png` — 실제 오른발 각속도 시계열(bias 보정)
- `03_actual_right_pressure_timeseries.png` — 뒤꿈치·발볼 FSR ADC 시계열
- `04_actual_cnn_lstm_walking_probability.png` — CNN-LSTM 걷기 확률 시계열
- `05_actual_state_intervals.png` — 모델별 걷기·서 있기·보류 상태 구간
- `06_actual_imu_pressure_model_combined.png` — IMU·압력·모델 동일 시간축 비교
- `07_simul_two_foot_vs_right_foot_performance.png` — SIMUL 양발 vs 오른발 전용 성능 비교

## 7. 재현 스크립트·한계
- `train_right_foot.py`: 오른발 SIMUL 데이터 추출·정규화·학습/평가.
- `run_actual_inference.py`: 실측 CSV 전처리·68창 추론·압력/모델 비교.
- `make_right_foot_figures.py`: 그래프 생성.
- `right_models.py`: 오른발 6채널 실험 전용 모델 정의(기존 모델 코드 미수정).
- 한계: 실측 정답 라벨 부재, 장착 방향/스케일 미검증, FSR 포화 심함, 단일 파일·단일 착용 세션. 실측 결과를 모델 성능으로 해석하거나 실제 낙상/질환 판정에 사용하지 않는다.

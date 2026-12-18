# SIMUL 기반 공통 보행 분류 모델 보고서 (2D)

## 1. 데이터 출처·라이선스·확보 내역

- 데이터셋: SIMUL: Synchronized IMU Dataset of Walking People at Six Body Locations
- 저장소: https://github.com/simpleLoc/SIMUL-dataset (commit `ee7eb4e89bf33a17cafb4268207b802773427493`)
- 공식 홈페이지: https://simpleloc.github.io/SIMUL-dataset/
- 논문 DOI: 10.1109/IPIN57070.2023.10332491
- 라이선스: CC-BY-SA-4.0 (출처 표시 및 동일 조건 변경 허용 조건 준수 필요)
- 다운로드: 저장소 전체 tar.gz를 `ml/data/raw/SIMUL-dataset-master`에 압축 해제
- 확보 원본: CSV 75개, 참여자 32명, 원본 폴더 2,568,645,163 bytes(약 2.39 GiB), CSV만 2,499,093,443 bytes
- 활용 데이터: 양발 IMU(1번 왼발, 2번 오른발)의 3축 가속도·3축 각속도. 압력센서·자기계·쿼터니언·다른 신체 부착 IMU는 이번 모델에 사용하지 않음
- 제외 활동: 계단 오르기(2), 계단 내리기(3), 엘리베이터 상승(4), 엘리베이터 하강(5) — 추후 다중 클래스 확장용으로만 보관

### 확인한 데이터 구조·센서 특성

| 항목 | 확인 결과 |
|---|---|
| 참여자 구조 | `data/by-person/{0..31}/awindaRecording_*.csv` 75개 파일 |
| 컬럼 | `Timestamp, Activity, Accel{X,Y,Z}_n, FreeAccel{X,Y,Z}_n, Gyro{X,Y,Z}_n, Magn..., Quat...` (n=1..6) |
| 센서 부착 | 1=왼발, 2=오른발, 3=왼 앞주머니, 4=오른 앞주머니, 5=손, 6=뒤주머니 (XSens MTw Awinda) |
| 측정 주파수 | Timestamp 간격 0.0125s(80Hz) 일정, 실측 80.00000000003Hz |
| 가속도 단위 | m/s², 중력 포함(`Accel`), `FreeAccel`은 중력 제거. README에는 단위 미명시이나 서 있기 AccelZ≈9.8, FreeAccelZ≈0으로 확인 |
| 각속도 단위 | rad/s. README 미명시이나 SIMUL `src/KameHeuristics.m`의 `[rad/s]` 주석, 보행 Gyro 크기 최대 약 11.2 rad/s, Xsens 보행 분포로 확인 |
| 활동 라벨 | 0 서 있기, 1 걷기, 2 계단 오르기, 3 계단 내리기, 4 엘리베이터 상승, 5 엘리베이터 하강 |
| 수집 환경 | 실내(stone, wood, carpet, PVC, 계단), 실외(보도블록, 경사), 자유 보행 속도 |

## 2. EDA 결과 및 주요 발견

- 전체 2,627,548행, 총 9.12시간(547.3분), CSV 75개, 참여자 32명
- 활동 분포: 서 있기 108.4분(520,174행), 걷기 395.6분(1,898,874행), 계단 오르기 23.5분, 계단 내리기 19.2분, 엘리베이터 상승 0.25분, 하강 0.50분
- 이진 분류 대상(걷기+서 있기) 2,419,048행 중 걷기 비율 78.5% → 클래스 불균형 존재
- 결측치 0, 중복 Timestamp 0, 사용 컬럼 기준 완전 중복 행 0
- 샘플링 간격: 중앙값 0.0125s, 최소·최대 모두 사실상 0.0125s, 불규칙 비율 0
- 센서값 범위: 최대 절대 가속도 141.26 m/s², 최대 절대 각속도 34.93 rad/s
- 포화: 가속도 Xsens 풀스케일(±160 m/s²) 도달 0건, 각속도 Xsens 풀스케일(±34.9066 rad/s ≈ ±2000°/s) 도달 3건
- 걷기 vs 서 있기(왼발 평균±표준편차):
  - 가속도 크기: 서 있기 9.96±1.34 m/s², 걷기 17.22±11.27 m/s²
  - 각속도 크기: 서 있기 0.15±0.64 rad/s, 걷기 3.48±3.11 rad/s
- 참여자 차이: 걷기 왼발 각속도 크기 표준편차 평균 3.00(최소 1.97~최대 4.53), 가속도 크기 표준편차 평균 10.55(최소 6.49~최대 15.24) → 참여자별 보행 진폭 차이가 커 사람 단위 분할과 개인별 기준선이 필요
- 설계 반영:
  - 중력 포함 가속도·각속도 크기(magnitude)를 사용해 센서 장착 축 방향 차이 영향을 줄임
  - 각속도 크기의 평균·표준편차·에너지와 좌우 차이·상관·주기성·주파수 특징이 걷기/정지 구분에 중요
  - 참여자 단위 분할(동일 참여자가 train/test에 동시 등장하지 않음)
  - 걷기 과다 클래스 불균형을 class weight/balanced 평가 지표로 보완
  - 가속도 최대 141 m/s²·각속도 최대 34.9 rad/s를 고려해 실제 MPU-6050은 ±16g·±2000dps 범위 검토 필요(아래 11절)

EDA 그래프:
- `ml/figures/01_activity_distribution.png`
- `ml/figures/02_participant_distribution.png`
- `ml/figures/03_accel_walking_vs_standing.png`
- `ml/figures/04_gyro_walking_vs_standing.png`
- `ml/figures/05_left_right_signal_comparison.png`

상세 수치: `ml/evaluation/eda_summary.json`, `ml/evaluation/per_file_summary.csv`

## 3. 전처리와 50Hz 변환

- 80Hz → 50Hz 변환: Butterworth 4차 저역통과(20Hz, zero-phase `sosfiltfilt`) 후 `scipy.signal.resample_poly(up=5, down=8)` 적용
- 저역통과 20Hz 선정 이유: 50Hz 리샘플링 Nyquist 25Hz 아래로 임팩트성 고주파 노이즈를 억제하면서 보행 주요 성분(0.5~5Hz)을 보존
- 연속 구간 처리: 같은 참여자·같은 파일·같은 활동 라벨이 연속된 구간별로만 필터·리샘플·윈도우 생성. 라벨/파일/참여자 경계를 넘는 윈도우 없음
- 단위 통일: 가속도 m/s²(중력 포함), 각속도 rad/s. `app/imu_preprocess.py`의 `mpu6050_to_common()`으로 MPU-6050의 g→m/s², °/s→rad/s 변환 기준 제공
- 2초 윈도우(50Hz×2초=100샘플), 1초(50샘플) 이동. 양발 각 100샘플, 총 12채널×100시점
- 실제 아두이노 적용 시 영점(정지 시 자이로 bias) 보정, 가속도 offset·scale 보정, 장착 축 방향 확인, 측정 범위 설정이 추가로 필요

## 4. 데이터 분할과 윈도우 수

- 분할: 참여자 단위, seed 42, 22/5/5명 (윈도우 생성 전 분할)
- Train 참여자: `[0,1,2,3,4,6,8,9,11,12,13,14,15,16,17,20,21,23,24,25,29,30]`
- Validation 참여자: `[5,10,18,22,28]`
- Test 참여자: `[7,19,26,27,31]`

| 분할 | 참여자 | 전체 윈도우 | 서 있기 | 걷기 |
|---|---:|---:|---:|---:|
| Train | 22 | 19,934 | 4,025 | 15,909 |
| Validation | 5 | 3,697 | 780 | 2,917 |
| Test | 5 | 4,725 | 1,050 | 3,675 |

- 분할 정보 저장: `ml/data/processed/split.json`
- ML 특징 테이블: `ml/data/processed/{train,validation,test}_features.csv`
- DL 원시 시계열: `ml/data/processed/dl/{train,validation,test}_windows.npy` shape `(N, 12, 100)` float32, 채널 순서 `[left_acc_x/y/z, left_gyro_x/y/z, right_acc_x/y/z, right_gyro_x/y/z]`
- DL·ML 윈도우 메타데이터 행 순서·참여자·파일·라벨 완전 일치 검증 완료

## 5. 특징 공학

- 기존 `app/ml_model.py`의 압력 포함 v1 14특징 계약은 그대로 유지
- SIMUL/IMU용 별도 계약 `imu-v1` 추가: `app/imu_contract.py`, `app/imu_features.py`
- 후보 특징 49개: 양발 가속도·각속도 크기의 평균/표준편차/최소/최대/RMS/분산/에너지, Jerk·회전 변화량, 좌우 평균절대차·상관계수, 각속도 피크 수·발생률, 자기상관 최댓값·지연, 주요 주파수
- 센서 없음/계산 불가 특징은 0으로 채우지 않고 `valid=false`, `values=null`, 사유 반환
- 특징 선택: 학습 데이터 로지스틱 회귀 표준화 계수 절댓값 순위 상위 k를 검증 데이터에서만 비교
  - k=8/12: val macro F1 0.99797, k=16 0.99878, k=20 0.99838, k=24/30 0.99838, k=36/42/49 0.99959
  - 동일 성능 중 가장 작은 k=36 선택 (36개 특징)
- 최종 36개 특징 목록: `ml/models/feature_names.json`, `ml/evaluation/feature_selection.json`
- 주요 특징(permutation importance 상위): `gyro_mag_mean_left`(0.00577), `gyro_mag_mean_right`(0.00197), `acc_mag_mean_left`(0.00170), `autocorr_max_left_gyro`(0.00097), `dominant_freq_left_hz`(0.00095), `acc_mag_variance_right`(0.00087)
- 압력센서 특징은 SIMUL에 없으므로 모델에서 제외했고, 기존 규칙 기반 걸음 검출·향후 보행 안정성 분석에서 별도 활용

## 6. 모델별 성능 비교

모든 모델은 동일한 참여자 분할과 동일한 테스트 4,725윈도우를 사용. ML 하이퍼파라미터·특징 선택은 검증 데이터만 사용, DL은 검증 Macro F1 기준 최적 epoch 저장. 테스트는 최종 선택 이후 한 번 평가.

| 모델 | 입력 | Val Macro F1 | Test Accuracy | Test Balanced Acc | Test Macro F1 | Walking F1 | Standing F1 | Test 오분류(FP/FN) | 크기(bytes) | CPU 추론(ms/윈도우) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 다수 클래스 Baseline | - | 0.4410 | 0.7778 | 0.5000 | 0.4375 | 0.8750 | 0.0000 | 1050 / 0 | 0 | - |
| Logistic Regression (49특징) | 특징 49 | 0.999594 | 0.998942 | 0.997619 | 0.998467 | 0.999320 | 0.997613 | 5 / 0 | 2,906 | 0.00007(batch) |
| Random Forest | 특징 49 | 0.997972 | 0.999365 | 0.998571 | 0.999081 | 0.999592 | 0.998569 | 3 / 0 | 758,089 | 0.002823(batch) |
| Gradient Boosting | 특징 49 | 0.998378 | 0.998519 | 0.996667 | 0.997852 | 0.999049 | 0.996656 | 7 / 0 | 347,048 | 0.001420(batch) |
| XGBoost | 특징 49 | 0.997972 | 0.999577 | 0.999048 | 0.999387 | 0.999728 | 0.999047 | 2 / 0 | 218,120 | 0.000181(batch) |
| LightGBM | 특징 49 | 0.998783 | 0.998942 | 0.997619 | 0.998467 | 0.999320 | 0.997613 | 5 / 0 | 2,019,141 | 0.004231(batch) |
| **Logistic Regression (선택 36특징)** | 특징 36 | **0.999594** | 0.998942 | 0.997619 | 0.998467 | 0.999320 | 0.997613 | 5 / 0 | 2,490 | 0.0043(JSON 로더) / 0.2085(특징+추론) |
| 1D-CNN | 원시 12×100 | 0.999188 | 0.999788 | 0.999524 | 0.999694 | 0.999864 | 0.999524 | 1 / 0 | 315,016(ONNX) / 323,745(state_dict) | 0.1802(PyTorch CPU) / 0.0645(ONNX) |
| CNN-LSTM | 원시 12×100 | 0.999594 | 0.999788 | 0.999524 | 0.999694 | 0.999864 | 0.999524 | 1 / 0 | 317,011(ONNX) / 322,471(state_dict) | 0.2823(PyTorch CPU) / 0.0589(ONNX) |

- 전체 표: `ml/evaluation/all_models_comparison.csv`, `ml/evaluation/all_models_comparison.json`
- 모델 비교 그래프: `ml/figures/06_model_comparison.png`
- 최종 모델 혼동행렬: `ml/figures/06b_final_confusion_matrix.png`
- 특징 중요도: `ml/figures/07_feature_importance.png`
- 상관관계 히트맵: `ml/figures/10_feature_correlation_heatmap.png`
- 시계열 실제/예측 비교: `ml/figures/08_time_series_true_vs_pred.png`
- 참여자별 성능: `ml/figures/09_participant_performance.png`
- DL 학습 곡선: `ml/figures/11_dl_training_curves.png`
- 오분류 신호: `ml/figures/12_misclassified_signals.png`

## 7. 최종 모델 선정

- 선정 규칙: 검증 Macro F1 → 검증 Balanced Accuracy → 검증 Accuracy → 배포 모델 크기 → CPU 추론 속도. 테스트 지표는 선정에 사용하지 않고 선정 후 보고.
- 최종 선정: **Logistic Regression (선택 36특징, `imu-v1`, model_version `simul-imu-lr-v1.0.0`)**
- 근거:
  - 검증 Macro F1/Balanced Accuracy/Accuracy에서 CNN-LSTM과 동일(0.999594 / 0.999829 / 0.999730)
  - 배포 파일 크기 JSON 5,160 bytes(직렬화 참조 2,490 bytes)로 CNN-LSTM ONNX 317,011 bytes 대비 약 61배 작음
  - 로컬 CPU 추론: JSON 로더 0.004ms, 특징 추출 포함 end-to-end 0.209ms/윈도우
  - 36개 특징 계수로 설명 가능, 별도 딥러닝 런타임 없이 표준 라이브러리 로더로 재현 가능
  - 참고: 테스트 Macro F1은 CNN-LSTM/1D-CNN 0.999694가 ML 0.998467보다 높았지만(오분류 1건 vs 5건), 이는 테스트 1회 평가 결과이며 선택 기준으로 사용하지 않음. DL 모델은 대안 후보로 state_dict·ONNX 모두 저장
- 최종 산출물:
  - `ml/models/imu_walking_standing_v1.json` (모델 계수·스케일러·입력 계약·메타데이터)
  - `ml/models/preprocessor.json`
  - `ml/models/feature_names.json`
  - `ml/models/model_metadata.json`
  - `ml/models/imu_walking_standing_v1.joblib` (참조용 sklearn 파이프라인)
- 로더 검증:
  - JSON 모델 재로드 후 테스트 4,725윈도우에서 sklearn 예측 라벨과 **4,725/4,725 일치**
  - 확률 최대 차이 5.0e-5(반올림), 신뢰도 0.70 기준 보류 6건(0.127%), 보류 제외 커버리지 정확도 0.999152
  - 검증 파일: `ml/evaluation/loader_verification.json`
  - 로컬 추론·보류 조건 검증: `ml/evaluation/local_inference_test.json`

## 8. 딥러닝 모델 학습·내보내기

- 입력: 50Hz 2초 윈도우 100시점 × 12채널 (좌우 가속도 3축 + 좌우 각속도 3축). 채널별 정규화 통계는 train에서만 계산해 모델 내부 버퍼로 포함
- 학습 환경: 로컬 MacBook MPS 사용(`torch 2.16.0`, MPS available), CUDA 서버에서는 `--device auto`로 CUDA 자동 선택
- 공통 설정: AdamW(lr=1e-3, weight_decay=1e-4), CrossEntropy class weight(train 비율 보정), ReduceLROnPlateau(mode=max, factor=0.5, patience=2), Early Stopping(patience=6), Dropout 0.2~0.3, gradient clipping 1.0, batch 128, seed 42
- 1D-CNN: 파라미터 78,466개, epoch 5 최적(val Macro F1 0.999188), 11 epoch에서 조기 종료, 학습 시간 약 8.3초(MPS)
- CNN-LSTM: 파라미터 78,594개, epoch 10 최적(val Macro F1 0.999594), 16 epoch에서 조기 종료, 학습 시간 약 12.2초(MPS)
- epoch별 loss/accuracy/Macro F1 기록: `ml/evaluation/dl/cnn1d_history.csv`, `ml/evaluation/dl/cnn_lstm_history.csv`, JSON 동일 경로
- 체크포인트:
  - `ml/models/dl/cnn1d_best.pt`, `cnn1d_last.pt`, `cnn1d_best_state_dict.pt`, `cnn1d_state_dict.pt`
  - `ml/models/dl/cnn_lstm_best.pt`, `cnn_lstm_last.pt`, `cnn_lstm_best_state_dict.pt`, `cnn_lstm_state_dict.pt`
- 학습 재개: `--resume {model}_last.pt`로 optimizer/scheduler/epoch/history/best 복원. 로컬에서 11→12 epoch 재개 검증 완료(history 12개, resumed_from 기록)
- ONNX:
  - `ml/models/dl/cnn1d.onnx` (315,016 bytes)
  - `ml/models/dl/cnn_lstm.onnx` (317,011 bytes)
  - opset 17, dynamic batch. ONNX Runtime CPU vs PyTorch CPU 테스트 4,725윈도우 라벨 일치 100%, 최대 logit 절대차 1.91e-6(1D-CNN), 1.43e-6(CNN-LSTM)
  - 검증 파일: `ml/evaluation/dl/dl_onnx_verification.json`
- 로컬 CPU 추론: state_dict 로드·ONNX 로드·100윈도우 일치 검증 완료 (`ml/inference/local_inference_test.py`)

## 9. 테스트 성능·오분류 분석

최종 ML 선택 모델 테스트(참여자 7,19,26,27,31 · 4,725윈도우):
- Accuracy 0.998942, Balanced Accuracy 0.997619, Macro F1 0.998467
- 걷기 Precision 0.998641 / Recall 1.000000 / F1 0.999320
- 서 있기 Precision 1.000000 / Recall 0.995238 / F1 0.997613
- Confusion Matrix: TN=1045, FP=5, FN=0, TP=3675
- 참여자별 Macro F1: 7=1.0000, 19=0.9890, 26=0.9970, 27=1.0000, 31=0.9974
- Baseline(다수 클래스) 대비 Macro F1 0.4375 → 0.9985

오분류 5건은 모두 실제 서 있기 → 걷기 오탐(FP)이었고 걷기→서 있기 누락(FN)은 0건:
- 참여자 19 파일 `awindaRecording_20230418133149.csv` 275.2초, 걷기 확률 0.813
- 참여자 26 파일 `awindaRecording_20230418172523.csv` 64.7초, 확률 0.549
- 참여자 31 파일 `awindaRecording_20230403143345.csv` 69.6/70.6초, 확률 0.941/0.988
- 참여자 31 파일 `awindaRecording_20230403152221.csv` 78.4초, 확률 0.825
- 해석: 서 있기 중 발을 살짝 움직이거나 체중을 옮기는 구간의 가속도·각속도 변동이 걷기 패턴과 유사해 발생. 고신뢰도 오분류(0.99)도 있어 단일 윈도우 고신뢰도만으로 완전한 배제는 어려움 → 실제 스마트 슬리퍼에서는 압력 접촉·규칙 기반 걸음 검출과 교차 확인 필요
- 오분류 예시 원본 신호: `ml/figures/12_misclassified_signals.png`
- DL(1D-CNN/CNN-LSTM) 테스트 오분류는 1건(서 있기→걷기 FP 1, FN 0)

## 10. 개인별 기준선 연결 준비

이번 단계에서는 개인별 이상 탐지나 돌봄 필요도 점수 계산을 구현하지 않음. 추후 연결용 저장 구조만 정의:
- 실시간 분류 결과(모델 버전·계약·확률·보류 사유)와 규칙 기반 걸음/정지 결과는 별도 필드
- 개인별 일일 집계 후보 항목: 일일 걸음 수, 활동 시간, 정지 시간, 평균 걸음 간격, 걸음 간격 변동성, 좌우 접지 시간 차이, 뒤꿈치→발볼 하중 이동 시간, 시간대별 활동 패턴, 측정 품질·결측 여부
- 장기 추세는 기존 `app/activity.py`의 최근 28개 유효일 중앙값·MAD·σ·CUSUM/Z 규칙과 별도 관리
- 서버 스냅샷(`sensor_sessions.latest_result_json`)의 `ml`·`rule_based`·향후 `daily_metrics`를 분리 저장하는 구조로 확장 예정

## 11. 실제 아두이노 적용 시 변환·보정

- 단위: SIMUL `Accel`은 중력 포함 m/s², `Gyro`는 rad/s. MPU-6050 원시값이 g·°/s이면 `mpu6050_to_common()`으로 m/s²·rad/s 변환
- 측정 범위: SIMUL 최대 가속도 141.26 m/s²(약 14.4g), 최대 각속도 34.93 rad/s(약 2001.5°/s). MPU-6050은 ±16g·±2000dps 범위 필요. 각속도는 풀스케일 부근(3샘플) 포화 가능성 있어 실물에서 클리핑 확인 필요
- 축 방향: 모델은 벡터 크기 기반 특징을 주로 사용하지만 좌우 상관·파형 특징은 장착 방향에 민감할 수 있어 실제 슬리퍼 좌우 센서 축 방향을 통일하고 상대 회전 오차를 점검
- 영점 보정: 정지 상태에서 자이로 bias를 측정·차감, 가속도 offset/scale 보정, 온도 드리프트 확인
- 샘플링: 정확히 50Hz로 2초(100샘플) 버퍼, 1초 이동 윈도우. timestamp 누락·지터가 크면 80Hz SIMUL과 같은 리샘플링 경로 재검토
- 배치: 모델은 서버 시작 시 한 번 로드하고 재사용. 2E에서 `sensor_packets`의 최근 2초 12채널을 50Hz로 정렬한 뒤 `extract_imu_features()` + `ModelRunner.predict_imu()` 연결 예정
- 추론 보류 규칙:
  - 양쪽 발 유효 데이터 2초(100샘플) 미만 → 보류
  - 한쪽 센서 누락 → 보류
  - 미착용·착용 미확인 → 보류
  - 측정 중단·통신 끊김 → 기존 예측 유지 금지, 보류
  - 입력 단위·샘플링·윈도우·모델 버전 불일치 → 추론 중단
  - 신뢰도 < 0.70 → 보류(확률은 참고 표시 가능, 라벨 확정 안 함)
- 한계: 걷기·서 있기 이진 분류만 학습했으므로 계단·엘리베이터·뛰기·앉기 등 미학습 행동을 확정하지 못함. 높은 신뢰도로 걷기/서 있기로 오분류될 수 있어 규칙 기반 압력·걸음 검출과 교차 확인 필요

## 12. 재현 명령·환경

프로젝트 가상환경: Python 3.13.12 (`.venv`)
핵심 패키지: numpy 2.5.5, pandas 3.1.2, scipy 1.18.1, scikit-learn 1.10.0, matplotlib 3.11.2, xgboost 3.4.1, lightgbm 4.7.0, joblib 1.6.0, torch 2.16.0, onnx 1.24.0, onnxscript 0.7.2, onnxruntime 1.32.0

```bash
bash ml/data/download_simul.sh
.venv/bin/python ml/training/eda_simul.py
.venv/bin/python ml/preprocessing/prepare_dataset.py
.venv/bin/python ml/training/train_models.py
.venv/bin/python ml/preprocessing/prepare_dl_windows.py
.venv/bin/python ml/training/train_cnn1d.py --device auto --epochs 30 --patience 6
.venv/bin/python ml/training/train_cnn_lstm.py --device auto --epochs 30 --patience 6
.venv/bin/python ml/training/evaluate_dl.py
.venv/bin/python ml/training/compare_models.py
.venv/bin/python ml/training/make_figures.py
.venv/bin/python ml/inference/local_inference_test.py
.venv/bin/python -m pytest -q
```

외부 GPU 서버 번들: `ml/external_server/README.md`, `ml/external_server/requirements.txt`, `ml/external_server/run_gpu.sh`, `ml/external_server/build_bundle.py` → `ml/external_server/farming_ml_bundle.tar.gz` (공개 데이터 학습 코드만 포함, DB·키·상담·개인정보 제외)

## 13. 한계와 추가 검증

- **SIMUL 공개 데이터 성능과 실제 스마트 슬리퍼 성능은 다름**: 위 수치는 Xsens MTw Awinda(80Hz, 발등 부착) 데이터에서 참여자 단위로 분리한 테스트 참여자 5명 결과이며, 자체 제작 ESP32-C3·MPU-6050·FSR402 슬리퍼나 어르신 대상 성능이 아님
- 실제 센서 노이즈·장착 위치·샘플링 지터·마찰·압력 정보 부재에 따른 성능 저하 가능
- 걷기/서 있기 외 행동 미학습, 단일 2초 윈도우의 경계 전환 구간 오분류 가능
- 실제 참여자 수가 32명으로 제한적이며 연령·보행 장애·보조기구 사용자는 포함되지 않음
- 승인된 실제 공공데이터·상담·개인 기준선·돌봄 필요도·AI 복지 추천은 이번 단계에서 제외

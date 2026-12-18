# 2D 모델 신뢰성·일반화 추가 검증 보고서

기존 2D 학습 코드·모델(`ml/models/imu_walking_standing_v1.json`, `ml/models/dl/*`, `ml/evaluation/*`, `ml/figures/*`)은 수정하지 않았고, 모든 추가 검증 결과는 `ml/experiments/` 이하에 별도 저장했다. 외부 GPU 서버 접속·외부 API·LLM 호출은 하지 않았다.

- 환경: Python 3.13.12 `.venv`, numpy 2.5.5, pandas 3.1.2, scipy 1.18.1, scikit-learn 1.10.0, xgboost 3.4.1, lightgbm 4.7.0, torch 2.16.0, onnxruntime 1.32.0, matplotlib 3.11.2
- 공통 seed: ML/분할 42, 강건성 스트레스 20261218
- 원칙: 원래 참여자 분할(22/5/5, seed 42)과 독립 테스트 결과는 유지하고, 전체 32명 Group 5-Fold는 추가 분석으로 분리했다. 성능이 떨어지는 조건도 그대로 기록했다.

## 1. Data Leakage 검증 결과

스크립트: `ml/experiments/generalization/leakage_audit.py` → `leakage_audit.json`

| 점검 항목 | 결과 | 근거·비고 |
|---|---|---|
| Train/Validation/Test 참여자 중복 | 통과 | 세 집합 교집합 0, 합집합 32명 |
| 동일 원본 파일 교차 포함 | 통과 | 분할 간 파일 중복 0, 파일별 소유 참여자 1명 |
| 동일·중복 윈도우 교차 포함 | 통과 | DL 원시 12×100 윈도우 SHA-256 교차 중복 0, 특징 벡터 해시 교차 중복 0 |
| Sliding Window 누수 | 통과(주의) | 참여자·파일 분리로 train/test 중복은 없음. 단 2초/1초 이동으로 같은 분할 내 인접 윈도우 50% 중첩 → 유효 표본 수 감소 가능. 5절에서 영향 검증 |
| 정규화·스케일링 | 통과 | ML `StandardScaler`는 train 선택 특징만으로 fit(재계산 일치). DL 정규화는 train 윈도우에서만 계산됨(저장 통계는 train float32 누적과 최대 mean 0.053·std 0.027 차이의 정밀도 오차, val/test 통계와는 최대 1.07 차이로 명확히 구분) |
| Feature Selection | 통과 | 2D 36특징은 train-fit LR 계수 순위 + validation k 선택. test는 사용하지 않음. Group 5-Fold에서는 fold 내부 재선택 실험을 별도 수행 |
| 라벨·ID·파일명 입력 포함 | 통과 | 특징 이름 49개에 label/participant/subject/file/target 없음. DL 입력은 12센서 채널뿐 |
| 정답 라벨 기반 구간 분리 | 주의(누수 아님) | 연속 같은 라벨 구간별로만 윈도우를 생성해 라벨 경계·전환 윈도우가 학습/평가에서 제외됨. train/test 누수는 아니지만 연속 스트림 성능을 과대평가할 수 있어 8절에서 별도 검증 |
| 필터링 미래 시점 참조 | 주의(누수 아님, 실시간 부적합) | `app/imu_preprocess.py`의 `sosfiltfilt`(zero-phase)는 같은 구간의 미래 샘플 참조. 오프라인 train/test 누수는 아니나 실시간 서비스에는 부적합 → 8절에서 인과적 `sosfilt`로 별도 검증 |
| 모델 선정에 테스트 사용 | 대체로 통과 | 최종 선정은 validation Macro F1/Balanced/Accuracy와 크기 기준. 단 `train_models.py`·`compare_models.py`의 동률 tie-break에 테스트 세트 추론 latency를 사용하는 코드 경로가 있어 엄밀히는 latency 측정에 test 입력이 쓰임(정답 라벨·성능 지표는 미사용, 크기에서 이미 선정 결정) |

- 결론: **참여자·파일·윈도우·특징 벡터 수준의 train/test 데이터 누수는 발견되지 않음.** 다만 ① 50% 윈도우 중첩, ② 라벨 기반 구간 분리, ③ 비인과적 zero-phase 필터, ④ latency tie-break의 미세한 test 사용은 성능 해석 시 명시해야 한다.

## 2. Overfitting 분석

스크립트: `overfitting_analysis.py`, `overfitting_analysis_dl.py`
결과: `overfitting_metrics_ml.csv`, `overfitting_metrics_dl.csv`, `overfitting_metrics_all.csv`, `overfitting_analysis_ml.json`, `overfitting_analysis_dl.json`
그래프: `ml/experiments/figures/01_train_val_test_macro_f1.png`

| 모델 | Train Acc | Val Acc | Test Acc | Train Macro F1 | Val Macro F1 | Test Macro F1 | Val-Train Macro F1 | Test-Train Macro F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Logistic Regression (36특징) | 0.999147 | 0.999730 | 0.998942 | 0.998677 | 0.999594 | 0.998467 | +0.000917 | -0.000210 |
| Random Forest | 1.000000 | 0.998648 | 0.999365 | 1.000000 | 0.997972 | 0.999081 | -0.002028 | -0.000919 |
| Gradient Boosting | 0.999850 | 0.998918 | 0.998519 | 0.999767 | 0.998378 | 0.997852 | -0.001389 | -0.001915 |
| XGBoost | 0.999799 | 0.998648 | 0.999577 | 0.999689 | 0.997972 | 0.999387 | -0.001717 | -0.000301 |
| LightGBM | 1.000000 | 0.999189 | 0.998942 | 1.000000 | 0.998783 | 0.998467 | -0.001217 | -0.001533 |
| 1D-CNN | 0.999498 | 0.999459 | 0.999788 | 0.999222 | 0.999188 | 0.999694 | -0.000034 | +0.000472 |
| CNN-LSTM | 0.999699 | 0.999730 | 0.999788 | 0.999533 | 0.999594 | 0.999694 | +0.000061 | +0.000161 |

- ML 복잡도: Random Forest/LightGBM은 Train Macro F1 1.000000으로 암기 경향이 있으나 Val/Test는 0.998~0.999로 LR과 유사하거나 낮음. 모델 크기는 LR 2.5KB, RF 758KB, GB 347KB, XGB 218KB, LGBM 2.0MB로 복잡도 증가가 일반화 향상으로 이어지지 않음.
- DL 학습 곡선: 1D-CNN은 epoch 5가 최적(val Macro F1 0.999188)이고 이후 val loss가 일부 상승(train loss 하락)해 epoch 11 조기 종료. CNN-LSTM은 epoch 10이 최적(0.999594), 이후 epoch 12·13·16에 val loss 상승·train loss 하락이 나타나 epoch 16 조기 종료. 다만 best epoch의 train/val 손실·Macro F1 격차가 각각 0.0028 이하로 작고, 반드시 저장은 best epoch로 했음.
- 높은 정확도 이유: 센서 축 방향과 무관한 벡터 크기 특징이 걷기(가속도·각속도 진폭 큼)와 서 있기(중력 외 진동 거의 없음)를 매우 잘 분리하는 **과제 자체의 용이성**이 주된 원인. 라벨/ID/파일 누수나 테스트 정규화 누수는 확인되지 않음. 단, 라벨 기반 구간 분리와 전환 구간 제외가 오프라인 수치를 낙관적으로 만들 수 있음(8절에서 확인).

## 3. Group 5-Fold Cross Validation (전체 32명, 추가 분석)

스크립트: `ml/experiments/generalization/group5cv.py`
결과: `group5cv_fold_results.csv`, `group5cv_summary.csv`, `group5cv_results.json`, OOF `group5cv_oof_*.csv`
그래프: `ml/experiments/figures/02_group5cv_macro_f1.png`

방법: `StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)`, group=participant_id. 각 outer fold 학습 참여자 내부에서 `StratifiedGroupKFold(n_splits=3)`로 alpha·특징 수(k)·RF/XGB 하이퍼파라미터를 선택. 평가 fold 참여자는 스케일링·특징 선택·하이퍼파라미터 선정에 미사용.

| 모델 변형 | Test Accuracy (mean±std) | Test Macro F1 (mean±std) | Macro F1 min~max | Balanced Acc mean | 비고 |
|---|---:|---:|---:|---:|---|
| LR + 기존 36특징 고정 | 0.998710 ± 0.001165 | 0.998058 ± 0.001728 | 0.995695~0.999709 | 0.997886 | 독립 특징 선택 검증 아님 |
| LR + Fold 내부 특징 재선택 | 0.998633 ± 0.001023 | 0.997930 ± 0.001513 | 0.995695~0.999419 | 0.997839 | fold별 선택 k: 36,16,24,36,16 |
| Random Forest | 0.998843 ± 0.000908 | 0.998248 ± 0.001351 | 0.996460~0.999709 | 0.998126 | 49특징, fold 내부 hyperparam |
| XGBoost | 0.998916 ± 0.000948 | 0.998361 ± 0.001404 | 0.996202~0.999709 | 0.998318 | 49특징, fold 내부 hyperparam |

- OOF 전체 윈도우 기준 Macro F1: LR fixed36 0.998008, LR fold-selected 0.997901, RF 0.998224, XGB 0.998332.
- 기존 36특징 고정과 fold 내부 재선택의 성능 차이는 0.00013로 작지만, fold별 선택 k가 16~36으로 달라 **고정 36특징 결과를 독립 특징 선택 검증이라고 주장하지 않음**.
- 기존 독립 Test(참여자 7,19,26,27,31) 결과와 이 32명 CV는 별개이며, Group 5-Fold는 원래 test 참여자도 포함하는 추가 분석임.
- 1D-CNN Group 5-Fold는 선택 항목으로 연산량 대비 우선순위를 낮춰 **미실시**(LR/RF/XGB 수행).

## 4. Leave-One-Subject-Out Cross Validation (LOSO)

스크립트: `ml/experiments/loso/loso_lr.py`
결과: `loso_lr_participants.csv`, `loso_lr_feature_selection.json`, `loso_oof_predictions.csv`, `loso_results.json`, `loso_xgb_participants.csv`
그래프: `ml/experiments/figures/03_loso_participant_macro_f1.png`, `04_loso_boxplot.png`

방법: 32명 각각을 1명씩 평가 대상으로 제외(32 folds). 나머지 31명 내부의 `StratifiedGroupKFold(5)`에서 alpha(0.1/1/10)·특징 수 k(8/16/24/36/49)를 선택하고, outer train 31명 전체로 최종 스케일러·LR 재학습. 평가 참여자는 스케일링·특징 순위·특징 수·하이퍼파라미터에 사용하지 않음. 우선순위에 따라 LR 중심, XGBoost는 고정 49특징·내부 hyperparam 선택으로 추가.

### Logistic Regression LOSO 요약

| 지표 | 참여자 균등 가중 평균 ± 표준편차 | 최소 | 최대 | 전체 OOF(윈도우 가중) |
|---|---:|---:|---:|---:|
| Accuracy | 0.996638 ± 0.008724 | 0.950581 | 1.000000 | 0.998025 |
| Balanced Accuracy | 0.996428 ± 0.007195 | 0.972414 | 1.000000 | 0.997745 |
| Macro F1 | 0.989823 ± 0.037037 | 0.789147 | 1.000000 | 0.996991 |
| 오분류 수(참여자 평균) | 1.75 ± 3.26 | 0 | 17 | 전체 FP 16 / FN 40 |

- XGBoost LOSO: Accuracy 0.998214 ± 0.002805, Balanced Accuracy 0.995539 ± 0.010737, Macro F1 0.995427 ± 0.009627, OOF Macro F1 0.998170.
- 참여자별 윈도우 수는 203~2,455개로 최대 12배 차이. 윈도우 가중 OOF Macro F1 0.996991이 균등 가중 평균 0.989823보다 높아 데이터가 많은 참여자가 전체 OOF를 다소 끌어올림.
- 두 클래스 모두 존재하지 않는 참여자는 없었음(모두 standing/walking 보유).
- 최저 성능 참여자: **참여자 3** (344윈도우, standing 13·walking 331, Accuracy 0.9506, Balanced Acc 0.9743, Macro F1 0.7891, 오분류 17건 모두 walking→standing FN). Standing 클래스가 13윈도우로極小해 FP/FN 17건이 standing precision/F1을 크게 낮춤. 이 참여자는 왼발 회전 변화량·각속도 분산·에너지가 다른 참여자 대비 z=2.3~2.8로 크게 높아(빠르고 큰 회전의 보행 패턴) 경계 사례가 생긴 것으로 분석됨.
- 결론: 처음 보는 참여자에게도 Accuracy/Balanced Accuracy는 99%대 중반~후반이 유지되고, Macro F1은 참여자 균등 평균 0.9898로 유지되나 **standing 데이터가 적은 참여자에서 Macro F1이 크게 흔들릴 수 있음**이 확인됨.

## 5. Sliding Window 중첩·길이 영향

스크립트: `ml/experiments/window/window_overlap.py`
결과: `window_results.csv/json`, `overlap_evaluation.csv`, `w2s_step1s_test_predictions.csv`
그래프: `ml/experiments/figures/05_window_overlap.png`

동일 참여자 분할·동일 전처리·고정 36특징·LR(alpha=1.0)로 윈도우 길이/이동 간격별 재학습:

| 조건 | Window / Step | Train | Test | Val Macro F1 | Test Accuracy | Test Balanced Acc | Test Macro F1 | FP / FN |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| w1s_step1s | 1초 / 1초 | 20,737 | 4,977 | 0.996143 | 0.995781 | 0.992916 | 0.993991 | 14 / 7 |
| w2s_step1s | 2초 / 1초 | 19,934 | 4,725 | 0.999594 | 0.998942 | 0.997619 | 0.998467 | 5 / 0 |
| w2s_step2s | 2초 / 2초 | 10,178 | 2,433 | 0.999208 | 0.998767 | 0.997273 | 0.998235 | 3 / 0 |
| w3s_step1s | 3초 / 1초 | 19,131 | 4,473 | 1.000000 | 0.999329 | 0.998447 | 0.999009 | 3 / 0 |

- 2초/1초 모델의 테스트 평가 중첩 제거(even window_index만, 2,433윈도우): Macro F1 0.997645(Accuracy 0.998356, FP 4/FN 0)로 전체 0.998467 대비 -0.00082. 중첩 제거 시 큰 성능 하락은 없지만 표본 수가 절반 가까이 줄어든다.
- 2초/2초 재학습도 Macro F1 0.998235로 2초/1초(0.998467)와 0.00023 차이 → **중첩이 성능을 과도하게 부풀렸다고 보기는 어렵지만, 독립 표본 수는 2초/2초가 절반**임.
- 1초 윈도우는 반응 지연은 짧지만 Macro F1 0.993991(FP 14/FN 7)로 하락. 3초 윈도우는 0.999009로 가장 높지만 반응 지연이 1초 더 길어짐.
- 실시간 반응 속도와 정확도 균형: **현재 2초 윈도우/1초 이동이 1초 업데이트·2초 관측 지연 기준으로 적절**하며, 3초는 정확도 소폭 상승(0.00054) 대비 지연 증가, 1초는 지연 감소 대비 오류 증가.

## 6. Ablation Study

스크립트: `ml/experiments/ablation/ablation.py`
결과: `ablation_results.csv/json`
그래프: `ml/experiments/figures/06_ablation_macro_f1.png`

| 조건 | 특징 수 | Val Macro F1 | Test Accuracy | Test Balanced Acc | Test Macro F1 | 추론(ms/윈도우) | 모델 크기(bytes) |
|---|---:|---:|---:|---:|---:|---:|---:|
| 가속도만 | 20 | 0.999188 | 0.998730 | 0.998163 | 0.998163 | 0.000078 | 1,978 |
| 각속도만 | 29 | 0.998783 | 0.997884 | 0.995238 | 0.996928 | 0.000084 | 2,266 |
| 왼발만 | 22 | 0.999188 | 0.997884 | 0.995238 | 0.996928 | 0.000048 | 2,042 |
| 오른발만 | 22 | 0.997970 | 0.997460 | 0.994286 | 0.996311 | 0.000049 | 2,042 |
| 양발 가속도+각속도 | 49 | 0.999594 | 0.998942 | 0.997619 | 0.998467 | 0.000081 | 2,906 |
| 기본 통계만 | 32 | 0.999594 | 0.998730 | 0.997143 | 0.998160 | 0.000057 | 2,362 |
| 주파수·자기상관 제외 | 43 | 0.998377 | 0.998730 | 0.997143 | 0.998160 | 0.000064 | 2,714 |
| 전체 49특징 | 49 | 0.999594 | 0.998942 | 0.997619 | 0.998467 | 0.000080 | 2,906 |
| 기존 선택 36특징 | 36 | 0.999594 | 0.998942 | 0.997619 | 0.998467 | 0.000068 | 2,490 |
| 중요도 상위 5개 | 5 | 0.998377 | 0.997672 | 0.994762 | 0.996620 | 0.000035 | 1,498 |
| 중요도 상위 10개 | 10 | 0.998783 | 0.998095 | 0.995714 | 0.997236 | 0.000033 | 1,658 |
| 중요도 상위 20개 | 20 | 0.998783 | 0.998942 | 0.997619 | 0.998467 | 0.000047 | 1,978 |
| 각속도 크기 단일 임계값 Baseline | 1 | - | 0.996402 | 0.993946 | 0.994787 | 0 | 0 |

- 단일 `gyro_mag_mean_left` 임계값만으로도 Test Macro F1 0.994787(Accuracy 0.9964)로 매우 높음 → **걷기/서 있기 구분이 단일 각속도 크기만으로도 상당히 쉬운 과제**임을 확인. 임계값은 train에서만 balanced accuracy 최대화로 결정.
- 상위 20개 특징(1,978B)이 36개·49개와 동일한 Test Macro F1 0.998467을 유지해 **특징 축소 여지가 큼**. 기본 통계 32개도 0.998160, 가속도만 20개도 0.998163.
- 아두이노 연동 효율: 36개 전체 특징 추출(0.21ms)은 CPU에서도 충분히 가볍지만, 20개(상위 20 또는 기본 통계+양발) 구성이 모델 크기·계산량을 줄이면서 성능을 유지. 단, FSR 압력 기반 규칙 검출과의 독립성 유지를 위해 IMU 특징은 최소 상위 20개 또는 기본 통계+각속도 조합을 우선 후보로 추천.

## 7. Sensor Noise Robustness Test

스크립트: `ml/experiments/robustness/robustness_test.py`
결과: `robustness_results.csv/json`
그래프: `ml/experiments/figures/07_robustness_macro_f1.png`, `08_robustness_hold_rate.png`

**주의: 아래는 원본 test 50Hz 12채널 시계열 복사본에 적용한 가상 스트레스 테스트이며 실제 MPU-6050 측정 성능이 아님.** 변형은 특징 추출 이전 원시 시계열에 적용했다.

- 레벨/단위:
  - Gaussian noise: train 채널 표준편차의 1/3/5/10% (m/s², rad/s)
  - Bias: train 채널 표준편차의 5/10/20% 고정 오프셋
  - Scale: 전체 채널 ×0.90/0.95/1.05/1.10
  - Orientation: 좌우 반대 방향 10/20/30/45° 3축 회전
  - Sampling frequency: 시간축 ×0.90/0.95/1.05/1.10 (45~55Hz 상당)
  - Timestamp jitter: σ=2/5/10ms 후 선형보간
  - Missing values: 2/5/10% 무작위 결측 후 채널별 선형보간
  - Left/right sync error: 오른발 20/60/100ms 지연
  - One-side missing: 오른발 전체 NaN → 보류 확인
  - Saturation: 가속도 ±2g/±4g/±8g, 각속도 ±250/±500/±1000dps 클리핑

주요 결과(Logistic Regression / CNN-LSTM ONNX, Macro F1(classified), 보류율):

| 조건 | LR Macro F1 | LR 보류율 | LR Macro F1 감소율 | CNN-LSTM Macro F1 | CNN-LSTM 보류율 |
|---|---:|---:|---:|---:|---:|
| Clean | 0.998768 | 0.127% | 기준 | 1.000000 | 0.063% |
| Gaussian 10% std | 0.997831 | 0.275% | 0.094% | 1.000000 | 0.063% |
| Bias 5% std | 0.998144 | 0.233% | 0.062% | 0.999386 | 0.042% |
| Bias 10% std | 0.993949 | 0.910% | 0.483% | 0.997846 | 0.085% |
| Bias 20% std | 0.637559 | 4.339% | 36.166% | 0.439141 | 0.254% |
| Scale ×0.90 | 0.999386 | 0.085% | -0.06% | 1.000000 | 0% |
| Orientation 45° | 0.998768 | 0.127% | 0% (magnitude 불변) | 0.988483 | 0.487% |
| Sampling 45Hz(×0.90) | 0.998460 | 0.127% | 0.031% | 0.999693 | 0.042% |
| Jitter 10ms | 0.998767 | 0.148% | 0.000% | 1.000000 | 0.063% |
| Missing 10% interpolated | 0.998768 | 0.127% | 0% | 1.000000 | 0.063% |
| Sync error 100ms | 0.998768 | 0.148% | 0.000% | 1.000000 | 0.063% |
| One-side missing | - (전체 보류) | 100% | - | - (전체 보류) | 100% |
| Saturation ±2g/±250dps | 0.998768 | 0.127% | 0% | 1.000000 | 0.063% |

- LR는 bias 20% 채널 표준편차에서 급격히 악화(Macro F1 0.638, 감소율 36.2%, 보류율 4.3%)했고 DL도 0.439(감소율 56.1%)로 더 민감했다. bias 10%까지는 LR 0.994, DL 0.998로 완만.
- LR은 magnitude 기반 특징 덕분에 방향 회전에 수학적으로 불변(45°까지 변화 0%)했고, DL은 45°에서 0.9885(감소 1.15%)로 완만히 하락.
- Gaussian 10%, scale, sampling 변화, jitter, interpolated missing, 100ms sync error, saturation은 두 모델 모두 Macro F1 0.9978 이상 유지.
- **한쪽 발 전체 누락은 LR·DL 모두 100% 판정 보류**로, 무조건 분류하지 않고 정상 보류함을 확인.
- 주의: 결측·지터·보간 조건은 선형보간으로 채운 가상 조건이며, 실제 서비스에서 누락을 감지하면 2E gating 규칙처럼 보류하는 정책이 별도로 필요.

## 8. Continuous Stream Test

스크립트: `ml/experiments/continuous/continuous_stream.py`, `scenario_analysis.py`
결과: `continuous_window_predictions.csv`, `continuous_results.json`, `continuous_scenarios.json`
그래프: `ml/experiments/figures/09_continuous_stream_example.png`, `10_transition_delays.png`

- 원본 테스트 참여자 14개 파일을 라벨로 미리 자르지 않고 시간순 처리.
- 실시간 전처리: 80Hz 원본에 forward-only Butterworth 20Hz `sosfilt`(zero 초기상태) 적용 후, 각 50Hz 시점에서 과거 두 80Hz 샘플만 사용하는 선형 보간으로 50Hz 변환. 각 50Hz 시점에서 과거 2초(100샘플)만 모델 입력. 정답 라벨은 추론 후 평가에만 사용.
- zero-phase `sosfiltfilt`는 미래 샘플을 사용하므로 실시간에 부적합함을 확인했고, 비교용으로 같은 연속 윈도우에 zero-phase 전처리도 평가.

| 평가 | 윈도우 수 | 보류율 | Accuracy | Balanced Acc | Macro F1 | FP / FN |
|---|---:|---:|---:|---:|---:|---:|
| 기존 2D 구간 분리(테스트, 참고) | 4,725 | - | 0.998942 | 0.997619 | 0.998467 | 5 / 0 |
| 연속 causal LR 전체(target 0/1) | 4,859 | 0.864% | 0.977995 | 0.967927 | 0.969094 | 57 / 49 |
| 연속 causal LR stable | 4,600 | 0.109% | 0.999565 | 0.999013 | 0.999366 | 2 / 0 |
| 연속 causal LR transition | 259 | 14.29% | 0.531532 | 0.529947 | 0.529661 | 55 / 49 |
| 연속 causal CNN-LSTM 전체 | 4,859 | 0.370% | 0.980169 | 0.971212 | 0.972362 | 52 / 44 |
| 연속 causal CNN-LSTM stable | 4,600 | 0.043% | 0.999783 | 0.999507 | 0.999684 | 1 / 0 |
| 연속 causal CNN-LSTM transition | 259 | 6.18% | 0.609053 | 0.609349 | 0.608948 | 51 / 44 |
| 연속 zero-phase LR 전체(비교용) | 4,859 | 0.720% | 0.976783 | 0.965686 | 0.967420 | 62 / 50 |

- **핵심 발견**: 연속 스트림에서 안정 구간 성능은 0.9994~0.9997로 구간 분리 성능과 유사하지만, 전체 성능은 전환 구간(259윈도우, 약 5.3%)에서 Macro F1 0.53~0.61로 크게 하락해 전체 Macro F1이 0.969~0.972로 낮아짐. 즉 기존 2D의 99.8~99.9%는 **라벨 기반으로 전환 구간을 제외한 오프라인 수치**이며, 실제 연속 스트림에서는 전환 구간 성능 저하를 반드시 별도 보고해야 함.
- causal vs zero-phase 전체 차이는 LR 0.9691 vs 0.9674로 0.17%p 수준으로 작지만, 인과적 처리가 실시간 요구에 맞음.
- 걷기 시작 감지 지연(LR): 67회 중 65회 감지, 평균 1.48초·중앙값 1.48초·최대 2.72초. 정지 감지 지연(LR): 67회 중 65회 감지, 평균 1.66초·중앙값 1.60초·최대 2.96초. CNN-LSTM은 시작 평균 1.34초(66/67), 정지 평균 1.33초(64/67).
- 시나리오:
  - 짧게 걷고 다시 멈추기(≤5초 걷기 구간, 21회): 77윈도우, 보류율 9.1%, Accuracy 0.671, Macro F1 0.651, FP 11/FN 12 → 짧은 보행은 전환 비중이 커 성능 취약.
  - 장시간 연속 보행(≥10초, 59회): 3,506윈도우, Accuracy 0.983, 보류율 0.54% (구간 경계 포함으로 Balanced Acc 0.781/Macro F1 0.783).
  - 보행 속도 변화: SIMUL에 정답 속도 라벨이 없어 **미실시/미확인**.
  - 서 있기 중 발 움직임 proxy(안정 서 있기 gyro_mag_std_left 상위 25%, 255윈도우): FP율 0.80%, Accuracy 0.992; 하위 75%(762윈도우): FP 0%. 별도 라벨이 없어 proxy 결과임.

## 9. 학습하지 않은 행동 검증

스크립트: `ml/experiments/unseen/unseen_activities.py`
결과: `unseen_activity_results.json`, `unseen_activity_predictions.csv`
그래프: `ml/experiments/figures/12_unseen_activities.png`

- 테스트 참여자(5명) 기준:
  - 계단 오르기 233윈도우: **100% 걷기로 강제 분류**, 보류 0%, 평균 걷기 확률 0.985, 0.95 이상 고신뢰 94.8%
  - 계단 내리기 176윈도우: **100% 걷기로 강제 분류**, 보류 0%, 평균 걷기 확률 0.993, 고신뢰 98.3%
  - 엘리베이터 상승/하강: 테스트 참여자에게 2초 이상 연속 구간이 없어 0윈도우 **미확인**
- 전체 32명 보조 분석: 계단 오르기 996윈도우(보류 1.6%, 97.9% 걷기), 계단 내리기 738윈도우(보류 1.6%, 97.3% 걷기), 엘리베이터 상승 12윈도우·하강 27윈도우는 각각 **100% 서 있기로 강제 분류**, 평균 걷기 확률 0.0001 미만, 고신뢰 100%.
- 미학습 행동을 걷기/서 있기 정답 클래스에 임의 포함하지 않았고, 정확도 대신 강제 분류 분포·확률·보류율만 기록.
- **신뢰도 0.70 기준의 한계**: 계단·엘리베이터 모두 0.95 이상 과도한 확신으로 분류돼 신뢰도 임계값만으로는 미학습 행동을 걸러낼 수 없음. 다중 클래스 확장 또는 압력·규칙 기반 교차 확인/OOD(분포 외) 감지가 필요.

## 10. Calibration 및 신뢰도 기준

스크립트: `ml/experiments/generalization/calibration.py`
결과: `calibration_results.json`, `calibration_reliability_{validation,test}.csv`, `calibration_threshold_{validation,test}.csv`
그래프: `ml/experiments/figures/11_calibration_curve.png`

- Validation: Brier **0.000451**, Log-loss 0.001620, ECE(positive prob, 10bin) **0.000857**, ECE(confidence, 10bin) 0.000982
- Test: Brier **0.000984**, Log-loss 0.004049, ECE(positive prob, 10bin) **0.001524**, ECE(confidence, 10bin) 0.001470
- MCE는 빈도가 적은 극단 빈에서 0.48~0.55로 크지만 ECE는 0.0015 이하로 전체 보정은 양호. 단, 이는 in-distribution(걷기/서 있기) 기준이며 미학습 행동에서는 고신뢰 오분류가 발생함.
- 현재 0.70 기준: Validation 보류율 0.108%, 커버리지 정확도 0.999729, Macro F1 0.999593. Test 보류율 0.127%, 커버리지 정확도 0.999152, Macro F1 0.998768.
- 검증 데이터에서 선택된 최적 임계값은 **0.95**(커버리지 99.784%, 커버리지 정확도 100%, Macro F1 1.0000). Test에서도 0.95는 보류율 0.635%, 커버리지 정확도 0.999787, Macro F1 0.999689로 개선되지만(오류 0.5건→0.2건 수준), 미학습 행동은 0.95 이상에서도 통과하므로 **임계값 상향만으로 안전성이 해결되지 않음**.
- 권고: 기존 2D 모델/0.70은 그대로 보존. 2E 연동 시 validation에서 선택된 0.90~0.95 임계값을 옵션으로 검토하되, 미학습 행동 대응은 별도 OOD/다중 클래스·압력 규칙 교차 확인으로 처리.

## 11. 생성 그래프·결과 파일

그래프(`ml/experiments/figures/`):
- `01_train_val_test_macro_f1.png`: 모델별 Train/Val/Test Macro F1
- `02_group5cv_macro_f1.png`: Group 5-Fold fold별·평균 성능
- `03_loso_participant_macro_f1.png`: LOSO 참여자별 Macro F1
- `04_loso_boxplot.png`: LOSO 참여자별 성능·오분류 분포
- `05_window_overlap.png`: 윈도우 길이/이동 및 중첩 제거 비교
- `06_ablation_macro_f1.png`: Ablation Study
- `07_robustness_macro_f1.png`, `08_robustness_hold_rate.png`: 스트레스 테스트 성능·보류율
- `09_continuous_stream_example.png`, `10_transition_delays.png`: 연속 스트림·전환 지연
- `11_calibration_curve.png`: Calibration Curve
- `12_unseen_activities.png`: 미학습 행동 강제 분류 경향

주요 데이터·표:
- `ml/experiments/generalization/leakage_audit.json`
- `ml/experiments/generalization/overfitting_metrics_all.csv`, `*_ml.json`, `*_dl.json`
- `ml/experiments/generalization/group5cv_*.csv/json`
- `ml/experiments/loso/loso_*.csv/json`
- `ml/experiments/window/window_results.csv/json`, `overlap_evaluation.csv`
- `ml/experiments/ablation/ablation_results.csv/json`
- `ml/experiments/robustness/robustness_results.csv/json`
- `ml/experiments/continuous/continuous_results.json`, `continuous_scenarios.json`, `continuous_window_predictions.csv`
- `ml/experiments/unseen/unseen_activity_results.json`
- `ml/experiments/generalization/calibration_*.csv/json`

## 12. 재현 명령어

```bash
.venv/bin/python ml/experiments/generalization/leakage_audit.py
.venv/bin/python ml/experiments/generalization/overfitting_analysis.py
.venv/bin/python ml/experiments/generalization/overfitting_analysis_dl.py
.venv/bin/python ml/experiments/generalization/group5cv.py
.venv/bin/python ml/experiments/loso/loso_lr.py
.venv/bin/python ml/experiments/window/window_overlap.py
.venv/bin/python ml/experiments/ablation/ablation.py
.venv/bin/python ml/experiments/robustness/robustness_test.py
.venv/bin/python ml/experiments/continuous/continuous_stream.py
.venv/bin/python ml/experiments/continuous/scenario_analysis.py
.venv/bin/python ml/experiments/unseen/unseen_activities.py
.venv/bin/python ml/experiments/generalization/calibration.py
.venv/bin/python ml/experiments/make_validation_figures.py
.venv/bin/python -m pytest -q
```

## 13. 최종 질문에 대한 결론

1. **현재 모델에 과적합이 발생했다고 볼 근거가 있는지** — 뚜렷한 과적합 근거는 약함. Train/Val/Test Macro F1 차이가 ML -0.0019~+0.0009, DL ±0.0005 이내이고, DL은 best epoch 이후 val loss 상승이 일부 있었지만 early stopping으로 best epoch를 저장해 gap이 작음. 다만 RF/LightGBM의 Train 1.000은 암기 경향이며 복잡도 증가가 일반화 향상으로 이어지지 않음.
2. **데이터 누수 가능성이 있는지** — 참여자·파일·윈도우·특징 벡터의 train/test 중복은 0, 정규화·특징 선택의 test 사용도 없음. 단 라벨 기반 구간 분리(전환 구간 제외), 50% 윈도우 중첩, 비인과적 zero-phase 필터, latency tie-break의 테스트 입력 사용은 성능 해석 시 주의가 필요하며, 연속 스트림에서 실제 성능이 97~98%로 낮아짐을 확인.
3. **높은 정확도의 실제 이유** — 걷기와 서 있기의 물리적 신호 차이가 매우 커 단일 각속도 크기 임계값만으로도 Macro F1 0.995가 나올 만큼 과제가 쉬움. 여기에 라벨 기반 구간 분리로 전환 구간이 제외되고 동일 참여자 내 50% 중첩 윈도우가 평가 표본을 늘려 오프라인 수치가 낙관적으로 보임. 누수 때문만은 아님.
4. **처음 보는 참여자에게도 성능이 유지되는지** — LOSO 32명에서 Accuracy 99.66%(균등 평균), Balanced Accuracy 99.64%, Macro F1 98.98%(참여자 균등) / OOF 99.70%로 대체로 유지. 단 참여자 3처럼 standing 데이터가 13윈도우뿐인 경우 Macro F1 0.789로 하락해 소수 클래스·개인차 취약성이 확인됨.
5. **특정 센서 특징에 지나치게 의존하는지** — 각속도 크기(특히 왼발 평균)가 가장 중요하고 단일 각속도 임계값만으로도 Macro F1 0.9948. 상위 20특징·기본 통계·가속도만으로도 0.998 수준이라 특정 한 특징에 완전히 의존하지는 않지만 각속도 신호 의존도가 높음. bias 20% 같은 각속도/가속도 offset에서 급격히 악화되므로 실제 MPU-6050 영점·스케일 보정이 중요.
6. **실제 아두이노 환경에서 예상되는 문제점** — ① bias/offset·스케일 보정 오차에 민감(bias 20% std에서 Macro F1 0.44~0.64로 급락), ② 계단·엘리베이터를 0.95 이상 고신뢰로 걷기/서 있기로 오분류, ③ 전환 구간 감지 지연 약 1.5초·전환 정확도 53~61%, ④ 짧은 보행·전환 구간 취약, ⑤ 50Hz 타이밍·통신 누락 시 보류 정책 필요. 반면 Gaussian noise·scale·jitter·sync·interpolated missing·saturation은 이번 가상 범위에서 비교적 강건했고 한쪽 발 누락은 100% 보류됨.
7. **현재 Logistic Regression 모델을 유지하는 게 적절한지** — **유지가 타당**. 검증 Macro F1이 CNN-LSTM과 동률이고 모델 크기 2.5KB·CPU 추론 0.004ms·특징 포함 0.21ms·설명 가능성·표준 라이브러리 로더 측면에서 우수하며, LOSO/Group CV에서도 안정적. DL은 테스트 오분류 1건으로 약간 우수하지만 방향 민감도(45°에서 Macro F1 0.9885)·bias 민감도(0.439)·크기(317KB)와 런타임 의존성에서 열위. 다만 실제 배포 전 calibration/bias 보정과 OOD 대응은 필요.
8. **추가 학습 데이터나 모델 개선이 필요한지** — 필요. ① 계단·엘리베이터 등 미학습 행동을 unknown/다중 클래스로 포함하거나 OOD detector 추가, ② 실제 MPU-6050 보정·노이즈 실측 데이터 확보, ③ 전환 구간 라벨/시퀀스 모델 또는 smoothing/후처리, ④ standing 데이터가 적은 참여자·고령자·보행 장애 데이터 추가, ⑤ 2초 윈도우·상위 20특징/기본 통계 특징으로 경량화 검토. 현재 결과만으로 실제 어르신·자체 하드웨어 성능을 보장할 수 없음.

# 데이터·모델 출처와 재현 방법

## 1. 포함한 학습 완료 모델·메타데이터

| 경로 | 내용 | 크기 |
|---|---|---:|
| `ml/models/dl/cnn_lstm.onnx` | 12채널(양발 6+6) CNN-LSTM, 입력 `(batch, 12, 100)`, 출력 2클래스(`standing`, `walking`), CPU ONNX | 310 KB |
| `ml/models/dl/cnn1d.onnx` | 12채널 1D-CNN ONNX | 308 KB |
| `ml/models/xgb_imu_v1.json` | XGBoost IMU 모델 | 200 KB |
| `ml/models/imu_walking_standing_v1.joblib` | Logistic Regression 모델 | 2.4 KB |
| `ml/models/preprocessor.json`, `feature_names.json`, `model_metadata.json`, `imu_walking_standing_v1.json`, `xgb_imu_v1_metadata.json` | 정규화·특징 정의·모델 메타데이터 | 소형 |
| `ml/experiments/right_foot/models/right_cnn_lstm.onnx` | 오른발 6채널 CNN-LSTM ONNX | 302 KB |
| `ml/experiments/right_foot/models/right_cnn1d.onnx` | 오른발 6채널 1D-CNN ONNX | 300 KB |
| `ml/experiments/right_foot/models/right_lr.joblib` | 오른발 Logistic Regression | 1.9 KB |
| `ml/experiments/right_foot/analysis/models/right_mag_cnn_lstm_best.pt` | 오른발 크기(magnitude) CNN-LSTM 실험 모델 | 84 KB |

- 위 모델은 공개 SIMUL 데이터로 학습한 모델이며, 실제 자체 제작 슬리퍼·어르신 대상 정확도·F1은 검증되지 않았습니다. v3의 CNN-LSTM은 참고용(`reference_only=true`)으로만 사용합니다.
- `ml/models/dl/*_best.pt`, `*_last.pt`, `*_state_dict.pt`는 학습 체크포인트입니다. 추론에는 ONNX 파일을 사용합니다.

## 2. 공개 데이터셋

### 2-1. SIMUL — Synchronized IMU Dataset of Walking People at Six Body Locations

- 저장소: https://github.com/simpleLoc/SIMUL-dataset (commit `ee7eb4e89bf33a17cafb4268207b802773427493`)
- 공식 홈페이지: https://simpleloc.github.io/SIMUL-dataset/
- 라이선스: **CC-BY-SA-4.0** (출처 표시·동일 조건 변경 허용)
- 사용 범위: 75개 파일·32명, 80Hz IMU, 보행/서기 2클래스, 계단·엘리베이터 제외. 2초 100샘플(50Hz 리샘플)·1초 이동 윈도우, 참여자 단위 22/5/5 분할(Train 19,934 / Validation 3,697 / Test 4,725 윈도우).
- 원본 데이터는 용량(2.5GB) 때문에 저장소에 포함하지 않았습니다. `ml/data/download_simul.sh`로 내려받고, `ml/training/eda_simul.py`, `ml/training/train_*.py`, `ml/training/evaluate_dl.py`로 전처리·학습·평가를 재현합니다.
- 제외한 대용량 파일: `ml/data/raw/`, `ml/data/processed/`, `ml/experiments/right_foot/data/*.npy`, `ml/experiments/right_foot/analysis/data/`(원본·전처리 배열).

### 2-2. PMData — Physical Activity Monitoring Data

- 공식 설명: https://datasets.simula.no/pmdata/
- 저장소: https://osf.io/vx4bk/
- 라이선스: **CC BY 4.0** (논문 DOI 10.1145/3339825.3394926)
- 사용 범위: 참여자 p01~p16의 Fitbit `steps.json`만 사용(약 75MB). 사진·설문·Google Forms·PMSys·다른 Fitbit 파일은 사용하지 않았습니다.
- 원본은 저장소에 포함하지 않았습니다. `ml/experiments/pmdata_download.py`로 내려받고 `ml/experiments/pmdata/eda_pmdata.py`, `run_scenarios.py`로 분석을 재현합니다. 집계 결과(`ml/experiments/pmdata/results/`, `processed/`, `figures/`)와 보고서(`ml/reports/pmdata_report.md`)를 포함했습니다.

### 2-3. 공공데이터포털(data.go.kr) 복지·시설·급식·기상 데이터

- 출처: 공공데이터포털(중앙부처·지자체 복지서비스, 사회복지시설, 무료급식소, 기상특보) — 각 API의 이용 조건에 따릅니다.
- 샘플 데이터: `telescopefish-backend-v3/data/samples/`, `data/cache/`, `data/samples/`(기존 팀원 수집분) — 공개 데이터 샘플이며 개인정보·실측 위치 기록이 아닙니다.
- 실시간 수집은 `DATA_GO_KR_KEY` 환경변수가 있을 때만 동작하며, 키는 저장소에 포함하지 않았습니다. 키가 없으면 포함된 샘플 데이터로 RAG가 동작합니다.
- 시설·급식소의 주소·전화·좌표는 공개된 시설 정보이며, 개인 위치 기록이 아닙니다.

## 3. 모델 성능 요약 (공개 SIMUL Test 기준)

| 모델 | Accuracy | Macro F1 | 비고 |
|---|---:|---:|---|
| 12채널 CNN-LSTM | 0.999788 | 0.999694 | `ml/models/dl/cnn_lstm.onnx` |
| 12채널 1D-CNN | 0.999788 | 0.999694 | `ml/models/dl/cnn1d.onnx` |
| Logistic Regression (36특징) | — | 0.998467 | `ml/models/imu_walking_standing_v1.joblib` |
| 오른발 6채널 CNN-LSTM | 0.999153 | 0.998774 | `ml/experiments/right_foot/models/right_cnn_lstm.onnx` |

- 위 수치는 공개 SIMUL 데이터의 참여자 분리 테스트 결과이며, **실제 스마트 슬리퍼·어르신 대상 성능이 아닙니다.** 실측 슬리퍼 정답 라벨이 없어 실측 정확도·F1은 산출하지 않았습니다.
- 상세 보고서: `ml/reports/ml_report.md`, `ml/reports/generalization_report.md`, `ml/reports/pmdata_report.md`, `ml/reports/v3_final_integration_report.md`, `ml/experiments/balance_stability/BALANCE_ANALYSIS_REPORT.md`, `ml/experiments/right_foot/REPORT.md`, `ml/experiments/right_foot/field_eval/SUMMARY.md`.
- 그래프: `ml/figures/`, `ml/experiments/figures/`, `ml/experiments/pmdata/figures/`, `ml/experiments/balance_stability/outputs/figures_balance/`, `ml/experiments/right_foot/figures/`.

## 4. 재현 명령 예시

```bash
# 공개 데이터 다운로드 (별도, 대용량)
bash ml/data/download_simul.sh
python ml/experiments/pmdata_download.py

# ML/DL 학습·평가 (루트 requirements.txt = ml/requirements.txt)
pip install -r ml/requirements.txt
python ml/training/eda_simul.py
python ml/training/train_models.py
python ml/training/train_cnn_lstm.py
python ml/training/evaluate_dl.py

# PMData 분석
python ml/experiments/pmdata/eda_pmdata.py
python ml/experiments/pmdata/run_scenarios.py

# 보행 균형 분석 테스트
python -m pytest ml/experiments/balance_stability/tests -q
```

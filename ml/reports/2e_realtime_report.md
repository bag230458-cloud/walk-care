# 2E 실시간 모델 연동·공개 데이터 재생·세 화면 검증 보고서

기존 2D 모델 파일(`ml/models/imu_walking_standing_v1.json`, `ml/models/dl/*`)과 2D·추가 검증 결과(`ml/evaluation/*`, `ml/experiments/*`)는 보존했다. 추가 모델 학습 없이 저장된 모델을 사용했다.

## 1. 최종 실시간 적용 모델

- 활성 모델: **CNN-LSTM (ONNX Runtime CPU, `simul-cnn-lstm-v1.0.0`)** (`WALKCARE_ACTIVE_MODEL` 기본값 `cnn_lstm`)
- 비교 가능 모델: Logistic Regression(`imu-v1` JSON), XGBoost(`xgb_imu_v1.json`, OpenMP 충돌 방지를 위해 **별도 작업자 프로세스**에서 로드·추론), 1D-CNN ONNX, CNN-LSTM ONNX
- 선정 이유:
  - 검증 데이터 0.70 신뢰도 기준 Macro F1: CNN-LSTM 1.0000(보류 0.027%), Logistic Regression 0.999593(보류 0.108%), 1D-CNN 0.999187, XGBoost 0.998377
  - 연속 데이터: CNN-LSTM Macro F1 0.9724·전환 구간 0.6089·짧은 보행 0.7078·시작/정지 지연 1.34/1.33초로 LR(0.9691·0.5297·0.6508·1.48/1.66초)·XGBoost(0.9660·0.5286·0.6247·1.46/1.61초)·1D-CNN(0.9668·0.5063·0.6247·1.55/1.58초)보다 우수
  - 로컬 CPU ONNX 추론 약 0.06~0.14ms/윈도우, 모델 317KB
- Soft Voting 앙상블: 검증 데이터에서 0.1 단위 가중치 grid 탐색 결과 최적(0.9 CNN-LSTM + 0.0 LR + 0.0 XGB + 0.1 1D-CNN)이 CNN-LSTM 단일과 검증/테스트 성능이 동일(둘 다 보류 제외 Macro F1 1.0, 보류율 0.027%)했고, 동일 가중 4모델은 검증 Macro F1 0.999593으로 오히려 낮아 **최종 적용하지 않음**.
- 모델 간 불일치·모델-압력 규칙 불일치·보정 미완료·저신뢰도·한쪽 누락·연결 끊김·미착용·측정 중단은 판정 보류로 처리한다. XGBoost 작업자 프로세스는 OpenMP/PyTorch 충돌 재발 방지를 위한 조치이며 `KMP_DUPLICATE_LIB_OK`를 사용하지 않는다.

## 2. XGBoost·1D-CNN 연속 데이터 추가 검증 (동일 테스트 참여자·동일 causal 윈도우)

파일: `ml/experiments/continuous/continuous_4models_comparison.csv/json`, `continuous_4models_predictions.csv`
조건: 테스트 참여자 14개 원본 파일 causal 50Hz 스트림, 2초 12채널 윈도우 4,859개, 신뢰도 임계값 0.70, 새 모델·임계값 테스트 튜닝 없음.

| 모델 | 전체 Acc | 전체 Macro F1 | 안정 구간 Macro F1 | 전환 구간 Acc | 전환 구간 Macro F1 | 5초 이하 짧은 보행 Acc | 시작 지연 평균 | 정지 지연 평균 | 보류율 | CPU 추론 ms/윈도우 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Logistic Regression | 0.977995 | 0.969094 | 0.999366 | 0.531532 | 0.529661 | 0.671429 | 1.485초 | 1.657초 | 0.864% | 0.026 |
| XGBoost | 0.975615 | 0.965961 | 0.998734 | 0.528926 | 0.528636 | 0.638889 | 1.456초 | 1.610초 | 0.412% | 0.794 |
| 1D-CNN ONNX | 0.976200 | 0.966802 | 1.000000 | 0.506438 | 0.506292 | 0.638889 | 1.549초 | 1.580초 | 0.556% | 0.153 |
| CNN-LSTM ONNX | 0.980169 | 0.972362 | 0.999684 | 0.609053 | 0.608948 | 0.722222 | 1.337초 | 1.333초 | 0.370% | 0.139 |

- XGBoost는 검증/정적 LOSO에서는 우수했으나 연속 전환·짧은 보행·지연·전체 Macro F1에서 Logistic Regression과 CNN-LSTM보다 낮아 실시간 활성 모델로 채택하지 않음.
- 1D-CNN은 안정 구간 1.0이지만 전환 구간 0.506으로 가장 낮음.

## 3. 동작 전환 구간 개선 실험

파일: `ml/experiments/continuous/transition_improvements.csv/json`
방법: 기존 CNN-LSTM 2초 윈도우 baseline과 1초 보조 LR(train 윈도우 마지막 1초, 고정 36특징), 1초/2초 예측 불일치 보류, 최근 1초(0.5초 vs 0.5초) 움직임 변화량 임계 보류(검증 참여자에서 hold≤15% 제약으로 선택, threshold 6.823), 결합 보류를 비교.

| 방법 | 전체 Acc | 전체 Macro F1 | 전환 Acc | 전환 Macro F1 | 짧은 보행 Acc | 보류율 | 시작/정지 지연 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 기존 2초 CNN-LSTM | 0.980169 | 0.972362 | 0.609053 | 0.608948 | 0.722222 | 0.370% | 1.337 / 1.333초 |
| **1초 보조 LR** | **0.986951** | **0.981718** | **0.766129** | **0.766129** | **0.853333** | 0.638% | **1.063 / 1.012초** |
| 1초/2초 불일치 보류 | 0.987662 | 0.982557 | 0.718447 | 0.718340 | 0.825397 | 1.585% | 1.337 / 1.333초 |
| 최근 움직임 변화 보류 | 0.979587 | 0.972111 | 0.609053 | 0.608948 | 0.722222 | 3.211% | 1.337 / 1.333초 |
| 결합 보류 | 0.987295 | 0.982401 | 0.718447 | 0.718340 | 0.825397 | 4.425% | 1.337 / 1.333초 |

- 1초 보조 LR은 전환 구간·짧은 보행·감지 지연을 크게 개선했지만, 정적 검증 Macro F1은 0.996143로 2초 모델(0.999594)보다 낮아 모델 선정 기준(검증 Macro F1)에서는 2초 CNN-LSTM을 유지했다. 2E에서는 기존 2초 CNN-LSTM + 모델 간/규칙 충돌 보류 정책을 적용했으며, 1초 보조 모델은 다음 개선 후보로 기록한다.
- 움직임 변화량 단독 보류는 효과 없음(성능 동일, 보류만 증가).
- 압력 접촉·해제 이벤트 결합과 모델-규칙 교차 확인은 SIMUL에 압력이 없어 공개 연속 데이터에서는 **미실시**이며, 합성 시뮬레이터 normal/slow/still/seated에서 모델-규칙 일치·불일치 보류를 별도 확인했다.

## 4. 서버 실시간 모델 연동

- `app/model_runtime.py`: 서버 시작 시 활성 CNN-LSTM ONNX 1회 로드, 나머지 모델은 지연 로딩. Logistic Regression은 `ModelRunner.predict_imu()` 사용, XGBoost는 별도 작업자 프로세스(`app/xgb_worker.py`)에서 로드·추론, 1D-CNN/CNN-LSTM은 ONNX Runtime CPU.
- `app/realtime.py`: 양발 50Hz 12채널 물리 단위(m/s², rad/s, 중력 포함) 최근 2초 100샘플을 구성해 `extract_imu_features()`(49특징)와 원시 12×100 시계열을 동시에 평가. future 참조 zero-phase 필터 없이 저장된 실시간 패킷만 사용(공개 재생은 causal 50Hz 변환).
- 스냅샷에 `ml`, `ml_models`, `model_agreement`, `model_rule`, `alerts`, `display`, `imu_series`, `ml_window`, `last_inference_at`, `calibration`, `activity_history`, `replay`를 포함.
- 이상/보류: 연결 끊김·미착용·착용 미확인·측정 중단·보정 미완료·한쪽/데이터 부족·단위 불일치·저신뢰도·모델 간 불일치·모델-압력 규칙 불일치를 별도 관리하며 끊김/측정 중단 시 이전 예측을 지우고 판정 보류로 표시한다. 낙상·질환·자세 이상은 확정하지 않는다.

## 5. 센서 보정 준비

- `app/calibration.py`: 좌우별 자이로 bias, 가속도 offset/scale, 중력, 축 방향, ADC/정규화 압력 무부하·착용값, 포화 여부, 실제 샘플링 주파수 입력 구조 검증. `calibrated`는 필수 항목이 모두 있을 때만 허용.
- API: `POST /api/sensor/calibrations` (`X-Device-Token`), `GET /api/sensor/calibrations` 대신 스냅샷 `calibration`으로 운영자 화면에 표시. 실제 아두이노 세션은 보정 미완료 시 모델 판정 보류(`calibration_required`), 시뮬레이터/공개 재생은 "실측 보정 아님"으로 표시. 실제 센서 보정 완료로 표시하지 않는다.

## 6. 공개 데이터 실시간 재생

- `app/replay.py`: SIMUL 참여자·파일 선택, 시작/일시정지/재개/종료. 원본 80Hz를 forward-only `sosfilt` + 과거 샘플 보간으로 50Hz 변환 후 1초 패킷을 **실제 서버 센서 패킷 처리 경로**(`ingest_sensor_packet`)로 순차 전송.
- 출처 `simul_public_replay`/`data_kind=public_replay_imu`로 구분, 압력센서 없음은 `pressure_available=false`, `rule_available=false`, 걸음·압력은 "미측정" 표시. 정답 라벨은 재생 평가용으로만 상태에 표시하며 모델 입력에 사용하지 않는다.
- 운영자 API: `GET /api/replay/catalog`, `GET /api/replay/status`, `POST /api/replay/start`, `/pause`, `/resume`, `/stop` (복지사 계정만).

## 7. 세 화면 연동 및 실제 브라우저 검증

- 어르신 화면: 현재 걷고 있어요/서 있어요/움직임 확인 중/측정 준비 중, 슬리퍼 연결, 현재 측정 걸음 수·활동 시간, 확률·모델 버전, 미측정 표시.
- 보호자 화면: 현재 활동 상태, 마지막 활동 시간, 최근 활동량 변화, 기기 연결, 보정 상태, 안부 확인 요청·응답 상태(기존 기능 유지).
- 운영자 화면: A/B/C 실시간 상태, 모델 예측·확률, 규칙 검출·일치 여부, 4모델 비교표(예측/확률/추론 시간/일치 여부), 압력 그래프, 가속도·각속도 시계열 그래프, 품질, 모델 버전·마지막 추론 시각, 데이터 출처, 최근 상태 변화 이력, 재생 제어.
- 로컬 Playwright 스크립트 `ml/experiments/e2e/verify_ui.py`로 세션 분리(sw_kim/elder_b/guardian_b) 브라우저 검증 완료:
  - 검증 결과: `ml/reports/screenshots/ui_verification.json`
  - 모든 체크 통과: 재생 시작 후 모델 추론 표시, 운영자 화면 자동 갱신, 4모델 비교표, 어르신·보호자 모델 상태 표시, 세 화면 상태 일치, 연결 끊김 감지 및 재연결, 상담 입력 초안 폴링 중 유지
  - API `/api/realtime` 평균 4.69ms·최대 6.0ms, 모델 추론 CNN-LSTM 0.115ms, 1D-CNN 0.141ms, LR 0.019ms, XGBoost 0.497ms(작업자 IPC 포함). UI는 1초 polling이므로 센서 수신→화면 반영은 약 1초 이내.

### 스크린샷 경로

- `ml/reports/screenshots/operator_dashboard_replay.png`
- `ml/reports/screenshots/operator_replay_controls.png`
- `ml/reports/screenshots/operator_realtime_models.png`
- `ml/reports/screenshots/elder_realtime.png`
- `ml/reports/screenshots/guardian_realtime.png`
- `ml/reports/screenshots/operator_connection_lost.png`
- `ml/reports/screenshots/operator_reconnected.png`
- `ml/reports/screenshots/operator_consultation_draft_preserved.png`

## 8. 실행 방법

```bash
WALKCARE_DEVICE_TOKEN=demo-device-token .venv/bin/python -m app.server --host 0.0.0.0 --port 8000 --db data/presentation.db
```
- 브라우저 `http://127.0.0.1:8000/`에서 `sw_kim`(운영자/복지사), `elder_b`(어르신), `guardian_b`(보호자) 각각 다른 세션으로 접속.
- 공개 데이터 재생: 운영자 화면 "공개 데이터 실시간 재생"에서 표시 대상(A/B/C), SIMUL 참여자, 파일, 속도 선택 후 재생 시작/일시정지/재개/재생 종료. (기본 SIMUL 참여자 7 · 첫 파일)
- 활성 모델 변경: `WALKCARE_ACTIVE_MODEL=lr|xgb|cnn1d|cnn_lstm` (기본 `cnn_lstm`).

## 9. 아두이노 연결 시 필요한 작업

- 펌웨어: 50Hz 12채널(m/s²·rad/s, 중력 포함) 1초 50행 패킷을 `POST /api/sensor/packets`로 전송, `X-Device-Token` 헤더, `source=arduino_realtime`, 세션 등록(device_pair_id).
- 보정: 정지 상태 자이로 bias, 가속도 offset/scale, 중력, 축 방향, FSR402 ADC 무부하/착용값, ±16g/±2000dps 범위·포화 확인 후 `POST /api/sensor/calibrations` 제출. 보정 미완료 동안 모델은 판정 보류.
- 실제 아두이노 패킷 형식이 바뀌면 `app/sensor_input.py`의 `adapt_sensor_packet()`만 수정.

## 10. 구현 완료 / 미검증

- 완료: 4모델 실시간 CPU 추론(XGBoost 프로세스 분리), 모델 비교·앙상블 검증, 2E 실시간 스냅샷·보류 정책, 어르신·보호자·복지사 1초 자동 갱신, 공개 SIMUL 실시간 재생 제어, 센서 보정 입력 구조/API/화면, Playwright 3세션 UI 검증 및 스크린샷, 자동 테스트 82개.
- 미검증: 실제 ESP32-C3/MPU-6050/FSR402 배선·단위·축·50Hz 타이밍·실측 보정, 실제 아르신/현장 성능, 압력 접촉·해제 이벤트 융합 실측, 1초 보조 모델의 검증 참여자 연속 데이터 추가 검증(다음 후보), 실제 공공데이터·LLM 추천.

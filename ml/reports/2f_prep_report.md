# 2F 사전 연동·보완 결과 보고서 (2026-12-18)

## 1. 범위와 보존 원칙

- 2F 사전 단계로 실제 하드웨어 연결 전 센서 입력 경로·보정·증분 처리·보행 특징·브라우저 검증·1초 보조 모델 검증·연동 문서를 정리했다.
- 활성 모델은 **CNN-LSTM ONNX**(`simul-cnn-lstm-v1.0.0`)을 유지했다. 기존 2D 학습 모델·평가·검증 산출물은 수정·재학습하지 않았다.
- 웹 프론트엔드(`static/app.js` 등)는 수정하지 않았다. 기존 화면·기능은 유지하고, 프론트엔드 연동 규격은 `API_SPEC.md`로 정리했다.
- 실제 아두이노·FSR402·MPU-6050 실측 입력이 필요한 검증은 미실시로 구분한다.

## 2. 실제 하드웨어 구성 반영

- 한 발: ESP32-C3 Super Mini 1, MPU-6050 1, FSR402 2(뒤꿈치 1·엄지쪽 발볼 1), 170홀 미니 브레드보드 1. 전체 ESP32-C3 2, MPU-6050 2, FSR402 4.
- 좌우 보드는 독립 부팅·독립 Wi-Fi 전송. `device_id`, `boot_id`, 보드별 `seq`를 사용하며 서버 중복 키는 `(session_id, side, device_id, boot_id, seq)`이다. GPIO 핀·ADC 감쇠·배선은 문서에서 임의 지정하지 않았다.
- FSR402는 ESP32-C3 ADC1 기반 ADC 카운트(`pressure_mode="adc"`) 또는 정규화 0~1(`normalized`)로 수신한다.
- MPU-6050은 `imu_units`로 구분한다:
  - `mpu6050_lsb`: 레지스터/드라이버 정수값. `mpu6050_accel_range_g`(2/4/8/16), `mpu6050_gyro_range_dps`(250/500/1000/2000) 필수. 범위 누락 패킷은 400 거절.
  - `mpu6050_raw`: 이미 g·deg/s로 환산된 실수값.
  - `common`: 이미 m/s²·rad/s(중력 포함).
  - `imu_calibrated=true`(펌웨어 보정 완료)이면 서버 `apply_imu_calibration()`을 중복 적용하지 않는다.

## 3. 센서 보정 파이프라인

`원시 행 → (mpu6050_lsb/raw) 단위 변환 → 좌우별 서버 보정 → 압력 ADC 보정 → 시간 동기화·품질 확인 → 특징 추출/CNN-LSTM/규칙 → 스냅샷` 순서로 연결했다.

- `app/calibration.py`의 `transform_packet_rows()`가 좌우별 `mpu6050_to_common()`·`apply_imu_calibration()`을 실제 수신 행에 적용한다.
- 압력은 뒤꿈치·발볼을 **각각 독립 보정**한다(`adc_*_unloaded`, `adc_*_worn`, 선택 `pressure_*_unloaded/worn`). 한 센서라도 ADC 기준값이 없거나 무부하=착용이면 해당 패킷을 `pressure_adc_missing_calibration_packets`로 기록하고, 보정 상태를 `calibrated`로 유지하지 않으며 `quality=insufficient`·`display.state=calibration_required`로 보류한다. 압력 0을 정상 측정값으로 표시하지 않는다.
- 시뮬레이터(`sensor_simulator`)와 SIMUL 공개 재생(`simul_public_replay`)은 `actual_calibration_allowed=false`로 단위 변환·실기기 보정을 적용하지 않는다.
- 테스트용 보정값은 격리된 임시 DB에서만 사용했고, 실제 하드웨어 실측 보정 완료를 의미하지 않는다.
- 스냅샷 `processing`에 `unit_conversion_applied_packets`, `register_lsb_conversion_packets`, `imu_calibration_applied_packets`, `pressure_adc_conversion_applied_packets`, `pressure_adc_missing_calibration_packets`, `firmware_calibrated_packets`를 노출한다.

## 4. 장시간 실시간 처리 — 증분 처리

- 기존 `_recompute_sensor_session()`의 전체 `sensor_packets` 재조회·전체 평가를 제거하고 `app/sensor_incremental.py` + `sensor_session_state` 테이블 기반 증분 처리로 전환했다.
- 증분 상태: 최근 2초 IMU 입력 버퍼(최대 240샘플/발), 그래프용 압력 최근 60샘플/발, 누적 걸음·활동 시간, 분별 집계(`minute_buckets`), 발별 접촉 상태(`FootState`), 최근 6개 1초 창 원본·상태, 보행 특징 누적기, 마지막 패킷 키·순번.
- 같은 초의 좌우 패킷은 도착 순서와 무관하게 최근 테일 창만 재처리한다. 너무 오래된 역순/늦은 패킷, 보정 변경, 상태 버전 불일치는 DB 패킷을 정렬 재생해 전체 재구성한다(정확성 우선).
- 재전송은 중복 키로 무시, 충돌은 기존 유지+품질 불충분, 서버 재시작은 저장된 증분 상태를 이어 쓴다. 전체 재평가 `realtime.evaluate_session()`과 스냅샷 필드·보행 특징이 일치함을 테스트로 확인했다(추론 시간 `inference_ms` 제외).

### 4.1 가속 시뮬레이션 성능·메모리 (합성 패킷, 양발 2패킷/초, 4모델 CPU 추론 포함)

원본: `ml/experiments/performance/long_run_incremental.json`, `.csv`. full baseline은 기존 방식처럼 매 패킷마다 전체 패킷 목록을 `evaluate_session()`으로 재평가한 CPU 비용 추정(DB 쓰기 제외).

| 처리 | 시뮬레이션 | 패킷 수 | 평균 ms | p95 ms | 상태 JSON | peak RSS |
|---|---:|---:|---:|---:|---:|---:|
| 증분 | 60초 | 120 | 18.51 | 23.65 | 271,867 B | 186.2 MB |
| 증분 | 120초 | 240 | 16.02 | 29.65 | 273,486 B | 189.0 MB |
| 증분 | 240초 | 480 | 14.07 | 20.40 | 275,697 B | 191.5 MB |
| 증분 | 480초 | 960 | 13.60 | 22.56 | 280,335 B | 200.9 MB |
| 증분 | 900초 | 1,800 | 14.89 | 23.44 | 288,060 B | 190.1 MB |
| 전체 재계산 기준 | 30초 | 60 | 25.41 | 33.31 | - | 170.3 MB |
| 전체 재계산 기준 | 60초 | 120 | 32.10 | 54.62 | - | 173.8 MB |
| 전체 재계산 기준 | 120초 | 240 | 55.90 | 99.38 | - | 173.5 MB |
| 전체 재계산 기준 | 240초 | 480 | 115.04 | 236.09 | - | 184.4 MB |

- 증분 처리 구간별 평균은 대략 12~16ms로 누적 시간에 따라 증가하지 않았다(첫 구간은 XGBoost 콜드스타트 포함). 전체 재계산 기준은 30초 구간 평균 약 24ms에서 240초 마지막 구간 약 232ms까지 증가했다.
- 증분 상태 JSON은 60초 272KB → 900초 288KB로 소폭만 증가(분별 집계 누적), 최근 테일·IMU·압력 버퍼는 상한 유지. RSS는 약 186~201MB 범위로 측정됐다.
- 실험은 합성 시뮬레이터 가속 전송이며 실제 아두이노·Wi-Fi·네트워크 지연 실측이 아니다.

## 5. 4채널 압력 기반 보행 특징 (`app/gait_features.py`)

스냅샷 `gait_features`에 다음을 제공한다. 압력 없음(공개 재생)은 null/빈 배열이다.

- 좌우 걸음 수: `steps.left/right/total`
- 좌우 접지 시간: `contact_time_ms.left/right.{mean_ms,std_ms,last_ms,count}`
- 걸음 간격: `step_interval_ms.left/right.{mean_ms,std_ms,variability_ms,cv,last_ms,count}`
- 뒤꿈치→발볼 하중 이동 시간: `heel_to_ball_ms.left/right.{mean_ms,std_ms,last_ms,count}`
- 좌우 접지 시간 비대칭: `contact_time_asymmetry_ms`, `contact_time_asymmetry_pct`
- 정지 지속 시간: `stationary_seconds`
- 시간대별 활동량: `activity_by_minute[]`(분별 steps·stationary·valid·insufficient)
- 임계값은 기존 합성 시험용 0.6/0.3(뒤꿈치·발볼 0.6)이며 실제 FSR 보정·현장 검증 후 조정 필요.

## 6. 브라우저 3화면 검증 (프론트 수정 없음)

- `ml/experiments/e2e/verify_ui.py`를 기존 DOM+브라우저 세션 `/api/realtime` 응답 기반으로 보완했다. `if False` 죽은 분기 제거, 참여자·세션·결과 버전·상태·라벨·활성 모델·모델 버전·연결 상태를 3화면에서 비교하고, 표시 가능한 항목(상태 라벨·모델 버전·연결 라벨·운영자 세션)이 실제 DOM에 보이는지 확인한다. 필수 검증 실패 시 exit code 1로 종료한다.
- 결과(`ml/reports/screenshots/ui_verification.json`): `ok=true`, 필수 체크 10개 모두 통과. 어르신·보호자·운영자 동일 세션/버전/상태/모델/연결 확인, 연결 끊김·재연결, 상담 초안 유지, 자동 갱신 통과.
- 지연 측정(같은 로컬 서버, 1초 polling 포함):
  - API `POST /api/sensor/packets` 평균 6.14ms, 서버 패킷 처리 6.05ms, API `GET /api/realtime` 평균 5.96ms(최대 9.35ms).
  - 서버 수신 시점→화면 DOM 반영: 운영자 792.6ms, 어르신 166.7ms, 보호자 538.6ms. 1초 polling 주기에 따라 달라지며 최대 약 1초 이내.
- `static/app.js` 등 프론트엔드 파일은 수정하지 않았다.

## 7. 1초 보조 LR 검증 참여자 연속 검증

- 스크립트: `ml/experiments/continuous/validation_transition_aux_lr.py`; 결과 `validation_transition_aux_lr.{json,csv}`, `validation_transition_aux_lr_predictions.csv`. 기존 테스트 참여자 실험·산출물은 보존.
- 검증 참여자 5명·8파일, 공통 2초 평가 시점 3,776윈도우. 전환 이벤트는 standing↔walking 전환 시점부터 다음 실제 활동 전환 직전까지, 미검출 이벤트 전수 기록. 짧은 보행은 50Hz 코드 1 연속 5초 이하 구간 55개를 이벤트 단위로 평가.

| 방법 | 공통 Macro F1 | 공통 Accuracy | 공통 보류율 | 전환 검출 | 전환 평균 지연 | 짧은 보행 검출 |
|---|---:|---:|---:|---:|---:|---:|
| 2초 CNN-LSTM 단독 | 0.977243 | 0.984354 | 0.132% | 68/68 (100%) | 1.394초 | 30/55 (54.5%) |
| 1초 LR 단독 | 0.981035 | 0.986926 | 0.742% | 68/68 (100%) | 1.173초 | 43/55 (78.2%) |
| CNN-LSTM+1초 LR 전환 보조 | 0.979239 | 0.985692 | 0.053% | 68/68 (100%) | 1.129초 | 43/55 (78.2%) |

- 시작/정지 전환: 보조 34/34·34/34, 평균 지연 1.136/1.122초(CNN-LSTM 1.460/1.328초).
- 검증 기준으로 1초 LR/전환 보조는 짧은 보행 검출 +23.6%p, 전환 지연 단축, 공통 Macro F1 소폭 상승의 개선 근거가 있었다. 다만 전환 보조는 1초 LR 단독과 이벤트 검출률이 같고, 실제 센서·압력 실측 검증 전이므로 **현재 CNN-LSTM을 활성 모델로 유지**하고 2F 후속 후보로 보류한다.
- 테스트 데이터는 이번 선택 판단에 사용하지 않았고, 기존 테스트 연속 실험 결과도 변경하지 않았다.

## 8. 테스트·문서

- 전체 자동 테스트: `.venv/bin/python -m pytest -q` → **88 passed** (기존 82 + 신규 6: 보정/ADC/MPU LSB·증분 패리티/재시작·보행 특징·공개 재생 null).
- 신규 테스트 파일: `tests/test_2f_prep.py`.
- 신규/갱신 문서: `API_SPEC.md`(프론트 연동 명세), `ARDUINO_INTEGRATION.md`(하드웨어 담당자 전달), `CONTRACT.md`, `PROGRESS.md`, `HANDOFF.md`.
- 미실시·미검증: 실제 ESP32-C3 ADC1·MPU-6050 배선/핀/감쇠, 실제 FSR402 ADC 무부하·착용 실측, 실제 gyro bias·accel offset/scale, Wi-Fi 지연·재부팅 현장 시험, 실물 50Hz 타이밍, 실제 보행 대비 보행 특징·임계값, 실기기 성능.

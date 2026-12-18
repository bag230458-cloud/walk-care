# API_SPEC — 프론트엔드 연동용 API 명세

작성 기준: 2026-12-18, 2F 사전 연동 단계. 서버는 Python 표준 HTTP 서버 + SQLite이며 기본 포트 8000이다. 이 문서는 기존 화면을 수정하지 않고 프론트엔드 담당자가 바로 연결할 수 있도록 현재 구현된 API 계약을 정리한 것이다. 센서 장치용 상세 전송 규격은 `ARDUINO_INTEGRATION.md`를 함께 참고한다.

## 1. 공통

- Base URL 예: `http://<SERVER_IP>:8000`
- JSON 요청 헤더: `Content-Type: application/json; charset=utf-8`
- 브라우저 사용자 인증: `POST /api/login` 후 서버가 설정하는 `HttpOnly; SameSite=Lax; Path=/` 쿠키 `walkcare_session` (유효 8시간). 서버는 `Authorization: Bearer <session token>`도 허용하지만 로그인 응답 본문에는 토큰을 넣지 않으므로 브라우저에서는 쿠키 방식을 사용한다.
- 장치 인증: 센서 API(`/api/sensor/*`)만 `X-Device-Token: <WALKCARE_DEVICE_TOKEN>` 헤더가 필요하다.
- 날짜: `YYYY-MM-DD`(KST 시연 기준), 시각: ISO-8601 UTC 문자열(예: `2026-12-18T15:12:50+00:00`). 서버 `last_packet_at` 등은 초 단위 정밀도다.
- 성공 응답은 200 JSON. 오류 응답 형식:

```json
{"error": {"code": "forbidden", "message": "권한이 없습니다.", "details": null}}
```

- 주요 HTTP 상태: `400` 잘못된 요청/형식, `401` 로그인 필요·세션 만료·기기 인증 실패, `403` 역할/담당/공유 권한 없음, `404` 대상 없음, `409` 상태 충돌(중복 응답·철회·세션 불일치 등), `413` 요청 본문 초과, `503` 서버 기기 토큰 미설정. `500`은 내부 오류(민감정보 미포함).
- 금액·의학 점수 없음. 보행 상태는 질환·낙상·복지 위기를 확정하지 않는다. `null`은 “미측정/계산 불가”를 뜻하며 0과 구분한다.

## 2. 엔드포인트 목록

| 구분 | 메서드/경로 | 인증 | 용도 |
|---|---|---|---|
| 상태 | GET `/api/health` | 없음 | 서버·ML 런타임 상태 |
| 데모 | GET `/api/demo/accounts` | 없음 | 시연 계정 목록 |
| 데모 | GET `/api/demo/config` | 없음 | 시연 기간/라벨 |
| 인증 | POST `/api/login` | 없음 | 계정 로그인(쿠키 설정) |
| 인증 | POST `/api/logout` | 쿠키 | 로그아웃 |
| 인증 | GET `/api/me` | 쿠키 | 현재 계정 |
| 실시간 | GET `/api/realtime` | 쿠키 | 역할별 실시간 센서 상태(1초 polling 권장) |
| 기준선 | GET `/api/participants/{id}/baseline` | 역할별 | 개인별 다지표 기준선·추세·관측 상태 |
| 일별 | GET `/api/participants/{id}/daily` | 역할별 | 일별 활동량·보행 특징·품질 |
| 추세 | GET `/api/participants/{id}/trends` | 역할별 | 최근 7일·28일 활동량 추세 |
| 보행 안정성 | GET `/api/participants/{id}/gait-stability` | 역할별 | 보행 안정성 특징·개인 범위·변화량 |
| 이상 탐지 | GET `/api/participants/{id}/anomalies` | 역할별 | 활동 이상 탐지 결과·근거·기기 결측 |
| 관측 상태 | GET `/api/participants/{id}/observation-status` | 역할별 | 관측 품질·기기 상태 |
| 재생 | GET `/api/replay/catalog` | 복지사 | SIMUL 공개 데이터 목록 |
| 재생 | GET `/api/replay/status` | 복지사 | 재생 상태 |
| 재생 | POST `/api/replay/start` | 복지사 | SIMUL 재생 시작 |
| 재생 | POST `/api/replay/pause` | 복지사 | 일시정지 |
| 재생 | POST `/api/replay/resume` | 복지사 | 재개 |
| 재생 | POST `/api/replay/stop` | 복지사 | 종료 |
| 센서 | POST `/api/sensor/sessions` | 기기 토큰 | 세션 등록/상태 갱신 |
| 센서 | POST `/api/sensor/packets` | 기기 토큰 | 1초 센서 패킷 전송 |
| 센서 | POST `/api/sensor/calibrations` | 기기 토큰 | 센서 보정 제출 |
| 대시보드 | GET `/api/dashboard` | 복지사 | 담당 A/B/C 일별 요약 |
| 상담 건 | GET `/api/cases/{case_id}` | 역할별 | 상담 건 상세 |
| 상담 건 | POST `/api/cases/{case_id}/confirm` | 복지사 | 보호자 응답 확인 단계 진행 |
| 상담 건 | POST `/api/cases/{case_id}/consultation` | 복지사 | 상담 저장/수정 |
| 상담 건 | POST `/api/cases/{case_id}/recontact` | 복지사 | 재연락 예정 등록 |
| 상담 건 | POST `/api/cases/{case_id}/events` | 복지사 | 시연 이벤트(인계/공유 종료 등) |
| 상담 건 | POST `/api/cases/{case_id}/guardian-response` | 보호자 | 보호자 응답 |
| 상담 건 | POST `/api/cases/{case_id}/welfare-evidence` | 복지사 | 복지정보 근거 연결 |
| 복지 | GET `/api/welfare/search` | 복지사 | DEMO- 복지정보 3단계 조회 |
| 어르신 | GET `/api/elder/overview` | 어르신 | 본인 요약 |
| 어르신 | POST `/api/elder/respond` | 어르신 | 본인 안부 응답 |
| 어르신 | POST `/api/elder/help-request` | 어르신 | 본인 도움 요청 |
| 보호자 | GET `/api/guardian/summary` | 보호자 | 공유 동의된 요약 |
| 알림 | GET `/api/notifications` | 로그인 | 인앱 알림 |
| 철회 | POST `/api/participants/{id}/withdraw` | 어르신/복지사 | 참여 철회 |
| 일별 | POST `/api/observations` | 복지사 | 일별 관측 입력/정정 |

## 3. 상태·계정·인증

### GET `/api/health`

```json
{
  "ok": true,
  "service": "walkcare-demo",
  "data_kind": "virtual_demo",
  "foreign_api_calls": 0,
  "app_llm_calls": 0,
  "ml_runtime": {
    "active_model": "cnn_lstm",
    "models": {
      "lr": {"status": "not_loaded", "version": null, "loaded": false},
      "xgb": {"status": "not_loaded", "version": null, "loaded": false},
      "cnn1d": {"status": "not_loaded", "version": null, "loaded": false},
      "cnn_lstm": {"status": "connected", "version": "simul-cnn-lstm-v1.0.0", "loaded": true}
    }
  }
}
```

- `status`: `not_loaded`(지연 로딩 전), `connected`, `not_connected`, `error`, `configured` 등. `active_model` 기본값 `cnn_lstm`.
- `model_runtime`은 모델 디렉터리를 사용하는 서버에서만 포함된다.

### GET `/api/demo/accounts`

응답 `{"accounts": [PublicAccount...], "demo": {"label": "가상 시연 · 30일차 마감"}}`.
`PublicAccount`: `id`(계정 ID), `role`(`social_worker|elder|guardian`), `display_name`, `title`, `participant_id`(어르신/보호자 연결 대상), `assigned_participant_ids`(복지사), `guardian_of`(보호자).

시연 계정 예: `sw_kim`(복지사/운영자), `elder_b`(어르신 B), `guardian_b`(보호자 B).

### POST `/api/login`

요청 `{"account_id":"sw_kim"}`. 응답 `{"account": PublicAccount, "expires_at": ISO}` + `Set-Cookie: walkcare_session=...; HttpOnly; SameSite=Lax; Path=/; Max-Age=28800`.
오류: `400 invalid_request`, `401 invalid_account`. 잘못된 계정은 401.
`POST /api/logout`은 세션 삭제 및 쿠키 만료. `GET /api/me`는 `{"account": PublicAccount}`.

### GET `/api/demo/config`

`{"demo_start_date":"2026-11-19","demo_deadline_date":"2026-12-18","label":"가상 시연 · 30일차 마감"}`.

## 4. GET `/api/realtime` — 실시간 센서 상태

1초마다 호출하는 것을 권장한다. 응답은 로그인 계정 역할에 따라 대상 범위가 다르다.

- 복지사: 담당 A/B/C 전체.
- 어르신: 본인 `realtime`만.
- 보호자: 서버가 활성 공유 동의·연결을 확인한 대상의 `realtime`만. 공유 철회·만료·이전 링크는 403.

### 4.1 공통 `realtime` 스냅샷 필드

아래 필드는 복지사 응답의 `participants[].realtime`, 어르신 응답의 `realtime`, 보호자 응답의 `realtime`에서 동일한 구조다. 실시간 세션이 없으면 `null`이다.

#### 식별·출처

| 필드 | 타입 | 의미 |
|---|---|---|
| `snapshot_version` | string | 스냅샷 규약 버전(현재 `"2e"`) |
| `session_id` | string | 센서 세션 ID |
| `participant_id` | string | 참여자 ID(`A/B/C`) |
| `device_pair_id` | string | 기기 쌍 ID |
| `source` | string | `sensor_simulator`, `arduino_realtime`, `simul_public_replay` |
| `source_label` | string | 화면 표시용 출처명 |
| `data_kind` | string | `simulation`, `arduino_realtime`, `public_replay_imu` |
| `source_note` | string | 출처 주의 문구(실측 아님 등) |
| `replay` | object\|null | 공개 재생이면 `{source, file, simul_participant_id}` |
| `generated_at` | ISO string | 서버가 이 응답 스냅샷을 마감한 시각 |

#### 세션·연결·품질

| 필드 | 타입 | 단위/값 | 의미 |
|---|---|---|---|
| `measurement_active` | bool | - | 측정 진행 여부 |
| `closed` | bool | - | 세션 종료 여부 |
| `wear_state` | string | `worn\|not_worn\|unconfirmed` | 착용 상태 |
| `wear_label` | string | - | 착용 상태 한글 라벨 |
| `connection_status` | string | `connected\|stale\|offline\|no_data` | 마지막 패킷 수신 후 경과 기준(기본 2.5초 초과 stale, 6초 초과 offline) |
| `connection_label` | string | - | 연결 상태 한글 라벨 |
| `last_packet_at` | ISO\|null | - | 마지막 수신 시각(초 정밀도) |
| `last_inference_at` | ISO\|null | - | 마지막 추론/세션 결과 저장 시각 |
| `last_measurement_ms` | number\|null | epoch ms | 마지막 샘플 시각 |
| `packet_count` | int | 개 | 수락된 패킷 수 |
| `duplicate_count` | int | 개 | 동일 재전송으로 무시한 패킷 수 |
| `conflict_count` | int | 개 | 같은 키 다른 내용 충돌 수 |
| `quality` | string | `valid\|insufficient\|pending` | 규칙/패킷 품질 |
| `quality_label` | string | - | 품질 한글 라벨 |
| `reasons` | string[] | - | 보류/불충분 사유 목록(중복 제거) |
| `activity_state` | string | `walking\|stationary\|measurement_stopped\|not_worn\|insufficient\|pending` | 규칙 기반 활동 상태 |
| `activity_label` | string | - | 규칙 상태 한글 라벨 |

`activity_state` 우선순위: 측정 중단 > 미착용 > 착용 미확인/연결 비정상(pending) > 불충분 > 걸음>0(walking) > 정지 조건(stationary) > pending.

#### 규칙 기반 걸음·압력

| 필드 | 타입 | 단위/값 | 의미 |
|---|---|---|---|
| `pressure_available` | bool | - | 압력 사용 가능 여부(공개 재생은 false) |
| `rule_available` | bool | - | 압력 기반 규칙 사용 가능 여부 |
| `steps` | object | 걸음 수 | `{left, right, total}`. 공개 재생은 `null` |
| `stationary_seconds` | number\|null | 초 | 정지 판정 누적 초(공개 재생 null) |
| `valid_seconds` | number | 초 | 유효 1초 창 누적 수 |
| `insufficient_seconds` | number | 초 | 불충분/미착용/측정중단/착용미확인 창 누적 수 |
| `window_count` | int | 개 | 관찰 범위의 1초 창 수 |
| `last_window` | object\|null | - | 마지막 1초 창: `window_start_ms`, `window_end_ms`, `status`, `pairing_status`, `wear_state`, `stationary`, `left_steps`, `right_steps`, `time_range_ok`, `reasons` |
| `pressure` | object | 0~1 | `{left:{heel,ball,series[]}, right:{heel,ball,series[]}}`. `series`는 최근 60샘플 `{abs_ms, rel_ms, heel, ball}` |
| `minute_buckets` | array | - | 시간대별 활동량(분 단위). 아래 필드 표 참조 |
| `thresholds` | object\|null | - | 적용된 합성 시험용 임계값과 주의 문구. 실측 보정 전 수치 |

`minute_buckets[]`: `{minute_start_ms, minute_end_ms, steps:{left,right,total}, stationary_seconds, valid_seconds, insufficient_seconds, window_count, window_starts_ms[], reasons[], quality}`. 시간대별 활동량은 이 필드를 사용한다.

#### IMU 시계열·모델 입력

| 필드 | 타입 | 단위/값 | 의미 |
|---|---|---|---|
| `imu_series` | object | m/s²·rad/s | `{left:[{abs_ms,rel_ms,ax,ay,az,gx,gy,gz}], right:[...], units:{accel,gyro,accel_includes_gravity}, sample_rate_hz}`. 최근 60샘플 |
| `ml_window` | object | - | `{valid, reason, reason_detail, sample_rate_hz, window_samples, window_seconds, expected_samples, expected_interval_ms, window_span_ms, grid_tolerance_ms, grid_start_ms, grid_end_ms, sample_count_left, sample_count_right, available_sample_count_left, available_sample_count_right, span_ms_left, span_ms_right, sync_offset_ms, left:{missing_slots_ms, duplicate_times_ms, duplicate_slots_ms, unassigned_sample_times_ms, max_jitter_ms,...}, right:{...}}`. 계약: 공통 패킷 `t0_ms` 기준 예정 종료 슬롯 `t0_ms+980ms`로 2초 격자(50Hz 100슬롯, 20ms 간격)를 고정한다. 양발 각각 유효 샘플이 정확히 100개·중복 시각 없음·미할당 없음·최신 시각 차 ≤60ms여야 `valid=true`. 중간/마지막/첫 샘플 결측·중복·불완전 창은 `valid=false`·추론 보류이며 이전 구간 샘플로 100개를 채우지 않는다. ±8ms 이내 지터는 실제 시각을 보존한 채 허용하고 ±9ms 이상은 보류한다 |
| `processing` | object | 패킷 수 | 단위·보정 적용 감사: `actual_calibration_allowed`, `packet_count`, `unit_conversion_applied_packets`, `register_lsb_conversion_packets`, `imu_calibration_applied_packets`, `pressure_adc_conversion_applied_packets`, `pressure_adc_missing_calibration_packets`, `firmware_calibrated_packets` |

`processing.actual_calibration_allowed`는 `source=arduino_realtime`일 때만 true다. `register_lsb_conversion_packets`는 `imu_units="mpu6050_lsb"`(MPU-6050 레지스터/드라이버 정수값)에서 LSB→물리 단위 변환이 적용된 패킷 수만 집계하며, `mpu6050_raw`(이미 g·deg/s로 환산된 값) 변환은 포함하지 않는다. 두 변환 모두 `unit_conversion_applied_packets`에는 포함된다.

#### 모델 추론

| 필드 | 타입 | 의미 |
|---|---|---|
| `active_model` | string\|null | 활성 모델 키(`lr`, `xgb`, `cnn1d`, `cnn_lstm`) |
| `active_model_label` | string\|null | 활성 모델 표시명 |
| `ml` | object | 활성 최종 결과(아래 공통 모델 결과 구조) |
| `ml_models` | object | 4개 모델 결과 맵 `{lr, xgb, cnn1d, cnn_lstm}` |
| `model_agreement` | object | `{active_model, predicted_labels, all_agree, disagreement, disagreeing_models[], agreeing_models[]}` |
| `model_rule` | object | `{rule_available, rule_state, model_label, agreement(bool\|null), conflict(bool), comparison(available\|unavailable), reason}`. 압력 규칙을 신뢰할 수 없으면 `rule_available=false`, `agreement=null`, `conflict=false`, `comparison="unavailable"`이며 모델 불일치로 보지 않는다 |
| `alerts` | array | `{code, label, severity}` 목록 |
| `pending_inference` | object | 좌우 패킷 비동기 수신 대기 중일 때만 존재: `{pending:true, waiting_for:"left|right", arrived_side, interval_t0_ms, common_t0_ms, first_packet_received_at_ms, allowed_wait_ms, deadline_ms, remaining_wait_ms, timed_out, reason:"awaiting_peer_packet"}`. 대기 중에는 새 예측을 만들지 않으며 허용 대기(환경변수 `WALKCARE_REALTIME_PEER_WAIT_MS`, 기본 2000ms) 초과 시 `display.state="insufficient"`, `display.hold_reason="peer_packet_timeout"`, `quality="insufficient"` |
| `previous_prediction` | object | 좌우 패킷 대기 중일 때만 존재하는 직전 정상 예측 보존본: `{label, label_ko, model, model_label, model_version, probabilities, inference_ms, window_start_ms, window_end_ms, last_measurement_ms, last_inference_at, ml}`. 현재 `ml`은 보류 상태여도 이전 정상 결과를 마지막 측정 시각과 함께 별도 보존한다 |
| `display` | object | 화면 표시 결론: `{state, label, hold_reason, model, model_label, model_version, label_ko, probabilities, inference_ms}` |

**모델 결과 공통 구조** (`ml`, `ml_models[key]`):

| 필드 | 타입 | 의미 |
|---|---|---|
| `model` | string | 모델 키 |
| `model_label` | string | 표시명 |
| `model_version` | string\|null | 모델 버전(예: `simul-cnn-lstm-v1.0.0`) |
| `status` | string | `connected`, `not_connected`, `error`, `not_loaded` 등 |
| `enabled` | bool | 사용 가능 여부 |
| `used` | bool | 이번 결과에 실제 사용되었는지 |
| `prediction_status` | string | `predicted`, `hold`, `not_run` |
| `hold_reason` | string\|null | 보류 사유 코드(`low_confidence`, `connection_not_connected`, `measurement_stopped`, `wear_not_confirmed`, `wear_not_worn`, `calibration_required`, `sensor_missing`, `insufficient_window`, `sensor_sync_mismatch`, `model_disagreement`, `model_rule_conflict`, `unit_mismatch`, `feature_contract_mismatch`, `model_not_connected`) |
| `label` | string\|null | `walking` 또는 `standing` (보류 시 null) |
| `label_ko` | string\|null | `걷기`/`서 있기` |
| `probabilities` | object\|null | `{walking: float, standing: float}` (0~1, 보류·미연결 시 null 가능) |
| `inference_ms` | number\|null | 이 모델 추론 시간(ms) |
| `note` | string | 상태/보류 설명 |
| `contract_version` | string | `imu-v1`, `imu-features-v1`, `dl-imu-v1` 등 |
| `feature_sample_count` | int\|null | IMU 특징 추출 샘플 수(해당 모델) |

`display.state` 값: `walking`(현재 걷고 있어요), `standing`(현재 서 있어요), `checking`(움직임 확인 중), `preparing`(측정 준비 중), `disconnected`(슬리퍼 연결 끊김), `measurement_stopped`, `not_worn`, `wear_unconfirmed`, `calibration_required`, `insufficient`, `hold`(판정 보류), `model_not_connected`. `display.label`을 그대로 화면에 표시하면 된다.

#### 보정

`calibration` object:

| 필드 | 타입 | 의미 |
|---|---|---|
| `required` | bool | 실기기(`arduino_realtime`)만 true. 시뮬레이터/공개 재생은 false |
| `status` | string | `uncalibrated`, `partial`, `calibrated`, `simulation` |
| `label` | string | 표시 라벨. 테스트/시뮬레이터는 “실측 보정 아님”을 명시 |
| `sides` | object | `{left/right/both: {status, data, updated_at}}` |
| `note` | string | 추가 설명 |
| `adc_calibration` | object | ADC 보정 누락/동일 기준값 감지 시 `{required:true, calibrated:false, reason}`. 이 경우 `status`는 calibrated가 아니며 `quality=insufficient` |

#### 보행 특징 `gait_features` (4채널 압력 기반)

| 필드 | 타입 | 단위 | 의미 |
|---|---|---|---|
| `pressure_available` | bool | - | 압력 사용 가능 여부 |
| `steps` | object | 걸음 수 | `{left,right,total}` (공개 재생 null) |
| `contact_time_ms` | object | ms | `{left:{mean_ms,std_ms,last_ms,count}, right:{...}}` — 검출된 걸음의 접지 시작~해제 시간 |
| `step_interval_ms` | object | ms | `{left:{mean_ms,std_ms,variability_ms,cv,last_ms,count}, right:{...}}` — **같은 발**의 연속 걸음 시작 간격. `cv`는 표준편차/평균(무차원) |
| `same_foot_contact_interval_ms` | object | ms | `step_interval_ms`와 동일한 같은 발 연속 접촉 간격의 명시적 별칭 |
| `alternating_step_interval_ms` | object | ms | `{mean_ms,std_ms,variability_ms,cv,last_ms,count}` — **양발이 번갈아** 접촉한 걸음 간격(같은 발 간격과 구분) |
| `heel_to_ball_ms` | object | ms | `{left:{mean_ms,std_ms,last_ms,count}, right:{...}}` — 접지 중 뒤꿈치≥0.6에서 발볼≥0.6까지 하중 이동 시간 |
| `contact_time_asymmetry_ms` | number\|null | ms | 좌우 평균 접지 시간 차이 절댓값 |
| `contact_time_asymmetry_pct` | number\|null | % | `|L-R| / max(L,R) × 100` |
| `stationary_seconds` | number\|null | 초 | 정지 누적 지속 시간 |
| `activity_by_minute` | array | - | `[{minute_start_ms, steps_total, stationary_seconds, valid_seconds, insufficient_seconds}]` 시간대별 활동량 |
| `note` | string | - | 임계값이 합성·검증용이며 실제 FSR 보정 후 조정 필요 안내 |

값이 계산 불가하면 `null`, 이벤트가 없으면 `count=0`과 `mean_ms=null`이다. 공개 재생은 `pressure_available=false`, `steps` null, 빈 배열이다.

#### 압력센서 원시값·포화 상태 `pressure_sensors`

`pressure_mode="adc"` 입력에 대해 4개 센서(좌/우 × heel/ball)를 각각 독립적으로 추적한다. `normalized` 입력이나 공개 재생은 `mode="normalized"`/`"unavailable"`로 표시하며 ADC 포화 판정을 하지 않는다.

| 필드 | 타입 | 의미 |
|---|---|---|
| `mode` | string | `adc`, `mixed`, `normalized`, `unavailable` |
| `total_samples`, `adc_samples` | int | 처리한 발별 압력 샘플 수 / ADC 원시값 샘플 수 |
| `sensors.{left|right}.{heel|ball}` | object | 센서별 상태(아래 표) |
| `foot_timing_reliable` | object | `{left: bool, right: bool}` — 해당 발의 두 센서 중 하나라도 장시간/반복 포화로 접촉·해제 시점을 신뢰할 수 없으면 false |
| `overall_reliability` | string | `reliable`, `partial_saturation_uncertain`, `not_applicable` |
| `demo_thresholds` | object | 시연·검증용 잠정 기준 `{saturation_long_ms, recent_window_ms, saturation_ratio_watch, saturation_ratio_min_samples, recovery_normal_ms, recovery_release_intensity}` |
| `config` | object | 실제 적용된 포화·복구 설정과 `basis:"demo_unvalidated"` 표시(환경변수로 변경 가능) |
| `note` | string | ADC 레일 감지와 물리적 포화·kgf 추정 구분, 복구 기준이 실측 전 시연용임을 명시 |

센서별 필드:

| 필드 | 타입 | 단위/의미 |
|---|---|---|
| `raw_adc` | int\|null | 마지막 ADC 원시값(0~4095). 0·4095 자체는 유효 입력 |
| `relative_contact_intensity` | number\|null | 보정 후 상대 접촉 강도(0~1, 4095 상한 등은 클리핑 가능). kgf 환산 아님 |
| `adc_min`, `adc_max` | number\|null | 관측된 ADC 원시값 최소/최대 |
| `upper_limit_reached`, `lower_limit_reached` | bool | ADC 4095/0 레일에 한 번이라도 도달했는지(방향과 무관하게 각각 기록) |
| `upper_limit_count`, `lower_limit_count` | int | 레일 도달 샘플 수 |
| `saturation_direction` | string | 보정값 기준 `increasing`(worn>unloaded), `decreasing`(worn<unloaded), `unknown`(기준 누락/동일). `increasing`이면 4095, `decreasing`이면 0을 포화 의심 방향으로 판단 |
| `saturation_count` | int | 포화 의심 방향 레일에 도달한 샘플 수 |
| `saturation_ratio` | number\|null | `saturation_count / raw_sample_count` (방향 미확정/원시값 없음이면 null) |
| `current_saturation_duration_ms` | ms | **현재** 연속 포화 의심 지속 시간(정상 샘플이 오면 0) |
| `recent_window_ms`, `recent_sample_count` | ms, int | 최근 포화 비율 계산 구간(기본 10000ms)과 그 안의 샘플 수 |
| `recent_saturation_ratio` (`saturation_ratio`) | number\|null | 최근 구간의 포화 샘플 비율. 현재 센서 상태 판단에 사용 |
| `cumulative_saturation_count` (`saturation_count`) | int | 세션 전체 누적 포화 샘플 수(이력) |
| `cumulative_saturation_ratio` | number\|null | 세션 전체 누적 포화 샘플/원시 샘플 비율(이력, 현재 신뢰도에 재사용하지 않음) |
| `max_saturation_duration_ms` (`session_max_saturation_duration_ms`) | ms | 세션 전체 최대 연속 포화 지속 시간(이력) |
| `normal_recovery_ms` | ms | 마지막 포화 이후 연속 정상 관측 시간 |
| `release_after_saturation` | bool | 마지막 포화 이후 접촉 해제(상대 강도 ≤ `recovery_release_intensity`) 확인 여부 |
| `recovered_after_saturation` | bool | 복구 기준(충분한 정상 관측+접촉 해제)을 충족해 정상 복구됐는지 |
| `recovery_state` | string | `not_required`, `recovering`, `recovered`, `unavailable` |
| `recovered_at_ms` | number\|null | 복구 기준 충족 시각(epoch ms) |
| `saturation_quality` | string | `normal`, `brief_saturation`(단발/짧음, 고장 단정 아님), `saturation_suspected`(현재 장시간/반복 포화 또는 복구 확인 중), `recovered`(과거 이력 유지+현재 정상 복구), `direction_unknown`, `normalized_input`, `unconfirmed`, `unavailable` |
| `contact_timing_reliable` | bool | `saturation_suspected`이면 false. 이 경우 압력 기반 규칙·보행 지표는 판정 보류. `recovered`이면 true로 복귀 |
| `raw_sample_count` | int | 원시 ADC 샘플 수 |
| `raw_stats` | object | `{overall, unloaded, light, loaded, walking}` 각각 `{count,min,max,mean,std,p01,p05,p25,p50,p75,p95,p99}`. ADC 분포 확인용(근사 백분위). `unloaded≤0.05`, `light≤0.30`, `loaded>0.30`; `walking`은 걸음이 검출된 유효 창의 샘플 |

- ADC 입력 검증: `pressure_mode="adc"`의 행 인덱스 1·2는 **0 이상 4095 이하**여야 하며 0과 4095는 유효하다. 범위 밖(음수, 4096 이상, 비유한값)은 `400 invalid_sensor_packet`으로 거절한다.
- 장시간/반복 포화(`saturation_suspected`)로 `foot_timing_reliable`이 false가 되면 해당 발의 걸음 수·접지 시간·같은 발 간격·뒤꿈치→발볼 시간과 교차 지표(비대칭·양발 번갈아 간격)를 `null`로 보류하고 `rule_available=false`, `quality="insufficient"`, `model_rule.comparison="unavailable"`로 표시한다. **IMU 12채널 CNN-LSTM 추론은 압력과 독립적으로 계속 수행**하며, 규칙 비교 불가는 모델 불일치로 처리하지 않는다.
- `4095` 한 번 또는 짧은 포화는 `brief_saturation`이며 센서 고장이나 규칙 중단으로 처리하지 않는다. ADC 상한 도달은 센서 자체의 물리적 포화·체중·kgf를 의미하지 않는다.
- **포화 후 정상 복구**: 세션 누적 최대 포화 시간·누적 비율은 이력으로만 보존하고, 현재 신뢰도는 `current_saturation_duration_ms`·`recent_saturation_ratio`·복구 상태로 판단한다. 현재 포화가 장시간/반복 기준을 넘으면 `saturation_suspected`로 전환하고, 이후 정상 샘플이 `recovery_normal_ms` 이상 연속이고 접촉 해제(`release_after_saturation`)가 확인되면 `recovery_state="recovered"`, `recovered_after_saturation=true`, `saturation_quality="recovered"`, `contact_timing_reliable=true`로 복귀한다. 복구 전까지의 창은 측정 불충분으로 처리해 걸음·접지·간격 지표를 새로 집계하지 않으며, 포화 구간에서 놓친 걸음을 임의로 복원하지 않는다. 복구 후에는 새로운 접촉/걸음부터 다시 집계한다.
- 복구 기준은 환경변수 `WALKCARE_PRESSURE_RECOVERY_NORMAL_MS`(기본 3000ms), `WALKCARE_PRESSURE_RECOVERY_RELEASE_INTENSITY`(기본 0.30), `WALKCARE_PRESSURE_RECENT_WINDOW_MS`(기본 10000ms), `WALKCARE_PRESSURE_SATURATION_LONG_MS`(기본 1000ms), `WALKCARE_PRESSURE_SATURATION_RATIO_WATCH`(기본 0.10) 등으로 조정 가능하며 기본값은 `demo_unvalidated` 시연용이다.
- 포화·복구 중인 1초 창은 분별·시간별·일별 집계에서 `insufficient`로 분리되어 `valid_seconds`·걸음 수·보행 특징에 포함되지 않는다. 정상 구간은 보존되며, 실시간 스냅샷과 일별 집계는 동일한 신뢰도 상태를 사용한다. 전체 포화일은 `valid_seconds=0`으로 일별 판정에서 제외된다.

#### 이력

`activity_history` array(최근 최대 30건): `{at, activity_state, activity_label, rule_available, rule_state, model, model_label, model_version, prediction_status, model_label_ko, hold_reason, probabilities, signature}`. 화면에는 최근 8건 정도 표시하면 된다.

### 4.2 `/api/realtime`의 가상 낙상 이벤트 `fall_event`

기존 실시간 센서 스냅샷과 별개로, 진행/보관 중인 가상 낙상 시연 이벤트가 있으면 응답에 `fall_event`가 추가된다. 없으면 `null`(단, `/api/fall-events/current`는 정상 상태 객체 반환).

- 복지사: `participants[]` 각 항목에 `fall_event`.
- 어르신: 응답 루트에 `fall_event`(본인 것만).
- 보호자: 응답 루트에 `fall_event`(활성 공유 대상만; 공유 철회 시 기존처럼 403).
- `fall_event`는 `event_id`, `source:"simulated_fall"`, `demo_only:true`, `status`, `status_label`, `occurred_at`, `remaining_response_seconds`, `handoff_reason`, `acknowledged_at`, `timer_config` 등을 포함하며, `history`는 실시간 응답에서는 생략된다. 자세한 필드는 11절.

### 4.3 역할별 응답 예시

복지사(`sw_kim`):

```json
{
  "role": "social_worker",
  "generated_at": "2026-12-18T15:12:50+00:00",
  "participants": [
    {
      "participant_id": "B",
      "display_name": "가상 참여자 B",
      "realtime": {"session_id": "replay-7-...", "display": {"state": "walking", "label": "현재 걷고 있어요"}},
      "daily": {
        "today": {"steps": 4000, "m": 3400, "decrease_rate_pct": 12.5, "activity_status": "...", "activity_signal": false, "collection_state": "valid", "device_check": false, "missing_streak": 0, "reason": "...", "next_action": "..."},
        "case": null,
        "guardian_response": null
      },
      "demo": {"label": "가상 시연 · 30일차 마감", "...": "..."}
    }
  ],
  "ai": {"enabled": false, "calls": 0, "note": "앱 LLM 기본 꺼짐 — 호출 0회"}
}
```

어르신(`elder_b`): `{"role":"elder","generated_at":ISO,"participant_id":"B","realtime":Snapshot|null}`.

보호자(`guardian_b`): `{"role":"guardian","generated_at":ISO,"participant":{"id":"B","display_name":"...","sharing_active":true},"realtime":Snapshot|null,"case":CaseSummary|null,"my_response":GuardianResponse|null,"actual_push":false}`.
공유가 없거나 철회·만료·이전 링크면 403. 보호자에게 상담 원문·내부 근거·타인 응답은 제공하지 않는다.

## 5. SIMUL 공개 데이터 재생 API (복지사 전용)

`GET /api/replay/catalog` → `{participants:[{participant_id:int, files:[str]}], source_label:"SIMUL 공개 데이터 (IMU 전용, 압력 없음)"}`. 원본 데이터가 없으면 `participants:[]`와 `note`.

`GET /api/replay/status` 및 start/pause/resume/stop 응답은 재생 상태 객체:

```json
{
  "state": "running|paused|stopped|finished|error|idle",
  "session_id": "replay-7-...",
  "participant_id": "B",
  "simul_participant_id": 7,
  "file": "awindaRecording_....csv",
  "speed": 4.0,
  "tick": 3,
  "total_ticks": 100,
  "current_time_sec": 3.0,
  "evaluation_label": "walking",
  "started_at": ISO,
  "ended_at": ISO|null,
  "last_error": null,
  "evaluation_note": "정답 라벨은 모델 입력에 사용하지 않고 재생 평가용으로만 표시"
}
```

- `POST /api/replay/start` 요청: `{participant_id:"B", simul_participant_id:7, file:"awindaRecording_....csv", speed:4}`. `speed`는 0.5~4.0으로 클램프된다. 파일명은 카탈로그에 있는 basename만 허용.
- pause/resume/stop 요청 본문은 `{}`(또는 생략)이며 200으로 갱신된 status를 반환한다.
- 재생 세션은 `source=simul_public_replay`, `data_kind=public_replay_imu`, `pressure_available=false`, `rule_available=false`로 표시되며 실제 아두이노/시뮬레이터 데이터와 섞지 않는다.
- 오류: `400 invalid_replay`, `403 forbidden`(복지사 외), `404` 라우트 없음.

## 6. 센서 장치 API (`X-Device-Token` 필요)

### POST `/api/sensor/sessions`

요청:

```json
{
  "session_id": "ard-B-20261218-01",
  "participant_id": "B",
  "device_pair_id": "ESP32C3-PAIR-B",
  "source": "arduino_realtime",
  "wear_state": "worn",
  "measurement_active": true,
  "closed": false
}
```

- `source`는 `sensor_simulator` 또는 `arduino_realtime`. `replay_source`/`replay_file`/`replay_participant_id`는 서버 내부 재생 컨트롤러가 사용한다.
- 응답 `{ok:true, session_id, snapshot:Snapshot}`.
- 오류: `400 invalid_session/invalid_source`, `401 device_auth_failed`, `409 session_mismatch/participation_withdrawn/device_pair_mismatch`, `503 device_token_unconfigured`.

### POST `/api/sensor/packets`

v1 패킷 한 개 = 한쪽 발의 1초(50Hz 50행). 전체 규격·예시·단위는 `ARDUINO_INTEGRATION.md` 5~7절이 기준이다. 핵심 필드:

| 필드 | 타입 | 의미 |
|---|---|---|
| `format_version` | string | 반드시 `"v1"` |
| `session_id` | string | 등록된 세션 ID |
| `device_pair_id` | string\|null | 세션 기기 쌍과 같아야 함 |
| `side` | string | `left` 또는 `right` |
| `device_id` | string | 보드 식별자 |
| `boot_id` | string | 보드 부팅마다 새 값 |
| `seq` | int ≥0 | 보드·부팅별 1초 패킷 순번 |
| `t0_ms` | number | 1초 창 시작 Unix epoch ms |
| `rows` | array | 50행 권장(11칸/행). `[rel_ms, heel, ball, null, null, ax, ay, az, gx, gy, gz]` |
| `imu_units` | string | 선택, 기본 `common`: `common`(m/s²·rad/s), `mpu6050_raw`(g·deg/s), `mpu6050_lsb`(MPU-6050 레지스터 정수) |
| `imu_calibrated` | bool | 선택, 기본 false. true면 펌웨어 보정 완료로 간주해 서버 보정 미적용 |
| `mpu6050_accel_range_g` | int | `mpu6050_lsb`일 때 필수: 2/4/8/16 |
| `mpu6050_gyro_range_dps` | int | `mpu6050_lsb`일 때 필수: 250/500/1000/2000 |
| `pressure_mode` | string | 선택, 기본 `normalized`: `normalized`(0~1, 재변환 없음) 또는 `adc`(FSR402 12bit ADC 카운트, 0~4095만 유효) |

행 단위: `rel_ms` ms(0,20,…,980), `heel`/`ball` 압력(0~1 또는 ADC 카운트), `ax/ay/az` m/s²(중력 포함) 또는 g/정수, `gx/gy/gz` rad/s 또는 deg/s/정수. 행 3·4는 null.

응답:

```json
{
  "accepted": true,
  "duplicate": false,
  "conflict": false,
  "conflict_key": null,
  "packet": {"side":"left","device_id":"esp32c3-left-01","boot_id":"...","seq":0,"t0_ms":1797600000000,"row_count":50},
  "snapshot": {"...": "Snapshot"},
  "server_received_at_ms": 1797600000123,
  "server_processing_ms": 6.2
}
```

- 같은 중복 키 `(session_id, side, device_id, boot_id, seq)` + 같은 내용: `accepted:false, duplicate:true`로 한 번만 저장·집계.
- 같은 키 + 다른 내용: `conflict:true`, 기존 패킷 유지, `conflict_count` 증가, 품질 insufficient.
- `server_received_at_ms`는 서버 수신 시점의 Unix epoch ms, `server_processing_ms`는 해당 요청 처리 시간(ms). 프론트엔드 지연 측정에 사용할 수 있다.
- 오류: `400 invalid_sensor_packet`(행 11칸·null·ADC 0~4095 범위 등), `404 session_not_found`, `409 participation_withdrawn`, `401/503`.

### POST `/api/sensor/calibrations`

요청 예시와 필드:

```json
{
  "device_pair_id": "ESP32C3-PAIR-B",
  "side": "both",
  "status": "calibrated",
  "gyro_bias_rad_s": [0.0, 0.0, 0.0],
  "accel_offset_m_s2": [0.0, 0.0, 0.0],
  "accel_scale": [1.0, 1.0, 1.0],
  "gravity_m_s2": 9.80665,
  "sample_rate_hz": 50.0,
  "axis_orientation": "left/right mounting verified",
  "pressure_heel_unloaded": 0.0,
  "pressure_ball_unloaded": 0.0,
  "pressure_heel_worn": 1.0,
  "pressure_ball_worn": 1.0,
  "adc_heel_unloaded": 0,
  "adc_heel_worn": 0,
  "adc_ball_unloaded": 0,
  "adc_ball_worn": 0,
  "saturation_accel": false,
  "saturation_gyro": false
}
```

- `side`: `left|right|both`; `status`: `uncalibrated|partial|calibrated`.
- `gyro_bias_rad_s` rad/s, `accel_offset_m_s2` m/s², `accel_scale` 배율, `gravity_m_s2` m/s², `sample_rate_hz` Hz.
- 압력: `pressure_*_unloaded/worn` 0~1 목표값, `adc_*_unloaded/worn` ADC 카운트. ADC 무부하·착용 값이 없거나 같으면 압력 패킷은 보정 미완료/측정 불충분으로 처리된다.
- `calibrated` 필수 필드는 위 예시 중 `adc_*`를 제외한 보정 필드 전체(단, 실제 `pressure_mode=adc` 운용에는 ADC 값 필요).
- 응답 `{ok:true, device_pair_id, side, status, saved_at}`. 보정 저장 후 해당 기기 쌍의 기존 세션은 재평가된다.
- 오류: `400 invalid_calibration`(상세 errors 배열), `404 device_pair_not_found`, `409 participation_withdrawn`, `401/503`.

## 7. 대시보드·상담 건 API

### GET `/api/dashboard?through_date=YYYY-MM-DD`

복지사 전용. 응답 `{demo, account, participants[], notifications[], score_rubric}`.

- `demo`: `{label, start_date, deadline_date, through_date, source, note}`
- `participants[]`: A/B/C별 `{participant, demo, baseline, today, recent_days, timeline, last_observation_date, last_valid_observation_date, case, cases, guardian_response, guardian_responses, consultation, welfare_evidence, evaluation}`.
- `today`: `{date, day_index, steps, m, decrease_rate_pct, z, d, s, z_streak, d_streak, observation_quality, collection_state, activity_status, activity_signal, signal_rules, signal_type, device_check, missing_streak, reason, next_action}`. `steps` 단위 걸음/일, `m` 28일 기준선(걸음), `decrease_rate_pct` %, `z/d/s` 통계량.
- `notifications[]`: 인앱 알림 레코드.
- `score_rubric`: `{weights:{activity:40, stability:20, welfare_gap:30, environment:10}, total:null, total_display, items[], missing[], note}` — 근거 없는 항목은 0점 처리하지 않고 합산 보류.
- `403` 복지사 외.

### GET `/api/cases/{case_id}?through_date=YYYY-MM-DD`

역할별로 반환 범위가 다르다.

- 복지사: `mode:"social_worker"`, `{demo, case(CaseSummary+내부 필드), participant, baseline, today, recent_days, timeline, last_observation_date, last_valid_observation_date, evidence[], transitions[], audit[], guardian_response, guardian_responses[], consultation, welfare_evidence[], share{active,guardian_account_id,share_token}, score_rubric, allowed_actions[], ai}`.
- 어르신: `mode:"elder"`로 제한된 `{demo, participant, case, today, guardian_responses:[], own_responses[], share_active}`. 상담 원문·복지사 내부 근거 제외.
- 보호자: `mode:"guardian"`로 제한된 동일 구조 + `guardian_responses[]`, 상담 원문 제외.
- `allowed_actions`: `confirm_guardian_response`, `save_consultation`, `plan_recontact`, `edit_consultation`, `simulate_sharing_events`, `simulate_guardian_unavailable`, `simulate_virtual_high_risk` 중 현재 가능한 것.
- `403` 담당/본인/공유 권한 없음, `404` 상담 건 없음.

`CaseSummary`: `{id, participant_id, cause(activity_decline|device_missing), cause_label, status, status_label, is_open, trigger_date, review_required, review_reason, active_evidence_count, opened_at, updated_at, recontact_planned_at}`.
`status`: `guardian_pending`, `guardian_responded`, `social_worker_confirmed`, `consult_saved`, `recontact_planned`, `participation_withdrawn`.

### POST `/api/cases/{case_id}/confirm`

복지사. 요청 `{"note":"보호자 응답 확인"}`. 응답 `{accepted, changed, duplicate, from_status?, case_status}`. 보호자 응답 전이면 `409 guardian_response_required`; 이미 진행됐으면 `duplicate:true`.

### POST `/api/cases/{case_id}/consultation`

복지사. 요청:

```json
{
  "consultation_text": "상담 내용",
  "desired_support": "가정 식사 지원",
  "recontact_date": "2026-12-22",
  "service_usage_status": "unknown"
}
```

- `consultation_text` 필수 비공백 문자열, `desired_support` 문자열, `recontact_date` `YYYY-MM-DD` 또는 null/빈 값, `service_usage_status`: `unknown|currently_using|not_using`.
- 응답 `{accepted, changed, duplicate, consultation, case_status}`. `consultation`: `{id, case_id, author_account_id, consultation_text, desired_support, recontact_date, service_usage_status, service_usage_label, recommendation_json, created_at, updated_at, version, history[]}`.
- 동일 내용 재저장은 `duplicate:true, changed:false`; 내용 변경 시 version 증가·이력 보존.
- 오류: `400 invalid_consultation`, `403`, `409 participation_withdrawn/not_ready_for_consultation`.

### POST `/api/cases/{case_id}/recontact`

복지사. 요청 `{"recontact_date":"YYYY-MM-DD"}`. 상담 저장 후 가능. 응답 `{accepted, changed, duplicate, case_status, recontact_date, consultation}`. 오류 `409 consultation_required/participation_withdrawn`.

### POST `/api/cases/{case_id}/events`

복지사 시연 이벤트. 요청 `{"event_type":"...", "detail":{...}}`. 허용 `event_type`: `guardian_unavailable`, `sharing_declined`, `sharing_expired`, `sharing_revoked`, `elder_help_request`, `virtual_high_risk`. 응답 `{accepted, reason, event_type, label, state_changed, handoff, case_status, sharing_active?}`. 인계가 이미 복지사 단계면 `state_changed:false`(중복 방지).

### POST `/api/cases/{case_id}/guardian-response`

보호자. 요청 `{"response_type":"request_review|ok|decline_sharing", "message":"...", "share_token":"선택"}` (공유 토큰은 `X-Share-Token` 헤더 또는 query로도 가능). 응답 `{accepted, duplicate, state_changed, case_status, ...}`. 동일 응답 재전송은 `duplicate:true`, 다른 응답은 `409 response_already_recorded`; 이미 복지사 단계면 `409 late_response_ignored`.

### POST `/api/cases/{case_id}/welfare-evidence`

복지사. 요청 `{"lookup_id":"...", "card_keys":["DEMO-SVC-001"]}`(`card_keys` 생략 시 조회 결과 전체 카드). 응답 `{"accepted":true, "case_id":"...", "lookup_id":"...", "attached":[{"id", "evidence_key", "kind", "service_id", "org_id", "created", "snapshot"}], "ai_summary":{"enabled":false,"used":false,"calls":0}}`. 조회 결과 없음 404 `lookup_not_found`, 카드 없음 400 `no_evidence_cards`.

## 8. 복지정보·알림·철회·관측

### GET `/api/welfare/search`

복지사 전용. Query `region`(기본 `서울 중구`), `keyword`(기본 `식사 지원`), `scenario`(기본 `normal`), `dataset`(기본 `auto`; `auto|real`). 응답:

`{lookup_id, query{region,keyword,scenario,dataset}, dataset, dataset_label, approved_real_data, real_data_note, cached, upstream_calls, fetched_at, steps[], services[], institutions[], cards[], missing[], ai_summary{enabled,used,calls,status,text,reason}, ai_public_payload, safety_note, notice}`.

`cards[]`: `{card_key, kind(service|institution), service_id, org_id, title, summary, support_basis, source_type, source_label, original_link, original_link_label, collected_at, eligibility, eligibility_label, application, application_label, contact, contact_label, days, delivery_available, delivery_label, questions[], is_virtual, source_note, ...}`. 현재 승인 실데이터가 없어 DEMO- 가상 자료만 반환하며 `upstream_calls=0`, 앱 LLM 호출 0회다. `dataset=real`은 실데이터 없음으로 확인 필요 항목만 반환한다.

### GET `/api/notifications`

로그인 사용자. 응답 `{"notifications":[Notification...]}`. `Notification`: `{id, account_id, case_id, kind, message, dedupe_key, created_at, read_at}`. 보호자는 활성 공유 대상이 없으면 403.

### POST `/api/participants/{participant_id}/withdraw`

어르신 본인 또는 담당 복지사 대행. 요청 `{"reason":"..."}`. 응답 `{withdrawn:true, duplicate:bool, participant_id, withdrawn_at, cases_changed[]}`. 철회 시 참여·공유 동의 해제, 보호자 링크 비활성화, 열린 상담 종료, 알림 읽음 처리. 중복 철회는 `duplicate:true`.

### POST `/api/elder/respond`

어르신 본인. 요청 `{"response_type":"ok|need_help|help_request", "message":"..."}`. 응답 `{accepted, response_id, response_type, case_status, handoff, handoffs?}`. `help_request|need_help`는 담당 복지사에게 인계된다.

### POST `/api/elder/help-request`

어르신 본인. 요청 `{"message":"..."}`. 내부적으로 `elder_respond(...,"help_request")`와 동일 응답.

### GET `/api/elder/overview`

어르신 본인. 응답 `{mode:"elder", demo, account, participant, today, case, my_responses[], check_in_question, notifications[], ai}`. `today`는 대시보드의 today와 동일 구조.

### GET `/api/guardian/summary`

보호자. Query `participant_id`(선택), `share_token`(선택), `through_date`(선택). 응답 `{mode:"guardian", demo, account, participant{id,display_name,is_virtual,sharing_active,sharing_consent}, share_link{share_token,active,note}, summary{today_steps, baseline_m, decrease_rate_pct, collection_state, observation_quality, activity_status, activity_signal, device_check, reason, next_action, last_observation_date, guardian_check_in}, case, my_responses[], notifications[], actual_push:false, push_note}`. 공유 철회·만료·권한 없음 403.

### POST `/api/observations`

복지사 전용 일별 가상 관측 입력/정정. 요청 예:

```json
{
  "participant_id": "B",
  "device_pair_id": "DEMO-PAIR-B",
  "observation_scope": "daily_steps_kst_0000_2400",
  "source": "virtual_demo_30d",
  "date": "2026-12-18",
  "scheduled": true,
  "quality": "valid",
  "steps": 4000,
  "reason": "정정 사유(선택)",
  "through_date": "2026-12-18"
}
```

- `quality`: `valid|missing|insufficient|not_scheduled`. `valid`는 `steps` 0 이상 정수(0 유효), 그 외는 `steps:null`. `not_scheduled`는 `scheduled:false`와 함께.
- 응답은 `ingest_observation` 결과(`accepted`, `duplicate`, `changed`, `case` 갱신 등)이며 상세 규칙은 `CONTRACT.md` 관측 계약 참조. 오류 400/403/409.

## 9. 프론트엔드 연동 주의사항

- 실시간 화면은 1초마다 `GET /api/realtime`을 호출하고, 응답 전체를 재렌더하기보다 실시간 전용 영역만 갱신해 입력 중인 상담/응답 초안을 보존한다.
- `realtime`이 `null`이면 “세션 없음/측정 준비 중”으로 표시하고 가상 일별 데이터(`daily`)와 합산하지 않는다.
- `source`/`data_kind` 배지로 `virtual_demo_30d`, `sensor_simulator`, `arduino_realtime`, `simul_public_replay`를 구분한다. 공개 재생은 `pressure_available=false`, `rule_available=false`이므로 걸음·압력·모델 규칙 비교를 “미측정”으로 표시한다.
- 모델 결과는 `display`가 최종 UI 상태다. `ml_models`는 비교표용이며, 보류(`prediction_status:"hold"`)일 때 `label`·`probabilities`가 null일 수 있다. `display.label`과 `alerts`를 우선 표시한다.
- `measurement_active=false` 또는 연결 `offline/stale`이면 서버가 기존 예측 label/probabilities를 제거하므로, 화면에서도 이전 상태를 유지하지 말고 `display.state`/`label`을 그대로 반영한다.
- `calibration.status`가 `calibrated`가 아니면 실기기 추론은 보류된다. `simulation`은 실측 보정이 아니며 테스트 목적으로만 표시한다.
- 인증키, 세션 쿠키, 상담 원문을 로그·URL query에 남기지 않는다. 외부 LLM/공공 API 호출은 기본 0회다.
- 날짜/시간 표시는 서버 ISO 문자열을 브라우저 로컬 시간대로 변환해 표시하면 된다. `t0_ms`·`abs_ms`는 epoch ms, `rel_ms`는 창 내 상대 ms다.


## 10. 3단계 개인별 기준선·활동 변화 분석 API

### 10.1 공통 규칙

- 대상: `GET /api/participants/{participant_id}/{baseline|daily|trends|gait-stability|anomalies|observation-status}`
- 권한: 복지사는 담당 참여자만, 어르신은 본인만, 보호자는 활성 공유 연결 대상만(선택 `share_token`). 그 외 403. 존재하지 않는 참여자 404.
- Query 파라미터(모든 엔드포인트 공통):

| 파라미터 | 타입 | 기본값 | 의미 |
|---|---|---|---|
| `source` | string | `virtual_demo_30d` | 데이터 계열. `virtual_demo_30d`(기존 A/B/C 가상 일별), `sensor_simulator`(합성 실시간 집계), `arduino_realtime`(실측), `simul_public_replay`(공개 재생, 압력 없음). 서로 절대 합치지 않는다. |
| `device_pair_id` | string | 가상: `DEMO-PAIR-{participant}` | 시리즈의 기기 쌍. 센서 소스에서 생략하면 해당 참여자·출처·scope의 기기 쌍이 1개일 때만 자동 선택하고, 2개 이상이면 `400 device_pair_required`로 거부한다. |
| `observation_scope` | string | 가상: `daily_steps_kst_0000_2400` / 센서: `daily_sensor_kst_0000_2400` | 관측 범위 |
| `through_date` | `YYYY-MM-DD` | 가상: `2026-12-18` / 센서: 마지막 집계일(없으면 오늘 KST) | 판정 기준일(포함) |
| `start_date`, `end_date` | `YYYY-MM-DD` | 가용 범위 | 조회/평가 기간 제한 |
| `share_token` | string | 없음 | 보호자 공유 링크 토큰(선택, `X-Share-Token` 헤더도 가능) |

- 날짜 구분은 **한국 시간(KST, UTC+9)** 이다. 실시간 패킷의 1초 창 시작 epoch ms를 KST 날짜로 귀속하며, 자정 경계를 넘는 세션은 날짜별로 나뉜다.
- 응답 공통 `series` 객체:

```json
{
  "participant_id": "B",
  "source": "virtual_demo_30d",
  "data_kind": "virtual_demo_30d",
  "virtual_demo": true,
  "device_pair_id": "DEMO-PAIR-B",
  "observation_scope": "daily_steps_kst_0000_2400",
  "through_date": "2026-12-18",
  "start_date": "2026-11-19",
  "end_date": "2026-12-18",
  "generated_at": "2026-12-18T15:30:00+00:00"
}
```

- 결측 표현: 유효 관측의 실제 `0`은 `0`으로 반환한다. 관측 자체가 없거나 불충분하면 `steps=null`, `observation_quality="데이터 없음"` 또는 `"관측 불충분"`이며, `0`으로 채우지 않는다.
- 상태 표기: 기존 `activity_status`(형성 중·판정 보류·평소 범위·하락 관찰·안부 확인)를 유지하고, 결과 라벨 `result_status`를 함께 제공한다.
  - `기준선 형성 중`: 유효 기준일 5일 미만
  - `평소 범위`: 하락 신호 없음
  - `활동량 하락 관찰`: 기준선 동결 후 관찰 중(단발성)
  - `급격한 활동량 감소`: `rapid_drop`만 충족
  - `점진적인 활동량 감소`: `cumulative_decline`만 충족
  - `안부 확인 필요`: `rapid_drop`과 `cumulative_decline` 동시 충족 등 확인 신호
  - `데이터 부족`: 결측/관측 불충분 또는 판정 보류
  - `기기 확인 필요`: 달력상 연속 결측 2일 이상(활동 신호와 독립)
- `source=sensor_simulator|arduino_realtime`의 일별 기록은 같은 참여자·기기 쌍·출처·scope의 여러 측정 세션을 KST 날짜로 합산한다. 중복 전송 패킷은 세션 상태에서 제외되므로 일별 집계도 중복 집계하지 않는다.
- **일별 유효 기준**: 서버 환경변수 `WALKCARE_DAILY_MIN_VALID_SECONDS`, `WALKCARE_DAILY_MIN_OBSERVED_SPAN_SECONDS`, `WALKCARE_DAILY_MIN_COVERAGE_RATIO`, `WALKCARE_DAILY_OBSERVE_START_HOUR`, `WALKCARE_DAILY_OBSERVE_END_HOUR`로 설정한다. 기본값은 모두 미설정이며, 이 경우 실측 일별 기록은 `quality="insufficient"`, `daily_quality_reason_code="daily_validity_threshold_unconfigured"`, `steps=null`로 보류한다(짧은 측정을 하루치로 환산하지 않음). `simul_public_replay`는 압력·걸음 특징이 없어 항상 일별 판정에서 제외한다.
- 가상 A/B/C는 기존 30일 `observation_days`의 `virtual_demo_30d` 시리즈만 사용한다. `DEMO-PAIR-{id}` 고정 시리즈를 사용하므로 다른 실시간 기기 쌍 등록과 무관하게 유지된다.

### 10.2 GET `/api/participants/{id}/baseline`

개인별 현재 기준선·최신 판정·7/28일 추세·관측 상태를 반환한다.

```json
{
  "participant_id": "B",
  "role": "social_worker",
  "series": {"...": "공통 series"},
  "latest": {
    "date": "2026-12-18",
    "day_index": 30,
    "steps": 1550,
    "observation_quality": "유효",
    "activity_status": "안부 확인",
    "result_status": "안부 확인 필요",
    "decline_pattern": "mixed",
    "activity_signal": true,
    "signal_rules": ["rapid_drop", "cumulative_decline"],
    "m": 4000.0,
    "mad": 400.0,
    "sigma": 604.918,
    "decrease_rate_pct": 61.25,
    "z": -4.131,
    "d": 5.515,
    "s": 10.907,
    "z_streak": 2,
    "d_streak": 2,
    "baseline_days": 28,
    "reason": "...",
    "next_action": "안부 확인 질문 및 상담 검토"
  },
  "baseline_metrics": {
    "steps": {
      "metric": "steps", "label": "일일 걸음 수", "unit": "걸음/일", "kind": "activity", "direction": "higher_is_better",
      "status": "ready", "valid_observation_count": 28,
      "median": 4000.0, "mad": 400.0, "sigma": 604.918,
      "latest": 1550.0, "change_pct": -61.25, "decrease_rate_pct": 61.25, "modified_z": -4.131,
      "measurement_quality": "valid", "last_valid_date": "2026-12-17",
      "activity_baseline_m": 4000.0
    },
    "activity_time_sec": {"...": "값이 없으면 status=unconfirmed, latest=null"},
    "step_interval_cv": {"...": "동일 구조"},
    "contact_time_asymmetry_pct": {"...": "동일 구조"},
    "heel_to_ball_mean_ms": {"...": "동일 구조"}
  },
  "activity_by_hour_baseline": [
    {"hour": 0, "label": "00시", "unit": "걸음/시간", "status": "unconfirmed", "valid_observation_count": 0, "median": null, "mad": null, "sigma": null, "latest": null, "change_pct": null, "decrease_rate_pct": null, "modified_z": null}
  ],
  "metric_values": {"steps": {"label": "일일 걸음 수", "unit": "걸음/일", "values": [3400, 3600, "..."]}},
  "trends": {"7d": {"...": "10.4 참조"}, "28d": {"...": "10.4 참조"}},
  "observation_status": {"...": "10.7 참조"},
  "stability": {"...": "10.5 참조"},
  "activity_signals": ["2026-12-18"],
  "device_checks": []
}
```

`baseline_metrics` 지표 목록과 단위:

| 키 | 의미 | 단위 | 비고 |
|---|---|---|---|
| `steps` | 일일 걸음 수 | 걸음/일 | 기존 MAD/CUSUM 판정의 `x`, `m`과 함께 제공 |
| `activity_time_sec` | 일일 활동(유효 착용 관찰) 시간 | 초/일 | 센서 일별 `valid_seconds` |
| `stationary_time_sec` | 일일 정지 시간 | 초/일 | 센서 일별 `stationary_seconds` |
| `step_interval_mean_ms` | 평균 걸음 간격(양발 번갈아) | ms | `alternating_step_interval_ms.mean_ms` |
| `step_interval_cv` | 걸음 간격 변동계수(양발 번갈아) | 비율 | 표준편차/평균 |
| `same_foot_step_interval_mean_ms` | 같은 발 연속 접촉 간격 평균 | ms | 양발 번갈아 간격과 별도 |
| `same_foot_step_interval_cv` | 같은 발 연속 접촉 간격 변동계수 | 비율 | |
| `contact_time_left_mean_ms` | 왼발 평균 접지 시간 | ms | |
| `contact_time_right_mean_ms` | 오른발 평균 접지 시간 | ms | |
| `contact_time_asymmetry_pct` | 좌우 접지 시간 비대칭 | % | `|L-R| / max(L,R) × 100` |
| `heel_to_ball_mean_ms` | 뒤꿈치→발볼 하중 이동 시간 | ms | 양발 합산 평균 |
| `activity_by_hour` | 시간대별 활동량 | 걸음/시간 | `activity_by_hour_baseline` 24시간 배열 |

각 기준선 지표의 `status`: `ready`(유효 관측 5개 이상, 변동 있음), `forming`(5개 미만), `unconfirmed`(해당 지표 관측 없음), `no_current`(기준선은 있으나 현재 값 없음), `zero_spread`(MAD 또는 σ=0으로 판정 보류). `measurement_quality`는 현재 값의 품질(`valid`/`unconfirmed`)이다. 값이 없는 지표는 0으로 채우지 않는다.

### 10.3 GET `/api/participants/{id}/daily`

요청 예: `/api/participants/B/daily?source=arduino_realtime&device_pair_id=ARD-PAIR-B&start_date=2026-12-01&through_date=2026-12-18`.

응답 `{participant_id, role, series, days[], observation_status}`. `days[]`는 달력상 범위의 각 날짜를 포함하며 결측일도 `observation_quality="데이터 없음"`으로 반환한다.

`days[]` 항목:

| 필드 | 타입 | 의미 |
|---|---|---|
| `date` | `YYYY-MM-DD` | KST 날짜 |
| `day_index` | int | 시리즈 시작일부터 1일차 |
| `scheduled` | bool | 관측 예정 여부 |
| `observation_quality` | string | `유효`, `데이터 없음`, `관측 불충분`, `관측 예정 아님` |
| `result_status` | string | 10.1의 결과 상태 라벨 |
| `activity_status` | string | 기존 activity.py 상태 |
| `decline_pattern` | string\|null | `rapid_drop`, `cumulative_decline`, `mixed` |
| `steps` | int\|null | 유효 일별 걸음 수(0은 유효). 결측/불충분은 null |
| `metrics` | object | 해당 날짜의 지표 값(`null` 가능). `steps`, `activity_time_sec`, `stationary_time_sec`, `step_interval_mean_ms`, `step_interval_cv`, `same_foot_step_interval_mean_ms`, `same_foot_step_interval_cv`, `contact_time_left_mean_ms`, `contact_time_right_mean_ms`, `contact_time_asymmetry_pct`, `heel_to_ball_mean_ms`, `activity_by_hour` |
| `hourly_metrics` | object | `{"0".."23": 걸음수\|null}` |
| `gait_features` | object\|null | 센서 날짜의 4채널 보행 특징(가상 일별은 null) |
| `m`, `mad`, `sigma`, `decrease_rate_pct`, `z`, `d`, `s`, `z_streak`, `d_streak`, `baseline_days` | number\|null | 기존 활동 판정 계산값(반올림 전 값 기준) |
| `activity_signal`, `signal_rules`, `signal_type` | bool/array/string | 활동 확인 신호(기기 결측과 독립) |
| `device_check`, `device_check_new`, `missing_streak` | bool/int | 연속 결측 2일부터 기기 확인 |
| `reason`, `next_action` | string | 판정 사유/다음 행동 |
| `daily_quality`, `daily_quality_reason_code`, `daily_quality_reasons` | string/array\|null | 센서 일별 유효성 판정 결과. 예: `daily_validity_threshold_unconfigured`, `daily_observation_below_threshold`, `threshold_met` |
| `sessions`, `session_count` | array/int\|null | 해당 날짜에 합산된 센서 세션 ID 목록(센서 소스만) |

### 10.4 GET `/api/participants/{id}/trends`

응답 `{participant_id, role, series, trends:{7d,28d}, baseline_metrics, observation_status}`. `7d`/`28d` 각각:

| 필드 | 타입 | 의미 |
|---|---|---|
| `days` | int | 창 길이(7/28) |
| `start_date`, `end_date` | string | 최근 창의 시작·종료 날짜 |
| `calendar_days` | int | 실제 포함된 달력 일수 |
| `valid_days` | int | 유효 관측 일수 |
| `missing_days`, `insufficient_days` | int | 결측/관측 불충분 일수 |
| `total_steps`, `mean_steps_per_valid_day`, `median_steps` | number\|null | 유효일 걸음 합계·평균·중앙값 |
| `baseline_m` | number\|null | 최신 판정일의 기준선 중앙값 |
| `change_rate_pct` | number\|null | `100×(baseline_m−평균)/baseline_m` (평소 대비 감소율, baseline 0/없음이면 null) |
| `activity_signal_days`, `device_check_days` | int | 창 내 활동 신호/기기 확인 일수 |

### 10.5 GET `/api/participants/{id}/gait-stability`

응답 `{participant_id, role, series, stability, metrics, latest_daily_gait_features, observation_status, note}`.

`stability`:

```json
{
  "source_kind": "sensor_simulator",
  "threshold_basis": "demo_thresholds_unvalidated",
  "demo_thresholds": {"modified_z_abs": 2.0, "change_pct_abs": 25.0},
  "real_thresholds": {"modified_z_abs": null, "change_pct_abs": null},
  "thresholds_applied": {"modified_z_abs": 2.0, "change_pct_abs": 25.0},
  "note": "시연용 기준 ... 보행 지표만으로 질환·낙상 위험을 확정하지 않는다.",
  "metrics": {
    "step_interval_variability": {"metric": "step_interval_cv", "unit": "ratio", "status": "change_watch_demo", "current": 0.25, "median": 0.10, "mad": 0.01, "sigma": 0.01, "change_pct": 150.0, "modified_z": 20.0, "valid_observation_count": 28, "usual_range": {"lower_median_minus_2mad": 0.08, "upper_median_plus_2mad": 0.12}},
    "same_foot_interval_variability": {"...": "동일 구조"},
    "contact_time_asymmetry": {"...": "동일 구조"},
    "heel_to_ball_transfer_time": {"...": "동일 구조"},
    "left_contact_time": {"...": "동일 구조"},
    "right_contact_time": {"...": "동일 구조"}
  }
}
```

- `threshold_basis`: `demo_thresholds_unvalidated`(가상·합성 시연용), `real_thresholds_unconfirmed`(실측: 임계값 미확정, 값·변화량만 제공), `source_excluded`(공개 재생 등).
- `metrics.*.status`: `unconfirmed`, `forming`, `hold_zero_spread`, `value_only_threshold_unconfirmed`(실측), `change_watch_demo`, `within_usual_range_demo`. 실측 기준은 확정되지 않았으며 `thresholds_applied`는 null이다.
- `metrics`(최상위)는 보행·안정성 지표의 `baseline_metrics` 부분집합, `latest_daily_gait_features`는 최신 센서 일별 `gait_features`(가상 일별은 null)다.

### 10.6 GET `/api/participants/{id}/anomalies`

응답 `{participant_id, role, series, latest, signals[], device_events[], activity_signals[], device_checks[], transitions[], history[], observation_status, note}`.

- `latest`: 최신 일자의 `result_status`, `activity_status`, `decline_pattern`, `activity_signal`, `signal_rules`, `activity_signal_dates`, `device_check`, `device_check_new`, `missing_streak`, `observation_quality`, `reason`, `next_action`, `m`, `x`, `decrease_rate_pct`, `modified_z`, `cusum_s`, `z_streak`, `d_streak`, `metric_baselines`.
- `signals[]`: 활동 확인 신호가 난 날짜별 근거 `{date, result_status, decline_pattern, signal_rules[], activity_status, x, m, decrease_rate_pct, z, d, s, z_streak, d_streak, reason, next_action}`.
- `device_events[]`: 기기 확인 상태인 날짜 `{date, device_check, device_check_new, missing_streak, observation_quality, reason}`. 결측만으로 `signals[]`를 만들지 않는다.
- `activity_signals[]`, `device_checks[]`: 날짜 문자열 목록(기존 activity.py 결과).
- `history[]`: 최근 30일의 날짜별 요약(`steps`, `result_status`, `m`, `decrease_rate_pct`, `z`, `d`, `s`, `activity_signal`, `device_check` 등).

### 10.7 GET `/api/participants/{id}/observation-status`

응답 `{participant_id, role, series, observation_status, qualifying_source_note}`.

`observation_status`:

| 필드 | 타입 | 의미 |
|---|---|---|
| `latest_date` | string\|null | 최신 평가 날짜 |
| `latest_observation_quality` | string | `유효`, `데이터 없음`, `관측 불충분`, `관측 예정 아님` |
| `collection_state` | string | `valid`, `missing`, `insufficient`, `not_scheduled` |
| `latest_result_status` | string | 결과 상태 라벨 |
| `activity_status` | string\|null | 기존 activity 상태 |
| `device_check`, `device_check_new` | bool | 기기 확인 필요/신규 |
| `missing_streak` | int | 달력상 연속 결측 일수 |
| `last_observation_date`, `last_valid_observation_date` | string\|null | 마지막 관측일/유효 관측일 |
| `quality_counts` | object | `{valid, missing, insufficient, not_scheduled}` 일수 |
| `daily_quality`, `daily_quality_reason_code`, `daily_quality_reasons` | string/array\|null | 센서 일별 유효성 판정 |
| `daily_validity_config` | object\|null | 적용된 센서 일별 유효 기준 설정(가상은 null) |
| `device_status` | object\|null | 최신 센서 세션의 `session_id`, `source`, `connection_status`, `connection_label`, `wear_state`, `wear_label`, `measurement_active`, `last_packet_at`, `calibration`, `display` (가상 일별은 null) |
| `source_note` | string | 출처 주의 문구 |

- 센서 일별 기록은 `sensor_session_daily`에 세션·KST 날짜별로 저장되고, 조회 시 같은 참여자·기기 쌍·출처·scope의 세션들을 합산한다. 서버 재시작 후에도 유지된다.
- 기준선 판정은 동일한 유효 기준을 통과한 일별 기록에 대해서만 수행하며, 짧은 측정 세션을 24시간 활동량으로 환산하지 않는다.


### 10.8 압력 포화와 개인 기준선

- `realtime` 스냅샷의 `pressure_sensors`에서 4개 센서의 ADC 상한/하한 도달, 방향, 포화 의심 지속 시간·비율, 원시값 분포 통계를 확인할 수 있다. 포화는 실시간 일별 집계(`sensor_session_daily`)에도 원시값과 함께 누적되지만, 압력 포화나 ADC 보정 미완료 상태를 정상 압력으로 간주하지 않는다.
- 일별 보행 특징이 포화로 접촉·해제 시점을 신뢰할 수 없는 경우 해당 지표는 `null`로 유지되며 기준선 유효 관측 수에 포함하지 않는다. ADC 상한 도달만으로 체중·kgf·물리적 포화를 추정하지 않는다.


## 11. 가상 낙상 의심 시연 이벤트 API (source=simulated_fall, demo_only=true)

이 기능은 **가상 시연 전용**이다. 기존 CNN-LSTM(걷기/서 있기)은 낙상 분류 모델로 사용하지 않으며, 낙상 감지 확률·정확도·위험 점수를 생성하지 않는다. 실제 전화·문자·외부 푸시·119 신고를 실행하지 않고 내부 데모 계정·알림·이벤트 테이블(`fall_events`, `fall_event_history`)에서만 처리한다. 기존 활동량 감소·상담 건(`cases`, `consultations`)과 분리되어 있으며, 기본 대상은 가상 참여자 **A**다.

### 11.1 엔드포인트

| 기능 | 메서드/경로 | 인증/권한 |
|---|---|---|
| 가상 낙상 의심 발생 | POST `/api/fall-events` | 복지사(담당 참여자). body `{participant_id:"A"}` 기본 A |
| 현재 이벤트 상태 | GET `/api/fall-events/current?participant_id=A` | 복지사 담당/어르신 본인/보호자 활성 공유. `share_token` 선택 |
| 이벤트 단건 상태 | GET `/api/fall-events/{event_id}` | 동일 권한 |
| 처리 이력 조회 | GET `/api/fall-events/{event_id}/history` | 동일 권한 |
| 어르신 본인 응답 | POST `/api/fall-events/{event_id}/elder-response` | 어르신 본인. body `{response_type:"ok|need_help|help_request", message:"..."}` |
| 보호자 응답 | POST `/api/fall-events/{event_id}/guardian-response` | 요청받은 보호자. body `{response_type:"ok|request_review|need_help", message:"..."}`, `share_token` 선택 |
| 복지사 수동 인계 | POST `/api/fall-events/{event_id}/handoff` | 담당 복지사. body `{reason:"..."}` 선택 |
| 담당자 접수 | POST `/api/fall-events/{event_id}/acknowledge` | 담당 복지사. body `{}` |
| 처리 완료 | POST `/api/fall-events/{event_id}/complete` | 담당 복지사. body `{}` |
| 시연 종료·다음 준비 | POST `/api/fall-events/reset` | 담당 복지사. body `{participant_id:"A"}` 선택(기본 A) |

- 모든 응답은 200 JSON. `400` 잘못된 응답/유형, `401` 로그인 필요, `403` 담당/본인/보호자 권한 없음, `404 fall_event_not_found`, `409` 상태 충돌(늦은 응답·중복 다른 응답·참여 철회 등), `503` 서버 토큰 미설정(센서 API만).
- **동시성**: 어르신·보호자·복지사가 같은 시각에 `/api/realtime`을 동시에 조회해 타이머가 만료되어도, 서버는 이벤트별 쓰기 트랜잭션(`BEGIN IMMEDIATE`)과 조건부 상태 변경으로 상태 전이·이력·내부 알림을 원자적으로 1회만 처리한다. 같은 전이가 중복 저장되지 않으며, 본인 응답과 타이머 만료가 동시에 발생하면 먼저 처리된 한쪽 결과만 남고 다른 요청은 409로 응답한다.
- 중복 트리거: 활성/보관 이벤트가 있으면 새 ID를 만들지 않고 기존 이벤트를 `accepted:false, duplicate:true`로 반환한다. 다음 시연은 `reset` 후 새 이벤트 ID를 발급받는다.
- 중복 응답: 같은 응답 유형·메시지는 `accepted:false, duplicate:true, changed:false`로 현재 이벤트를 반환한다. 다른 응답은 `409 response_already_recorded`.
- 늦은 응답: 타이머 경과·단계 전환 후 응답은 `409 late_response_ignored`(상태를 되돌리지 않음). 보호자 단계가 아닐 때 보호자 응답은 `409 guardian_not_requested` 또는 `late_response_ignored`.
- 참여 철회: 진행 중 이벤트는 `completed`·`resolution="participation_withdrawn"`·`is_active=false`로 종료되고, 이후 트리거/응답은 `409 participation_withdrawn`, 보호자 접근은 `403 sharing_inactive`.

### 11.2 상태·전이

| status | status_label | 의미 |
|---|---|---|
| `normal` | 정상 상태 | 활성 이벤트 없음(현재 조회 응답) |
| `fall_suspected` | 낙상 의심 상황 발생 | 트리거 직후 이력에 기록되는 초기 상태 |
| `awaiting_elder_check` | 본인 안부 확인 대기 | 트리거 응답의 현재 상태. 본인 응답 타이머 시작 |
| `elder_ok` | 본인 괜찮음 응답 | 본인이 괜찮음 응답. 보호자 단계 생략 |
| `elder_help_requested` | 본인 도움 요청 | 본인 도움 요청 이력 상태(곧바로 복지사 인계) |
| `awaiting_guardian_check` | 보호자 확인 대기 | 본인 미응답 + 활성 공유 보호자 존재 시 전환. 보호자 응답 타이머 시작 |
| `handed_to_social_worker` | 담당 복지사 인계 | 본인 도움 요청 / 본인·보호자 미응답 / 보호자 확인 요청 / 보호자 없음·공유 중단 시 |
| `social_worker_acknowledged` | 담당자 접수 | 담당 복지사가 인계를 접수 |
| `completed` | 처리 완료 | 보호자 괜찮음 응답, 복지사 완료, 참여 철회, 시연 reset 등 |

전이 규칙:
- 트리거: `fall_suspected` 이력 기록 후 현재 `awaiting_elder_check`, `elder_deadline_at = occurred_at + elder_timeout_sec`.
- 본인 `ok` → `elder_ok`.
- 본인 `need_help|help_request` → `elder_help_requested` 이력 후 **보호자 대기 생략**하고 즉시 `handed_to_social_worker` (`handoff_reason="elder_help_request"`).
- 본인 미응답(타이머 만료) → 공유 동의된 활성 보호자가 있으면 `awaiting_guardian_check`(`guardian_account_id`, `guardian_requested_at`, `guardian_deadline_at`), 없으면 `handed_to_social_worker` (`handoff_reason="elder_timeout_no_guardian"`).
- 보호자 응답: `ok` → `completed` (`resolution="guardian_reported_ok"`), `request_review|need_help` → `handed_to_social_worker` (`handoff_reason="guardian_request_review"`).
- 보호자 미응답/공유 중단 → `handed_to_social_worker` (`handoff_reason="guardian_timeout"` 또는 `"guardian_unavailable"`).
- 타이머는 상태 조회·실시간 polling·응답/인계 API 호출 시 서버 현재 시각 기준으로 지연 평가된다. 시간은 환경변수 `WALKCARE_FALL_ELDER_TIMEOUT_SEC`(기본 15초), `WALKCARE_FALL_GUARDIAN_TIMEOUT_SEC`(기본 20초)로 설정하며 `timer_basis="demo_unvalidated"`로 표시한다. 실제 운영 기준으로 확정하지 않는다.

### 11.3 이벤트 응답 예시

```json
{
  "accepted": true,
  "duplicate": false,
  "event_id": "fall-60c19b3422a7",
  "participant_id": "A",
  "source": "simulated_fall",
  "demo_only": true,
  "status": "awaiting_elder_check",
  "status_label": "본인 안부 확인 대기",
  "current_state": "awaiting_elder_check",
  "current_state_label": "본인 안부 확인 대기",
  "is_active": true,
  "occurred_at": "2026-12-18T12:00:00+00:00",
  "updated_at": "2026-12-18T12:00:00+00:00",
  "elder_deadline_at": "2026-12-18T12:00:15+00:00",
  "guardian_deadline_at": null,
  "remaining_response_seconds": 15.0,
  "remaining_response_ms": 15000.0,
  "elder_response": null,
  "guardian_account_id": null,
  "guardian_requested_at": null,
  "guardian_response": null,
  "handoff_reason": null,
  "handed_off_at": null,
  "handoff_to_account_id": null,
  "acknowledged_at": null,
  "acknowledged_by": null,
  "completed_at": null,
  "resolution": null,
  "reset_at": null,
  "timer_config": {
    "source": "simulated_fall",
    "demo_only": true,
    "elder_timeout_sec": 15.0,
    "guardian_timeout_sec": 20.0,
    "timer_basis": "demo_unvalidated",
    "note": "실제 운영 기준으로 확정하지 않은 시연용 타이머다. 실제 전화·문자·푸시·119 신고는 실행하지 않는다."
  },
  "history": [
    {"at": "2026-12-18T12:00:00+00:00", "status": "fall_suspected", "status_label": "낙상 의심 상황 발생", "event_type": "simulated_fall_triggered", "actor_account_id": "sw_kim", "detail": {"demo_only": true}},
    {"at": "2026-12-18T12:00:00+00:00", "status": "awaiting_elder_check", "status_label": "본인 안부 확인 대기", "event_type": "elder_check_waiting", "actor_account_id": "sw_kim", "detail": {"elder_deadline_at": "2026-12-18T12:00:15+00:00"}}
  ],
  "notice": "가상 낙상 의심 시연 이벤트(source=simulated_fall, demo_only=true) — 실제 낙상 감지 확률·정확도가 아니며 실제 전화·문자·푸시·119 신고를 실행하지 않는다. 기존 활동량 감소·상담 건과 분리된 내부 데모 이벤트다."
}
```

필드 의미:
- `event_id`: `fall-` 접두 이벤트 ID(상담 `case_id`와 별도). `participant_id`: 기본 `A`. `occurred_at`: 발생 시각(ISO UTC). `updated_at`: 마지막 갱신.
- `remaining_response_seconds`/`remaining_response_ms`: `awaiting_elder_check`는 본인 응답 마감까지, `awaiting_guardian_check`는 보호자 응답 마감까지 남은 시간. 다른 상태는 null.
- `elder_deadline_at`, `guardian_deadline_at`: 각 응답 마감 시각. `elder_response`/`guardian_response`: `{response_type, message, responded_at}` 또는 null.
- `handoff_reason`: 인계 사유(`elder_help_request`, `elder_timeout_no_guardian`, `guardian_timeout`, `guardian_unavailable`, `guardian_request_review`, `manual_social_worker_handoff` 등). `handed_off_at`, `handoff_to_account_id`.
- `acknowledged_at`, `acknowledged_by`(접수 시각/계정), `completed_at`, `resolution`(처리 완료 사유), `reset_at`.
- `history[]`: `{at, status, status_label, event_type, actor_account_id, detail}` 시간순 이력. `/history` 응답은 `event_id, participant_id, source, demo_only, status, status_label, occurred_at, updated_at, handoff_reason, acknowledged_at, remaining_response_seconds, history[], notice`를 반환한다.
- 현재 이벤트가 없을 때 `/api/fall-events/current`는 `{event_id:null, status:"normal", status_label:"정상 상태", source:"simulated_fall", demo_only:true, is_active:false, history:[], ...}`를 반환한다. `/api/realtime`의 `fall_event`는 이벤트가 없으면 null이다.
- **낙상 감지 확률·정확도·위험 점수 필드는 존재하지 않는다.** 응답 어디에도 실제 낙상 감지 성능을 암시하는 수치를 넣지 않는다.

### 11.4 발표자용 터미널 실행

서버 실행 후 터미널 한 줄로 이벤트를 시작할 수 있다(데모 계정 `sw_kim` 로그인 후 트리거):

```bash
.venv/bin/python fall_demo.py --base-url http://127.0.0.1:8000 --participant A
```

- 현재 상태만 보기: `.venv/bin/python fall_demo.py --status`
- 시연 종료·다음 준비: `.venv/bin/python fall_demo.py --reset`
- 이벤트 ID·현재 상태·남은 응답 시간·인계 사유·안내 문구를 JSON으로 출력하며, 실제 외부 연락은 하지 않는다.
- 응답 후 화면은 기존 `/api/realtime`의 역할별 `fall_event`와 `GET /api/fall-events/current`로 확인한다. 기존 센서 스냅샷·ML 추론·일별 걸음·B 상담 상태와는 분리되어 있다.

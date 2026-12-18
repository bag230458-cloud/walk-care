# 포화 복구·일별 정합성·가상 낙상 시연 결과 보고 (2026-12-18)

## 1. 압력센서 포화 이후 정상 복구

- 기존 문제: `app/pressure_quality.py`가 세션 전체 `max_saturation_duration_ms`와 누적 `saturation_count/raw_count`를 현재 신뢰도에 계속 사용해, 왼발 뒤꿈치 1초 포화 후 12초 정상 데이터가 와도 `saturation_suspected`와 `steps=null`이 유지되었다.
- 수정: 현재 상태와 세션 이력을 분리했다.
  - 현재: `current_saturation_duration_ms`, 최근 10초 `recent_saturation_ratio`, `normal_recovery_ms`, `release_after_saturation`, `recovery_state`, `recovered_after_saturation`.
  - 이력: `session_max_saturation_duration_ms`, `cumulative_saturation_count`, `cumulative_saturation_ratio`.
- 복구 기준(환경변수, 시연 전 잠정 `basis="demo_unvalidated"`):
  - `WALKCARE_PRESSURE_RECOVERY_NORMAL_MS` 기본 3000ms
  - `WALKCARE_PRESSURE_RECOVERY_RELEASE_INTENSITY` 기본 0.30
  - `WALKCARE_PRESSURE_RECENT_WINDOW_MS` 기본 10000ms
  - `WALKCARE_PRESSURE_SATURATION_LONG_MS` 기본 1000ms
  - `WALKCARE_PRESSURE_SATURATION_RATIO_WATCH` 기본 0.10, 최소 샘플 50
- 장시간/반복 포화 후 정상 샘플이 복구 시간 이상 연속이고 접촉 해제가 확인되면 `recovery_state="recovered"`, `saturation_quality="recovered"`, `contact_timing_reliable=true`로 복귀한다. 단발성 포화는 `brief_saturation`으로 고장 처리하지 않는다.
- 포화·복구 중 1초 창은 `_process_window`에서 측정 불충분으로 분리되어 접촉을 해제하고 걸음/보행 특징을 집계하지 않는다. 회복 후 새로운 접촉·걸음부터 다시 집계하며, 포화 중 놓친 걸음은 복원하지 않는다.

## 2. 실시간·일별 집계 정합성

- 포화·복구 창은 `valid_seconds`가 아니라 `insufficient_seconds`/`pressure_unreliable_seconds`에 누적되어 분별·시간별·일별 집계와 일별 보행 특징에서 제외된다.
- 전체 포화일은 `valid_seconds=0`으로 일별 유효 기준을 충족하지 못해 `quality="insufficient"`, `steps=null`이 되고 개인 기준선 유효 관측에 포함되지 않는다. 부분 포화일은 정상 구간만 보존하고 포화 구간을 불충분으로 분리한다.
- 실시간 스냅샷과 일별 집계는 동일한 창 결과를 사용한다. 포화 중에도 IMU 12채널 CNN-LSTM은 압력과 독립적으로 계속 추론하며, 모델-규칙 비교는 `comparison="unavailable"`이다.
- 회귀 검증: 1초 포화 후 12초 정상 복구, 설정 5초 복구 기준, 재포화 후 재복구, 전체 포화 일별 제외·재시작 유지, 부분 포화 정상 구간 보존·일별 일치, KST 날짜/다중 세션 기존 검증 유지.

## 3. 가상 낙상 의심 시연 이벤트

- 별도 테이블 `fall_events`, `fall_event_history`; `source="simulated_fall"`, `demo_only=true`. 기존 CNN-LSTM은 낙상 분류에 사용하지 않으며 확률·정확도·위험 점수를 생성하지 않는다. 실제 전화·문자·푸시·119 신고는 실행하지 않는다.
- 기본 대상 A. 기존 B의 1550걸음·기준선·상담 상태는 변경하지 않으며 `elder_respond()`와 분리된 전용 메서드/API를 사용한다.
- 상태: `normal`, `fall_suspected`, `awaiting_elder_check`, `elder_ok`, `elder_help_requested`, `awaiting_guardian_check`, `handed_to_social_worker`, `social_worker_acknowledged`, `completed`.
- 전이: 트리거 → `awaiting_elder_check`; 본인 ok → `elder_ok`; 본인 help → `elder_help_requested` 기록 후 보호자 생략·즉시 복지사 인계; 본인 미응답 → 공유 보호자 있으면 `awaiting_guardian_check`, 없으면 복지사 인계; 보호자 ok → `completed`, 확인 요청 → 복지사 인계; 보호자 미응답 → 복지사 인계; 복지사 acknowledge → `social_worker_acknowledged`; complete → `completed`.
- 타이머: `WALKCARE_FALL_ELDER_TIMEOUT_SEC` 기본 15초, `WALKCARE_FALL_GUARDIAN_TIMEOUT_SEC` 기본 20초, `timer_basis="demo_unvalidated"`. 조회·실시간·응답 시 지연 평가.
- API: `POST /api/fall-events`, `GET /api/fall-events/current`, `GET /api/fall-events/{id}`, `GET /api/fall-events/{id}/history`, `POST /api/fall-events/{id}/{elder-response|guardian-response|handoff|acknowledge|complete}`, `POST /api/fall-events/reset`. `/api/realtime`에 역할별 `fall_event`를 추가했다.
- 중복 트리거/동일 응답은 `duplicate:true`, 다른 응답·늦은 응답·철회 후 요청은 409, 공유 철회 보호자 접근은 403. 서버 재시작 후 상태·이력 유지, reset 후 새 이벤트 ID 발급.
- CLI: `.venv/bin/python fall_demo.py --base-url http://127.0.0.1:8000 --participant A` (상태 `--status`, 종료·다음 준비 `--reset`).

## 4. 테스트·문서

- `.venv/bin/python -m pytest -q` → **116 passed in 27.78s** (기존 103 + 포화 복구/정합성 5 + 낙상 이벤트 8[기능 6+동시성 2]).
- 신규/변경 테스트: `tests/test_3_pressure_saturation.py`, `tests/test_3_fall_events.py`.
- 문서 갱신: `API_SPEC.md`(10절 포화 복구·11절 낙상 API), `CONTRACT.md`(14절), `PROGRESS.md`, `HANDOFF.md`, `ARDUINO_INTEGRATION.md`(14.4 복구 기준), 본 보고서.
- 프론트엔드·기존 학습 모델·가중치/클래스는 수정하지 않았다. 실제 하드웨어 실측과 실제 낙상 감지는 미실시다.

## 5. 낙상 이벤트 동시성 수정 (추가)

- 문제: 세 계정이 `/api/realtime`을 동시에 조회해 타이머가 만료되면 `_fall_realtime_event`가 읽기 연결에서 `_fall_advance_timeouts`/`_fall_handoff_to_sw`를 autocommit으로 실행해 같은 `guardian_check_requested`/`handoff_to_social_worker` 이력이 여러 번 저장될 수 있었다(알림은 dedupe key로 중복되지 않음).
- 수정: `/api/realtime`의 지연 타이머 처리를 별도 `_write()` 트랜잭션(`BEGIN IMMEDIATE`)에서 최신 이벤트를 다시 읽어 수행한다. 상태 전이는 모두 `WHERE event_id=? AND is_active=1 AND status=?` 조건부 UPDATE로 rowcount가 1일 때만 이력·알림을 같은 트랜잭션에서 저장한다. 본인 응답/보호자 응답·접수·완료도 동일하게 조건부 전이를 사용한다.
- 회귀 검증: 3계정 동시 polling을 10회 반복해 `guardian_check_requested` 1회·`handoff_to_social_worker` 1회·알림 각 1회만 저장됨을 확인. 본인 응답과 타이머 만료를 같은 시각에 10회 경합시켜 `elder_response_ok`와 `guardian_check_requested` 중 정확히 하나만 남고 이력 중복이 없음을 확인. 전체 **116 passed**.

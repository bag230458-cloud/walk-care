# 실시간 낙상 의심 감지·위험 알림 연동 인수인계

이 문서는 프론트엔드·DB 담당 세션에 전달하는 API 계약과 발표 시연 절차다. **낙상 확정·의료 진단 기능이 아니며**, 현재 규칙과 임계값은 합성 신호로만 검증된 미검증 값이다.

## 1. 구현 범위와 전제

- 작업 기준: 최신 `telescopefish-backend-v3`이며 제출 저장소에 통합되었다. 기존 CNN-LSTM·보행 분석·추천·GPS 코드는 수정하지 않았다.
- 신규 DB 마이그레이션: `server/migrations/006_fall_events.sql` — `fall_events` 테이블 1개와 활성 이벤트 1명 1건 부분 UNIQUE 인덱스·`updated_at` 트리거. 기존 테이블 제약은 변경하지 않았다.
  - 격리 PostgreSQL에서 005→006 업그레이드·재실행 무변경·기존 행 보존을 검증했다. 제출본의 `deploy/start_render.sh`가 Render 시작 시 마이그레이션을 자동 적용한다.
- 신규/보완 파일: `app/falls/{detector,service,router}.py`, `migrations/006_fall_events.sql`, `app/notifications/{service,router}.py`(기존 스텁 구현), `analysis/service.py`의 `check_posture` 연결, `tests/test_falls.py`, 마이그레이션 테이블 수 테스트 보정. 프론트엔드 파일은 수정하지 않았다.
- `cases.trigger` CHECK 제약(기존 7종)을 깨지 않기 위해 연결 케이스는 내부적으로 `trigger='posture'`로 생성하고, 화면 표시는 아래 낙상 의심 API를 기준으로 한다. `case_events`에는 `fall_suspected:...` 이벤트가 남는다.

## 2. 감지 규칙(합성 검증, 실측 미검증)

- 입력: `GET /ingest/batch`로 수신된 양발 최근 원시 데이터(4개 FSR ADC + 좌우 MPU-6050 자이로, 50Hz). 자이로 원시 LSB는 `raw/65.5×π/180`로 rad/s 변환해 사용한다. CNN-LSTM은 보행 참고용으로만 유지하며 낙상 판정에 사용하지 않는다.
- 순서: (1) 양발 중 한쪽의 급격한 각속도 변화(각속도 크기 또는 벡터 각가속도) → (2) 그 시점 전후 양발 압력(heel+ball)의 급격한 하락 → (3) 이후 일정 시간 움직임 감소(양발 자이로 저활동).
- 판정 보류(`hold`): 한쪽 데이터 없음, 오래된/불일치 시계, 6초 창 부족, 샘플 gap, IMU 결측, FSR 결측·범위 위반, 포화 비율 초과. 정상 보행·앉기·슬리퍼 벗기·발 흔들기·통신 끊김·포화는 낙상 의심으로 만들지 않는다.
- 모든 정상·비낙상·낙상 의심·보류 상태는 합성 신호로 테스트했다. 실제 사람/실제 슬리퍼 데이터 검증은 하지 않았으므로 “낙상 감지 성능”을 주장하지 않는다.
- 임계값은 `FallConfig` 및 환경변수로 조정 가능(기본값은 데모용): `FALL_WINDOW_S=6.0`, `FALL_MIN_SPAN_S=4.5`, `FALL_MIN_SAMPLES_PER_SIDE=120`, `FALL_IMPACT_GYRO_RAD_S=4.0`, `FALL_IMPACT_ANGULAR_ACCEL_RAD_S2=80`, `FALL_PRESSURE_DROP_RATIO=0.55`, `FALL_MAX_SATURATION_RATIO=0.20`, `FALL_QUIET_GYRO_MEAN_RAD_S=0.25`, `FALL_QUIET_GYRO_P95_RAD_S=0.35`, `FALL_POST_QUIET_S=1.5`, `FALL_DEDUP_SECONDS=120` 등. 전체 목록은 `detector.py`의 `FallConfig.from_env` 참조.

## 3. 상태 전이

```
정상
  └─(감지)→ awaiting_elder (낙상 의심, 본인 확인 대기)
              ├─ 본인 help → escalated (즉시 복지사 인계)
              └─ 본인 ok → awaiting_guardian (보호자 확인 대기)
                              ├─ 보호자 help/no_contact/ok → escalated (복지사 최종 확인)
                              └─ 보호자 없음/동의 없음 → escalated (즉시 복지사)
                                                        └─ 복지사 resolve → resolved
```

- 감지 시 `fall_events` 행 생성, 기존 사례(`cases`) 연결, 본인·보호자(연결+`guardian_alert` 동의 시)·담당 복지사에게 인앱 알림을 만든다.
- 동일 이벤트 키·활성 이벤트·`FALL_DEDUP_SECONDS` 내 재감지는 새 이벤트/알림을 만들지 않는다. 알림은 `notifications.dedup_key`로 단계·사용자별 중복을 막는다.
- 응답 값: 본인 `ok|help`, 보호자 `ok|help|no_contact`. 같은 응답 반복은 멱등, 다른 응답·잘못된 역할·순서 위반은 403/409.
- RAG·LLM·Push 실패는 위 상태와 알림 저장을 되돌리지 않는다. 외부 AI 호출은 감지 경로에 없다.

## 4. 프론트엔드 API 계약

모든 경로는 `/api/v1` 아래이며 기존 로그인 Bearer 토큰을 사용한다.

| 메서드·경로 | 권한 | 요청/응답 요약 |
|---|---|---|
| `GET /fall-events?active=true` | worker, admin | 활성 낙상 의심 이벤트를 **위험 우선(활성→최신)** 으로 반환. `items[]`, `urgent_count`. 각 항목에 `id, elder_id, alias, dong, case_id, status, status_label, risk_level:"urgent", urgent, detected_at, impact_at, elder_response, guardian_response, escalation_reason, resolved_at, evidence, thresholds, quality, rag_status, location, location_available, not_diagnosis` 포함. 화면 최상단 빨간 긴급 카드의 근거·발생 시각은 `impact_at`/`detected_at`·`evidence.sequence`를 사용. |
| `GET /fall-events/{id}` | 로그인 사용자(대상자 접근 권한 확인) | 이벤트 상세. `location`은 worker/admin에게만 채워지고, 위치 동의·유효 TTL·정확도 기준을 통과한 경우에만 non-null. |
| `GET /elders/{id}/fall-events` | 로그인 사용자(대상자 접근 권한 확인) | `{items, active, urgent}`. 어르신·보호자 화면에서 현재 확인 요청을 찾을 때 사용. |
| `POST /fall-events/{id}/elder-response` | elder(본인), admin | `{response:"ok"}` → `awaiting_guardian`(보호자 없으면 즉시 `escalated`); `{response:"help"}` → 즉시 `escalated`, `escalation_reason:"elder_help"`. 어르신 화면의 “괜찮아요 / 도움이 필요해요” 버튼에 연결. |
| `POST /fall-events/{id}/guardian-response` | guardian(연결된 보호자), admin | `{response:"ok"|"help"|"no_contact"}`. `awaiting_guardian`에서만 호출 가능하며, 응답 후 항상 `escalated`(복지사 확인 대기)로 이동. |
| `POST /fall-events/{id}/resolve` | worker, admin | `{note?: string}` → `resolved`. worker는 담당 대상자만 가능. 처리 완료 버튼. |
| `POST /fall-events/{id}/rag-candidates` | worker, admin | 연결된 기존 RAG/추천 에이전트를 **외부 LLM 호출 없이**(`allow_llm=False`, `llm="skipped"`의 규칙·검색 기반) 호출해 후보를 생성하고 `{fall_event, rag_status:"ok"|"failed", error, result}` 반환. 실패해도 이벤트·알림은 유지. 알림 흐름과 독립적으로 호출. |
| `GET /notifications` | 로그인 사용자 | `{items:[{id, kind, title, body, case_id, created_at, read_at}], unread}`. 낙상 의심 알림도 이 목록에 들어온다(kind는 기존 제약에 맞춰 `case_escalated`/`checkin_request`). 1초 polling 등으로 실시간 인앱 알림 표시. |
| `POST /notifications/read` | 로그인 사용자 | `{ids:[...]}` → 읽음 처리 결과. |

- **Push 구분:** 이번 구현은 **인앱 알림만** 저장·조회한다. 외부 Push 발송(VAPID/outbox 실제 전송)은 구현·검증하지 않았다. 화면에서 “푸시 발송 완료”라고 표시하지 말고 “인앱 알림”으로 표시한다.
- **위치:** 이벤트 상세/목록의 `location`은 위치 동의가 있고 TTL·정확도 기준을 통과한 `elder_locations`가 있을 때만 값이 있다. 동의 철회·만료 시 null이며, 정확한 위치를 알림 본문·RAG 입력에 넣지 않는다.
- **감지 상태 표시:** `awaiting_elder`는 어르신에게 “낙상 의심 신호가 감지되었습니다. 괜찮으세요?”와 두 버튼, `awaiting_guardian`은 보호자에게 확인 요청, `escalated`는 복지사 긴급 카드, `resolved`는 완료로 표시한다. `risk_level:"urgent"`는 활성 상태에서 빨간색, 문구는 “낙상 의심”만 사용하고 “낙상 확정/진단”이라고 쓰지 않는다.

## 5. 시연 절차

1. **DB 담당:** 백업 후 격리 DB에서 `006_fall_events.sql` 적용·테스트(120 passed)를 확인하고, 발표 DB에는 승인된 시점에만 적용·재기동한다. 시연 DB에 합성 낙상 데이터를 넣지 않는다.
2. **프론트엔드:** 기존 화면에 `GET /fall-events?active=true`와 `/elders/{id}/fall-events`를 추가하고, `/notifications`를 1초 polling한다. 활성 이벤트가 있으면 대상자 목록 최상단에 빨간 긴급 카드(`risk_level`, `impact_at`, `detected_at`, `evidence`)를 표시한다.
3. **시연 시나리오(격리 환경):** 합성 양발 fall 패턴을 `POST /ingest/batch`로 7초간 전송 → `GET /fall-events?active=true`에 `awaiting_elder` 생성 확인 → 어르신 “괜찮아요” → `awaiting_guardian` → 보호자 “도움이 필요해요” → `escalated` → 복지사 `resolve` → `resolved`. 보호자/복지사 `/notifications`의 unread와 중복 방지를 확인한다. RAG 후보는 `POST /rag-candidates`로 별도 호출하고 실패해도 알림이 유지되는지 확인한다.
4. **긴급 도움 즉시 인계:** 낙상 의심 이벤트에서 어르신이 `help`를 선택하면 보호자 확인을 기다리지 않고 `escalated`가 된다. 기존 `POST /me/reports {kind:"sos"}` 흐름도 별도로 유지된다.
5. **발표 DB 보호:** 테스트는 격리 PostgreSQL 스키마에서만 실행하고, 실제 9번 수신·발표 DB에는 합성 데이터를 기록하지 않는다.

## 6. 검증 결과와 남은 일

- 격리 PostgreSQL 전체 **120 passed**(이번 기능 추가 후), 신규 `tests/test_falls.py`는 순수 정상 보행·앉기·슬리퍼 벗기·발 흔들기, 합성 낙상 의심, 통신 끊김·포화·IMU 결측 보류, 중복·알림·GPS·RAG 실패·상태 전이, `check_posture` 연결, 실제 HTTP ingest→fall-events→notifications E2E를 검증한다.
- **미검증:** 실제 스마트 슬리퍼·실제 사람 낙상/비낙상 라벨, 임계값 현장 보정, 외부 Push 전송, 프론트엔드 화면의 낙상 API 연동. 합성 검증과 실측 검증을 혼동하지 않는다.

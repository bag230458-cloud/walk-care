# CONTRACT — 걸음으로 잇는 돌봄 (v1 가상 시연)

이 문서는 현재 구현된 `app/slipper.py`, `app/activity.py`, `app/service.py`, `app/welfare.py`, `app/server.py`의 실제 입출력 경계를 맞추기 위한 최소 계약이다. 승인된 실측·실공공데이터가 없으므로 모든 예시는 가상(`DEMO-`, `virtual_demo`)이며, 실물·재생·가상 자료를 한 시리즈에 섞지 않는다.

## 0. 공통 식별자와 원칙

| 항목 | 계약 |
|---|---|
| 시연 기준 | `DEMO_START_DATE=2026-11-19`(1일차), `DEMO_DEADLINE_DATE=2026-12-18`(한국 시간 30일차 마감), `test_schedule_version=v1-virtual` |
| 자료 구분 | `source=virtual_demo_30d`, `observation_scope=daily_steps_kst_0000_2400`, 화면 라벨 `가상 시연 · 30일차 마감`. 실측은 별도 `source`·`device_pair_id`·확인 버전으로 분리 |
| 가명 참여자 | `participant_id`: `A`, `B`, `C` (표시명 `가상 참여자 A` 등). 실제 개인정보 금지 |
| 관측 기기 쌍 | `device_pair_id`: `DEMO-PAIR-A`, `DEMO-PAIR-B`, `DEMO-PAIR-C` (가상 슬리퍼 한 쌍 = 좌·우 1대씩) |
| 측정 세션 | `session_id`: 예 `sess-test-01`. 한 묶음의 패킷은 같은 세션·기기 쌍이어야 하며, 다른 세션/기기 쌍과 짝짓지 않음. 현재 DB에 세션 테이블은 없고 일별 관측 키로 집계 |
| 일별 관측 키 | `(participant_id, device_pair_id, observation_scope, source, date)` — 날짜는 한국 시간 `YYYY-MM-DD` |
| 케이스 | `case_id`: 서버가 생성하는 `case-<12hex>`. 클라이언트가 지정하지 않으며, 같은 근거·대상·범위·출처·원인에서는 열린 건 1개를 재사용하고 서버 재시작·DB 사본에서도 유지 |
| 값 규칙 | 걸음 수는 `0` 이상 정수이며 `0`은 유효 관측. 결측·관측 불충분은 `steps=null` + `quality=missing|insufficient`. `0`을 결측으로 바꾸지 않음 |
| AI | 앱 LLM 기본 꺼짐(`enabled=false`, `calls=0`). 승인 전 호출·자동 재시도 없음. 실제 공공 API·실제 푸시·실제 연락 없음 |
| 금지 | 없는 원문 링크·문의처·지원 자격·배달 가능 여부·실제 기관 정보를 만들지 않음. 보행만으로 질환·복지 위기·서비스 이용을 확정하지 않음 |

## 1. 슬리퍼 센서 v1 — 묶음 입력·검증·짝짓기 (2A)

### 1.1 행과 패킷

가상 시험 형식은 `format_version="v1"`만 허용한다. 실물은 확인된 별도 버전으로 분리하며 v1로 변환해 섞지 않는다.

한 행은 정확히 11칸이다. `null`은 3·4번째 칸만 허용하고, 그 밖의 자리에 `0` 또는 `0.0`이 오면 유효한 원시값이다.

```text
[상대ms, 뒤꿈치, 발볼, null, null, ax, ay, az, gx, gy, gz]
인덱스: 0     1       2      3     4    5   6   7   8   9   10
```

- 10칸처럼 길이가 다르거나, 필수 센서 칸이 `null`/문자/비유한값이면 그 패킷은 거절한다.
- `상대ms≥0`, `t0_ms≥0`; 유한한 숫자만 허용.
- 착용 여부는 11칸 행이 아니라 묶음의 `test_meta.wear_intervals`(예: `[{start_ms, end_ms, worn}]`)로 전달한다.

```json
{
  "format_version": "v1",
  "session_id": "sess-test-01",
  "device_pair_id": "DEMO-PAIR-B",
  "side": "left",
  "device_id": "esp32c3-left-demo",
  "boot_id": "boot-001",
  "seq": 0,
  "t0_ms": 0,
  "rows": [[0, 0.0, 0.0, null, null, 0.0, 0.0, 0.0, 0.7, 0.0, 0.0]]
}
```

입력 묶음은 `{"session_id", "device_pair_id", "test_meta": {"closed", "observation_start_ms", "observation_end_ms", "wear_intervals"}, "packets": [패킷...]}` 또는 패킷 배열이다.

### 1.2 중복·충돌·정렬·짝짓기 규칙

- 중복 키: `(session_id, side, device_id, boot_id, seq)`. 같은 키에 내용이 같으면 하나만 유지하고 `duplicates`에 기록.
- 같은 키에 내용이 다르면 `conflicts`로 기록하고 그 키의 패킷은 사용하지 않음. `device_pair_id`도 내용 해시에 포함.
- 패킷의 `device_pair_id`가 묶음 값과 다르거나 세션·기기 쌍이 한 묶음에 섞이면 거절/오류로 표시하고 서로 다른 세션·기기 쌍을 교차 짝짓지 않음.
- 정렬: 패킷 `t0_ms` + 행의 `상대ms`로 절대 시각 `abs_ms`를 계산해 정렬. 패킷이 역순이어도 결과는 시각순이며 `out_of_order_packets`로 별도 집계.
- 짝짓기 단위: 같은 세션·기기 쌍·동일 1초 구간 `[window_start_ms, window_start_ms+1000)`의 좌·우 샘플만 짝지음.
- 50Hz 가상 시험의 시간 범위 충족: 각 1초 창의 100ms 하위 구간 10개(`[0,100)`, …, `[900,1000)`) 각각에 좌·우 각각 최소 1샘플이 있어야 함. 샘플 수가 50개여도 앞 절반에 몰리면 시간 범위 미달.
- 샘플 수와 시간 범위는 별도 필드: `summary.left_samples`, `right_samples`, `total_samples`, `window_count`, `complete_windows`, `incomplete_windows`, `pending_windows`, `time_range_ok`; 창별 `left_count`, `right_count`, `sample_count`, `time_range_ok`, `missing_bins_left`, `missing_bins_right`.
- 한쪽만 도착하면 `pending`(“한쪽 발만 도착”). `test_meta.closed=true`인 명시적 시험 마감에서 한쪽 누락·양발 누락·시간 범위 미달·충돌·거절이 있으면 `incomplete`. 마감 전에는 최종 완료로 확정하지 않음.
- `pair_bundle()` 반환 핵심: `pairing_status(complete|pending|incomplete)`, `summary`, `windows`, `duplicates`, `conflicts`, `rejected`, `errors`, `reasons`, `samples`. 충돌·거절 키의 샘플은 `samples`와 창 집계에서 제외.

## 2. 걸음 검출과 일별 관측 경계 (2B → 3)

`detect_steps(bundle)`은 `pair_bundle()` 결과에 합성 시험 문턱값을 적용한다. 이 문턱값(압력 0.3/0.6/0.8, 각속도 0.1/0.5/0.7 등)은 `v1` 합성 전용이며 실물 보정값이 아니다.

- 출력: `steps{left,right,total}`, `stationary_seconds`, `valid_seconds`, `insufficient_seconds`, `window_count`, `minute_buckets`, `quality(valid|insufficient)`, `final`, `reasons`, `evidence`, `events`, `pairing_status`, `pairing_summary`, `conflicts`, `rejected`, `duplicates`.
- `minute_buckets`: `abs_ms` 기준 60초 구간 `[minute_start_ms, minute_start_ms+60000)`별 집계. 각 항목은 `minute_start_ms`, `minute_end_ms`, `steps{left,right,total}`, `stationary_seconds`, `valid_seconds`, `insufficient_seconds`, `window_count`, `window_starts_ms`, `quality(valid|insufficient)`, `reasons`. 걸음은 해제가 확인된 1초 창의 분에 1회 집계하고, 불충분 창의 사유를 `reasons`에 모은다.
- 실제로 움직이지 않은 경우: `valid_seconds>0`, `steps.total=0`, `stationary_seconds>0`, `quality=valid`. 측정 자체가 안 된 경우: `insufficient_seconds>0`, `valid_seconds=0`, `stationary_seconds=0`, `quality=insufficient`. 두 경우를 0걸음으로 합치지 않는다.
- `complete` 창 + 착용 확인 창만 `valid_seconds`에 포함하고 걸음·정지를 계산. 불완전·착용 미확인 창은 `insufficient_seconds`이며 해당 구간 접촉을 끊고 0걸음으로 채우지 않음. 정지는 초기 해제 없이도 판정한다.
- 걸음 규칙(합성 전용): 발마다 압력 하나라도 ≥0.6이면 접촉 시작, 둘 다 ≤0.3이면 해제. 시작·누락·미착용 뒤에는 해제를 먼저 확인한 다음 새 접촉만 센다. 접촉 중 발볼 ≥0.6과 각속도 크기 ≥0.5가 각각 관찰되면 해제 시 1걸음이며 1초 경계를 넘어도 같은 접촉은 1회만 센다.
- 정지 규칙(합성 전용): 시간 범위를 충족한 양발 공통 1초 창에서 착용이 확인되고, 양발 모두 매 샘플에서 압력 하나 이상 ≥0.6, 각속도 크기 ≤0.1일 때만 정지 1초.
- 짧은 측정을 하루치로 환산하지 않는다. 3단계의 일별 판정 입력은 별도의 독립된 가상 일별 레코드이며, 슬리퍼 시험 결과를 임의로 일별 걸음 수로 바꾸지 않는다.
- 실제 측정을 일별 관측으로 연결할 때는 착용·시간 범위·동의가 확인된 자료만 `participant_id/device_pair_id/observation_scope/source/date`별로 분리한다.

일별 관측 입력 레코드(3단계·DB 공통):

```json
{"date": "2026-12-18", "scheduled": true, "quality": "valid", "steps": 0}
```

- `valid`: `steps`는 0 이상 정수(0 유효).
- `missing`·`insufficient`: `steps=null`, 관측 예정일.
- `not_scheduled` 또는 `scheduled=false`: `steps=null`, 관측 예정 아님. 연속성을 끊고 기기 누락으로 세지 않음.

## 3. 활동 분석 입출력 (3)

`evaluate_activity(records, start_date=None, end_date=None, final_through=None)` 입력은 위 일별 레코드 배열이다. 같은 날짜 중복 입력은 첫 번째만 사용하고 `duplicates_ignored`에 기록하며, 정정은 호출자가 해당일 직전 상태부터 재계산한다.

출력:
```text
{
  "items": [{date, day_index, scheduled, observation_quality, steps, m, x,
             decrease_rate_pct, z, d, s, z_streak, d_streak, baseline_days,
             activity_status, activity_signal, signal_rules, signal_type,
             device_check, missing_streak, reason, next_action}...],
  "activity_signals": [날짜...],
  "device_checks": [날짜...],
  "duplicates_ignored": [날짜...],
  "final_state": {baseline, open_segment, s, z_streak, d_streak, missing_streak}
}
```

- `observation_quality`: `유효`, `데이터 없음`, `관측 불충분`, `관측 예정 아님`.
- `activity_status`: `형성 중`, `판정 보류`, `평소 범위`, `하락 관찰`, `안부 확인`.
- `signal_type`: 활동 확인 신호는 `activity_check`, 달력상 연속 2일 결측은 `device_check`. 결측만으로 활동 경보를 만들지 않고 기기 확인과 활동 확인 케이스를 분리한다.
- 서비스 `get_engine_result(participant_id, through_date)`는 같은 출력을 `through_date`(기본 마감일)까지 반환한다.

## 4. DB·케이스·화면 권한·상담 (4A/4B)

### 4.1 계정과 화면별 접근

| 화면/행위 | 계정 | 허용 | 차단 |
|---|---|---|---|
| 복지사 대시보드·사례 상세·상담·근거 연결 | `sw_kim`(A·B·C 담당), `sw_other`(미배정) | 담당 참여자의 목록·상세·근거·전이·감사·보호자 응답·상담 | 미배정 대상 403, 다른 역할 403 |
| 어르신 화면 | `elder_a/b/c` | 본인 오늘 걸음·기기/수집 상태·안부 질문·자기 응답 | 타인 사례, 복지사 내부 근거·상담 원문·보호자 응답 |
| 보호자 화면 | `guardian_a/b/c` | 활성 공유 동의·연결이 있는 대상의 요약, 자기 응답, 알림 | 공유 철회·만료·참여 철회 후 읽기/쓰기·알림, 상담 원문·내부 근거·타인 응답 |
| 인증 전 | 없음 | `GET /api/health`, `/api/demo/accounts`, `/api/demo/config`, `POST /api/login` | 그 외 API |

로그인은 `walkcare_session` HttpOnly 쿠키(8시간)이며, 서버가 역할·담당 관계·공유 동의·참여 동의를 매 요청 확인한다.

### 4.2 상태 전이와 중복 방지

- 상태: `guardian_pending`(보호자 응답 대기) → `guardian_responded`(보호자 응답 도착·복지사 확인 필요) → `social_worker_confirmed`(복지사 확인 단계) → `consult_saved`(상담 저장 완료) → `recontact_planned`(재연락 예정). `participation_withdrawn`(참여 철회)은 수집·판정·연락·보호자 접근을 중단.
- 보호자 부재·공유 거부·시험용 만료·본인 도움 요청·별도 가상 고위험은 본인 참여 동의가 유효하면 `social_worker_confirmed`로 바로 인계. 공유 철회 즉시 보호자 접근·대기 건을 복지사로 넘김.
- 늦은 응답은 상태를 되돌리지 않고 409. 같은 응답·상담·재연락 반복 요청은 중복 저장하지 않음.
- 원인은 `activity_decline`(활동 확인)과 `device_missing`(기기 확인)으로 분리. 같은 대상·범위·출처·원인 열린 건은 기기 쌍별 근거만 추가하고, 모든 유효 근거가 정정으로 사라질 때만 `review_required=true`로 재검토 표시(재발송 없음). 회복만으로 상담을 닫지 않음.

관측 입력·정정 API:
```http
POST /api/observations   (복지사 쿠키)
{"participant_id":"B","device_pair_id":"DEMO-PAIR-B","date":"2026-12-18",
 "scheduled":true,"quality":"valid","steps":1600,"source":"virtual_demo_30d"}
```
응답 핵심: `{changed, duplicate_ignored, correction, participant_id, device_pair_id, date, observation:{date,scheduled,steps,quality}, sync}`. 같은 내용은 `duplicate_ignored=true`, 다른 내용은 `observation_corrections` 이력 후 직전 상태부터 재계산.

### 4.3 보호자 응답·상담 저장·재조회

- 보호자 응답: `POST /api/cases/{case_id}/guardian-response` `{response_type: request_review|ok|decline_sharing, message}`. 응답은 `guardian_responses`에 케이스·계정당 1건.
- 복지사 확인: `POST /api/cases/{case_id}/confirm` `{note}` → `social_worker_confirmed`.
- 상담 저장: `POST /api/cases/{case_id}/consultation` `{consultation_text, desired_support?, recontact_date?, service_usage_status?}`. `consultation_text` 필수, `service_usage_status`는 `unknown|currently_using|not_using`(기본 `unknown`). 추천(`welfare_evidence`)이 없어도 저장 가능하며 `recommendation_json`은 `null`.
- 응답 `consultation`: `{id: consult-..., case_id, consultation_text, desired_support, recontact_date, service_usage_status, service_usage_label, recommendation_json, version, history, created_at, updated_at}`. 같은 내용 재전송은 중복 저장 없이 `duplicate=true`, 변경은 버전·수정 이력 추가.
- 재연락: `POST /api/cases/{case_id}/recontact` `{recontact_date}` → `recontact_planned`(상담 저장 후).
- 재조회: `GET /api/cases/{case_id}`(복지사)에서 `consultation`, `welfare_evidence`, `guardian_responses`, `evidence`, `transitions`, `audit`를 같은 `case_id`로 반환하며 서버 재시작 후에도 유지.

## 5. 복지정보 조회→상세→기관 및 상담 근거 (4C)

승인된 실제 자료가 없으므로 현재는 로컬 `DEMO-` 가상 자료만 사용하며 실서비스 호출은 0회다. 실데이터가 허용되면 `공공데이터_연결표.md`의 확인된 주소·변수·한도만 사용하고, 실서비스에 가상 상세·기관을 붙이지 않는다.

검색 API:
```http
GET /api/welfare/search?region=서울 중구&keyword=식사 지원&scenario=normal&dataset=demo   (복지사 쿠키)
```
- `scenario`: `normal|empty|missing_detail|auth_fail|partial`; `dataset`: `auto|real|demo`.
- 응답: `{lookup_id, query, dataset, dataset_label, approved_real_data, cached, upstream_calls, fetched_at, steps, services, institutions, cards, missing, ai_summary, ai_public_payload, notice}`.
- `steps`는 순서대로 `service_search`(① 서비스 검색), `service_detail`(② 상세 조건·신청 방법·문의처), `institutions`(③ 근처 제공기관·시설·급식소). 각 단계는 `status(ok|empty|missing|auth_fail|not_called)`, `source_type(virtual|none)`, `source_label`, `items`, `message`를 가진다.
- 가상 카드 ID는 `DEMO-SVC-001`, `DEMO-ORG-001`. `source_label`은 `가상 · 저장 응답 (실시간 아님)`, `dataset=virtual_demo`. 없는 `original_link`, `eligibility`, `application`, `contact`, `delivery_available`은 `null`이고 라벨은 `확인 필요`다. 급식소 운영 요일만으로 배달 가능을 표시하지 않는다.
- `dataset=real`은 승인 자료가 없으면 `real_unavailable`과 `not_called` 단계로 반환하며 DEMO 카드를 붙이지 않는다. 일부만 조회되면 단계별 출처를 유지하고 누락은 `확인 필요`다. `auth_fail`은 한 번만 기록·캐시하고 반복 호출하지 않는다.
- 서버 캐시 재사용 시 `cached=true`, `upstream_calls=0`.

근거 연결:
```http
POST /api/cases/{case_id}/welfare-evidence   (복지사 쿠키)
{"lookup_id":"wl-...","card_keys":["DEMO-SVC-001"]}
```
- 해당 `lookup_id`의 기록된 결과에 있는 카드만 연결하며 `snapshot`을 저장한다. 결과 0건·실패에는 가상 근거를 붙이지 않고 400을 반환한다. 연결 후 같은 `case_id` 재조회 시 `welfare_evidence`에 원문 출처·ID·수집일·질문이 남는다.
- 조회가 실패해도 상담 저장은 독립적으로 가능하다. 복지사가 상담 문구를 수정·저장하면 `consultation.history`에 남고 같은 `case_id`에서 근거와 수정 문구를 함께 재조회한다.
- AI 요약은 기본 `ai_summary={enabled:false,used:false,calls:0}`이며, `ai_public_payload`에는 공개 조회 결과만 넣고 상담 원문·계정/케이스 ID·센서 기록을 넣지 않는다. 실제 호출은 팀이 키·잔액·전송 범위를 확인해 명시적으로 요청한 경우에만 1회 허용하며 자동 재시도하지 않는다(현재 미구현, 0회).

## 6. 실시간 센서 수신·처리 (2C)

### 6.1 소스 분리와 기기 인증

- 기존 A/B/C 일별 가상 입력: `observation_days.source=virtual_demo_30d` (기존 `/api/observations` 경로, 변경 없음).
- 실시간 센서: 별도 `sensor_sessions`·`sensor_packets` 테이블과 `/api/sensor/sessions`, `/api/sensor/packets` 경로. `source=sensor_simulator`(가상 원시 입력) 또는 `source=arduino_realtime`(실제 아두이노)만 허용하며 일별 관측 테이블과 합산·혼합하지 않는다.
- 센서 API는 `X-Device-Token` 헤더가 서버 환경변수 `WALKCARE_DEVICE_TOKEN`과 일치해야 한다. 미설정 시 503, 불일치·누락 시 401이며 토큰은 로그·응답에 남기지 않는다.

세션 등록/상태 변경:
```http
POST /api/sensor/sessions   (X-Device-Token)
{"session_id":"sim-B-1","participant_id":"B","device_pair_id":"SIM-PAIR-B",
 "source":"sensor_simulator","wear_state":"worn","measurement_active":true,"closed":false}
```
- 최초 등록에는 `session_id, participant_id, device_pair_id, source`가 필요하고, 같은 `session_id`로 다시 호출하면 `wear_state(worn|not_worn|unconfirmed)`, `measurement_active`, `closed`만 갱신한다. 참여 철회 참여자는 409.
- 응답: `{ok:true, session_id, snapshot}`. 최초 `wear_state` 기본값은 `unconfirmed`이며 이 상태는 `판정 보류`다.

### 6.2 1초 패킷 API

각 발(ESP32-C3)이 50Hz로 1초간 샘플 50개(20ms 간격)를 모아 `t0_ms`(해당 1초 창 시작 ms)와 상대ms `[0,1000)`로 전송한다. 패킷은 2A v1 형식과 동일하며 11칸 행·센서값 0 유효·결측/10칸 거절 규칙을 그대로 적용한다.

```http
POST /api/sensor/packets   (X-Device-Token)
{
  "format_version": "v1",
  "session_id": "sim-B-1",
  "device_pair_id": "SIM-PAIR-B",
  "side": "left",
  "device_id": "esp32c3-left-01",
  "boot_id": "boot-001",
  "seq": 0,
  "t0_ms": 1700000000000,
  "rows": [
    [0, 0.0, 0.0, null, null, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
    [20, 0.8, 0.4, null, null, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
  ]
}
```
- `participant_id`는 세션의 `participant_id`로 서버가 연결하며, 패킷의 `device_pair_id`가 세션과 다르면 400. 패킷 `format_version`은 `v1`만 허용한다.
- 응답: `{accepted, duplicate, conflict, conflict_key, packet:{side,device_id,boot_id,seq,t0_ms,row_count}, snapshot}`.
- 중복 키 `(session_id, side, device_id, boot_id, seq)`에 같은 내용이면 `duplicate=true`로 한 번만 저장·집계하고, 내용이 다르면 `conflict=true`로 기존 패킷을 유지하며 `conflict_count`를 늘리고 품질을 `insufficient`로 표시한다. 패킷을 넘겨도 누적 걸음은 중복 합산하지 않는다.
- 실제 아두이노 형식이 바뀌면 `app/sensor_input.py`의 `adapt_sensor_packet()`만 수정해 이 v1 패킷으로 변환한다. 2B 임계값(0.3/0.6/0.8, 0.1/0.5/0.7)은 합성 검증용이며 실제 센서 보정 후 조정한다.

### 6.3 실시간 처리 결과 스냅샷

서버는 수신 패킷 전체를 세션 단위로 보관하고 2A `pair_bundle`·2B `detect_steps`로 재평가해 `sensor_sessions.latest_result_json`에 저장한다. 그래서 1초 경계를 넘는 접촉·미착용·누락 후 초기 해제 요구가 패킷 간에도 유지되고 중복 집계되지 않는다.

스냅샷 핵심 필드:
```text
source/source_label/data_kind, session_id, participant_id, device_pair_id,
measurement_active, wear_state/wear_label, closed,
connection_status(connected|stale|offline|no_data)/connection_label,
activity_state(walking|stationary|measurement_stopped|not_worn|insufficient|pending)/activity_label,
steps:{left,right,total}, stationary_seconds, valid_seconds, insufficient_seconds,
quality(valid|insufficient|pending), quality_label, reasons[], last_window,
minute_buckets[], pressure:{left:{heel,ball,series[]}, right:{...}},
last_packet_at, last_measurement_ms, packet_count, duplicate_count, conflict_count,
thresholds, ml{...}
```
- `activity_state` 우선순위: `measurement_active=false`/`closed=true` → `measurement_stopped`; `wear_state=not_worn` → `not_worn`; `wear_state=unconfirmed` → `pending`; 연결 지연/끊김 → `pending`; 최신 1초 창이 불충분 → `insufficient`; 유효 창에서 걸음>0 → `walking`; 정지 조건 충족 → `stationary`; 그 외 → `pending`.
- 연결 상태는 `last_packet_at`과 서버 현재 시각 차이로 계산한다(기본 `stale` 2.5초 초과, `offline` 6초 초과; `WALKCARE_REALTIME_STALE_SEC`, `WALKCARE_REALTIME_OFFLINE_SEC`로 조정). 수신 패킷이 없으면 `no_data`.
- `valid_seconds`는 완전·착용 확인 창, `stationary_seconds`는 양발 압력≥0.6·각속도≤0.1이 매 샘플인 유효 창, `insufficient_seconds`는 불완전·미착용·측정 중단·착용 미확인 창이다. 실제 정지(0걸음·유효·정지 시간)와 측정 불충분(유효 0·불충분>0)을 합치지 않는다.

### 6.4 화면 조회 API와 자동 갱신

```http
GET /api/realtime   (로그인 쿠키 또는 Bearer 세션)
```
- 복지사: 담당 A/B/C별 `{participant_id, display_name, realtime(스냅샷|null), daily{...가상 일별 요약·케이스·보호자 응답}, demo}`. 미배정 계정은 `participants=[]`.
- 어르신: 본인 `realtime`만. 보호자: 활성 공유 동의·연결을 서버가 확인한 대상의 `realtime`, `case`, `my_response`만(공유 철회·만료·이전 링크 403).
- 화면은 1초마다 `/api/realtime`을 조회해 실시간 전용 DOM 슬롯(`elder`, `guardian`, `guardian-status`, `operator`)만 갱신한다. 전체 화면 재렌더·입력 중인 상담/응답 초안 덮어쓰기는 하지 않는다.
- 운영자 화면은 `sw_kim` 대시보드에 실시간 대상자별 상태·세션 걸음·분별 걸음 그래프·좌우 압력 그래프·수신/품질·규칙 기반 분석·ML 영역·장기 일별 이상/안부 상태를 표시한다. `virtual_demo_30d`와 실시간 소스는 배지로 분리한다.

### 6.5 시뮬레이터와 실행 예시

`simulator.py`는 `POST /api/sensor/sessions`와 `POST /api/sensor/packets`에 원시 v1 패킷을 전송한다. 화면 값에 직접 쓰지 않는다.
```text
WALKCARE_DEVICE_TOKEN=local-demo-token python3 -m app.server --host 127.0.0.1 --port 8000
WALKCARE_DEVICE_TOKEN=local-demo-token python3 simulator.py --scenario normal --participant B --seconds 12
```
- 시나리오: `normal`, `slow`, `still`, `seated`, `one_side_missing`, `transmission_stop`, `recovery`, `left_right_diff`.
- 브라우저 `http://127.0.0.1:8000/`에서 `sw_kim`(운영자/복지사), `elder_b`(어르신), `guardian_b`(보호자)로 각각 로그인해 같은 B의 실시간 결과를 본다.
- `transmission_stop`은 `--send-seconds` 전송 후 `--hold-seconds` 동안 패킷을 보내지 않고, `recovery`는 3초 전송→3초 무전송→3초 재전송한다. 시뮬레이터 값은 `sensor_simulator`로 표시된다.

## 7. 머신러닝 모델 연동 계약

파이프라인: `센서 패킷 수신 → sensor_input 변환 → sensor_packets 저장 → realtime 전처리/특징 추출 → ModelRunner 추론 → snapshot(latest_result_json) 저장 → /api/realtime → 화면`. 규칙 기반 걸음·정지 검출(`slipper.py`)과 ML 분류(`ml_model.py`)는 별도 필드(`activity_state` vs `ml`)로 관리하며, 장기간 개인별 활동량 감소 판정(`activity.py`)도 별도다.

- 특징 입력: 최근 2초(`feature_window_ms=2000`) 샘플에서 `FEATURE_NAMES` 14개(좌·우 뒤꿈치/발볼 평균·표준편차, 각속도·가속도 크기 평균·표준편차, 좌·우 샘플 수)를 계산한 `extract_features()` 결과.
- 모델 출력 계약: `{status:"not_connected"|"connected"|"error", enabled, used, contract_version:"v1", model_version, label:"walking"|"stationary"|"unknown"|null, label_ko, probabilities:{label:float}|null, note}`. 모델 파일이 없으면 항상 `not_connected`, `label=null`, `probabilities=null`이며 임의 예측·정확도·성능 수치를 표시하지 않는다.
- 선택적 모델 파일: 환경변수 `WALKCARE_ML_MODEL_PATH`의 JSON(`contract_version:"v1"`, `model_version`, `feature_names==FEATURE_NAMES`, `classes`, `coefficients`, `intercepts`). 현재 저장소에는 학습된 모델 파일이 없어 `모델 미연결`로 표시된다. 학습·평가는 다음 단계에서 실제 공개 데이터로 진행한다.
- `ml`에는 `feature_sample_count`, `feature_window_ms`, `feature_names`, `model_version`, `note`가 포함된다. 상담 원문·계정·케이스 ID·민감 식별자는 모델 입력으로 보내지 않는다.

## 8. 2C 기준 구현 완료 범위와 미검증

- 완료: 기기 토큰 인증 세션·패킷 API, v1 입력 어댑터 분리, 세션 상태/중복·충돌 처리, 2A/2B 스트리밍 재평가, 분별 집계, 연결 상태, 3역할 `/api/realtime` 권한, 1초 DOM 자동 갱신(초안 보존), 8개 시뮬레이터 시나리오, 모델 미연결 표시와 로더 계약, 자동 시험.
- 미검증: 실제 ESP32-C3·FSR402·MPU-6050 배선/ADC·단위·축·50Hz 타이밍·Wi-Fi 지연, 실물 임계값 보정, 실제 착용 판별, 실제 사람 걸음 대조, 실제 스마트폰/공개 인솔 데이터, 승인된 실공공데이터 API. 실제 아두이노 연결 시 `app/sensor_input.py`와 2B 보정값을 먼저 확인한다.

## 9. IMU 공개 데이터 학습·모델 계약 (2D)

### 9.1 데이터·라이선스·분할

- 데이터: SIMUL (https://github.com/simpleLoc/SIMUL-dataset, commit `ee7eb4e89bf33a17cafb4268207b802773427493`), 라이선스 **CC-BY-SA-4.0**, 논문 DOI 10.1109/IPIN57070.2023.10332491.
- 사용 채널: 왼발·오른발 IMU(1번·2번)의 `Accel{X,Y,Z}`(m/s², 중력 포함)와 `Gyro{X,Y,Z}`(rad/s). 압력·자기계·쿼터니언은 이번 IMU 모델에서 제외.
- 라벨: `0=standing`, `1=walking`만 사용. 계단(2,3)·엘리베이터(4,5)는 제외하며 추후 다중 클래스 확장용.
- 참여자 단위 분할을 윈도우 생성 전에 수행(seed 42): train 22명(19,934윈도우), validation 5명(3,697), test 5명(4,725). ID는 `ml/data/processed/split.json`. 동일 참여자가 train/test에 동시에 포함되지 않음.
- 원본 데이터는 `ml/data/raw/`에 보관하며 Git 제외. 다운로드 스크립트 `ml/data/download_simul.sh`.

### 9.2 전처리·특징 계약 (`imu-v1`)

- 80Hz → 50Hz: 4차 Butterworth 저역통과 20Hz zero-phase 필터 후 `resample_poly(up=5, down=8)`. 코드 `app/imu_preprocess.py`를 학습·추론이 공유.
- 윈도우: 50Hz 기준 2초 = 100샘플, 1초(50샘플) 이동. 같은 참여자·파일·활동의 연속 구간 안에서만 생성하며 경계를 넘는 윈도우는 제외.
- ML 입력: `extract_imu_features(left_accel, left_gyro, right_accel, right_gyro)` — 각 (100, 3) 배열(m/s², rad/s). 후보 49특징 중 검증 데이터에서 선택한 36개를 `ml/models/feature_names.json` 순서로 사용. 센서/샘플 부족·계산 불가 특징은 0으로 채우지 않고 `valid=false`, `values=null`, `reasons`를 반환.
- 특징 예: 양발 가속도·각속도 크기 평균/표준편차/최소/최대/RMS/분산/에너지/Jerk/회전 변화량, 좌우 차이·상관, 피크 수·발생률, 자기상관 최댓값·지연, 주요 주파수.
- 단위 계약: `accel_unit="m/s^2"`, `gyro_unit="rad/s"`, `accel_includes_gravity=true`. MPU-6050 변환 함수 `mpu6050_to_common()` 제공(추가 영점·범위 보정 필요).
- DL 입력 계약(`dl-imu-v1`): `(N, 12, 100)` float32, 채널 순서 `[left_acc_x/y/z, left_gyro_x/y/z, right_acc_x/y/z, right_gyro_x/y/z]`. 정규화 통계는 train에서만 계산해 모델 내부 버퍼로 포함.

### 9.3 모델 로더·실시간 추론 계약

- 기존 `v1`(압력 포함 14특징 선형 JSON) 계약은 유지하며 `ModelRunner`가 `contract_version`으로 `v1`과 `imu-v1`을 구분한다.
- `imu-v1` 모델 파일(`ml/models/imu_walking_standing_v1.json`) 필드: `contract_version="imu-v1"`, `model_version`, `model_type="logistic_regression"`, `classes=["standing","walking"]`, `feature_names`(선택 36개 순서), `scaler{type,mean,scale}`, `coefficients`, `intercepts`, `confidence_threshold=0.70`, `input{sample_rate_hz=50,window_samples=100,window_seconds=2.0,accel_unit,gyro_unit,accel_includes_gravity}`, `metadata`.
- 모델은 서버 시작 시 한 번 `ModelRunner(path)`로 로드해 재사용한다. 파일이 없으면 `not_connected`, 라벨/확률 없음. 로드 후 `predict_imu(features, context=...)`는 다음 경우 라벨을 확정하지 않고 `prediction_status="hold"`, `label=null`, `hold_reason`을 반환한다: 착용 미확인/미착용, 측정 중단, 연결 지연·끊김, 한쪽 발 누락·2초 미만, 입력 계약·단위·샘플링·윈도우 불일치, 모델 버전 불일치, 신뢰도 < 0.70. `context`는 `wear_state`, `measurement_active`, `connection_status`, `both_feet_valid`를 포함한다.
- 규칙 기반 걸음·정지 검출(`activity_state`, `slipper.py`)과 ML(`ml`)은 항상 별도 필드로 관리한다. 장기 개인별 활동 감소 판정(`activity.py`)도 별도다.
- 저장된 최종 ML 모델 재로드 결과는 테스트 4,725윈도우에서 sklearn 원 예측 라벨과 4,725/4,725 일치(`ml/evaluation/loader_verification.json`). 신뢰도 0.70 기준 보류 6건(0.127%).
- DL 모델은 `dl-imu-v1`로 별도 관리: `ml/models/dl/{cnn1d,cnn_lstm}_state_dict.pt`와 `.onnx`(opset 17, dynamic batch). ONNX 변환 전후 테스트 4,725윈도우 라벨 100% 일치, 최대 logit 차이 1.9e-6 이하(`ml/evaluation/dl/dl_onnx_verification.json`).

### 9.4 평가·재현 산출물

- 모델 비교표/JSON: `ml/evaluation/all_models_comparison.csv`, `all_models_comparison.json`, `model_comparison.csv`, `dl/dl_model_comparison.csv`
- 선택 결과·최종 지표: `ml/evaluation/final_selection.json`, `final_metrics.json`
- 특징 선택/중요도: `ml/evaluation/feature_selection.json`, `feature_importance.csv`
- 테스트 예측: `ml/evaluation/test_predictions.csv`, `dl/{cnn1d,cnn_lstm}_test_predictions.csv`, 참여자별 `per_participant_test_metrics.csv`
- 로컬 추론/gating 검증: `ml/evaluation/local_inference_test.json`, 스크립트 `ml/inference/local_inference_test.py`
- 보고서: `ml/reports/ml_report.md`, 그래프 `ml/figures/01..12*.png`
- 외부 GPU 서버 번들: `ml/external_server/`(`requirements.txt`, `run_gpu.sh`, `build_bundle.py`, `farming_ml_bundle.tar.gz`, `bundle_manifest.json`). 공개 데이터 학습 코드·전처리 모듈만 포함하며 키·DB·상담·개인정보·정적 UI·테스트·원본/가공 데이터는 제외.
- SIMUL 공개 데이터 성능과 실제 스마트 슬리퍼·어르신 성능은 구분한다. 실제 MPU-6050 축·영점·±16g/±2000dps 범위·착용 판별 보정과 현장 검증은 미실시다.

## 10. 2E 실시간 모델 연동·재생·보정 계약

- 활성 모델 기본값 `cnn_lstm` (ONNX Runtime CPU, `ml/models/dl/cnn_lstm.onnx`), `WALKCARE_ACTIVE_MODEL=lr|xgb|cnn1d|cnn_lstm`로 선택 가능. 서버 시작 시 활성 모델만 로드하고 나머지는 첫 추론 시 지연 로드한다. XGBoost는 PyTorch/OpenMP 충돌 방지를 위해 별도 작업자 프로세스(`app/xgb_worker.py`)에서 로드·추론하며 `KMP_DUPLICATE_LIB_OK`를 사용하지 않는다.
- 모델 파일: `ml/models/imu_walking_standing_v1.json`(LR), `ml/models/xgb_imu_v1.json`(XGBoost), `ml/models/dl/{cnn1d,cnn_lstm}.onnx`(DL). DL 입력은 50Hz 2초 `(12,100)` 원시 IMU 시계열(m/s²·rad/s·중력 포함), ML 입력은 동일 구간 `extract_imu_features()` 결과(49특징; LR은 선택 36특징).
- 실시간 스냅샷 추가 필드: `ml(활성 최종 결과)`, `ml_models{lr,xgb,cnn1d,cnn_lstm}`, `active_model`, `model_agreement`, `model_rule`, `alerts`, `display{state,label,hold_reason}`, `ml_window`, `imu_series`, `calibration`, `activity_history`, `last_inference_at`, `replay`.
- 보류/이상 상태: `connection_not_connected`, `measurement_stopped`, `wear_not_worn`, `wear_not_confirmed`, `calibration_required`, `sensor_missing`, `insufficient_window`, `sensor_sync_mismatch`, `low_confidence`, `model_disagreement`, `model_rule_conflict`, `unit_mismatch`, `feature_contract_mismatch`, `model_not_connected`. 연결 끊김/측정 중단 시 `ml`의 기존 label·probabilities를 제거하고 `display`를 판정 보류/연결 끊김/측정 중단으로 표시한다. 낙상·질환·자세 이상을 확정하지 않는다.
- 표시 상태: `walking`(현재 걷고 있어요), `standing`(현재 서 있어요), `checking`(움직임 확인 중), `preparing`(측정 준비 중), `disconnected`, `not_worn`, `wear_unconfirmed`, `measurement_stopped`, `calibration_required`, `insufficient`, `hold`, `model_not_connected`.
- 보정 API: `POST /api/sensor/calibrations` (`X-Device-Token`) 입력 `{device_pair_id, side(left|right|both), status(uncalibrated|partial|calibrated), gyro_bias_rad_s[3], accel_offset_m_s2[3], accel_scale[3], gravity_m_s2, sample_rate_hz, axis_orientation, pressure_heel_unloaded, pressure_ball_unloaded, pressure_heel_worn, pressure_ball_worn, saturation_accel, saturation_gyro}`. `calibrated`는 필수 필드 완비 시에만 허용. 실제 `arduino_realtime`은 보정 미완료 시 모델 보류, 시뮬레이터/공개 재생은 "실측 보정 아님"으로 표시.
- 공개 재생 API(복지사 전용): `GET /api/replay/catalog`, `GET /api/replay/status`, `POST /api/replay/start {participant_id, simul_participant_id, file, speed}`, `POST /api/replay/pause|resume|stop`. 데이터는 `source=simul_public_replay`, `data_kind=public_replay_imu`, `pressure_available=false`, `rule_available=false`로 구분하며 정답 라벨은 평가용으로만 표시한다. 재생은 원본 80Hz를 causal 50Hz로 변환한 1초 패킷을 동일 `ingest_sensor_packet` 경로로 순차 전송한다.
- 세 화면은 1초 `/api/realtime` polling으로 실시간 슬롯만 갱신한다. 운영자 화면은 4모델 비교(예측·확률·추론 시간·일치 여부), 압력·IMU 그래프, 규칙/모델 일치·이력·품질·보정·출처를 표시하고, 어르신·보호자 화면은 활성 모델의 `display` 결과만 표시한다.

## 11. 인수인계·현재 검증 상태

- 활성 실시간 모델은 CNN-LSTM ONNX(`ml/models/dl/cnn_lstm.onnx`, 기본 `WALKCARE_ACTIVE_MODEL=cnn_lstm`), 비교 모델은 LR(`imu-v1` JSON)·XGBoost(`xgb_imu_v1.json`, 별도 작업자 프로세스)·1D-CNN ONNX. 상세 인수인계는 `HANDOFF.md`, 2E 결과는 `ml/reports/2e_realtime_report.md` 참조.
- 최종 자동 테스트: `.venv/bin/python -m pytest -q` → 82 passed (OMP/KMP 환경변수 없이 통과). 로컬 UI 검증: `ml/experiments/e2e/verify_ui.py` 및 `ml/reports/screenshots/ui_verification.json`.
- 현재 실행 중인 서버 프로세스는 없으며, 실행 명령은 `HANDOFF.md` 5절 참조. 기존 2D 모델·평가·검증 산출물 보존, 실시간경로 zero-phase 필터 미사용, `KMP_DUPLICATE_LIB_OK` 미사용.

## 12. 2F 사전 연동 계약 (2026-12-18)

### 12.1 확정 하드웨어와 센서 입력
- 한 발: ESP32-C3 Super Mini 1, MPU-6050 1, FSR402 2(뒤꿈치·엄지쪽 발볼), 170홀 미니 브레드보드 1. 전체 ESP32-C3 2, MPU-6050 2, FSR402 4. 좌우 보드는 독립 부팅·Wi-Fi 전송하며 `device_id`, `boot_id`, 보드별 `seq`를 사용한다. 실제 GPIO 핀·ADC 감쇠·배선은 하드웨어 담당자가 정하며 서버·문서는 임의 지정하지 않는다.
- 행은 v1 11칸(`rel_ms, heel, ball, null, null, ax, ay, az, gx, gy, gz`)을 유지한다. 양발 IMU 모델 입력은 좌우 패킷을 결합한 12채널 `(12,100)`이며, 11칸 행과 12채널은 서로 다른 개념이다.
- 패킷 최상위 선택 메타: `imu_units`(`common` 기본=m/s²·rad/s·중력 포함, `mpu6050_raw`=g·deg/s, `mpu6050_lsb`=MPU-6050 레지스터 정수), `imu_calibrated`(기본 false, true면 펌웨어 보정 완료로 서버 보정 생략), `mpu6050_accel_range_g`(2/4/8/16), `mpu6050_gyro_range_dps`(250/500/1000/2000), `pressure_mode`(`normalized` 기본 0~1, `adc`).
- `mpu6050_lsb`는 범위 필드가 없으면 400으로 거절한다. 서버는 LSB→g·deg/s 변환 후 `mpu6050_to_common()`(g×9.80665, deg/s×π/180)로 변환하고, `imu_calibrated=false`이면 보정값 제출 후 `apply_imu_calibration()`을 적용한다. `imu_calibrated=true`이면 서버 보정을 중복 적용하지 않는다. 처리 수는 `snapshot.processing`의 `unit_conversion_applied_packets`, `register_lsb_conversion_packets`, `imu_calibration_applied_packets`, `firmware_calibrated_packets`로 확인한다.
- `pressure_mode="adc"`는 FSR402 ADC1 카운트를 뒤꿈치(`adc_heel_*`)·발볼(`adc_ball_*`) 각각 독립 보정한다. 무부하/착용 ADC 값이 없거나 같으면 압력 0 정상값으로 처리하지 않고 `pressure_adc_missing_calibration_packets` 증가, `calibration.status` 비완료(calibrated 불허), `adc_calibration.calibrated=false`, `quality=insufficient`, `display.state=calibration_required`로 보류한다.
- 시뮬레이터(`sensor_simulator`)·SIMUL 공개 재생(`simul_public_replay`)에는 실기기 보정·단위 변환을 적용하지 않는다(`processing.actual_calibration_allowed=false`).

### 12.2 증분 처리·보행 특징
- `sensor_session_state` 테이블에 세션별 증분 상태를 저장한다(상태 버전 2). 최근 2초 IMU 버퍼(최대 240샘플/발), 압력 그래프 최근 60샘플/발, 누적 걸음·활동 시간, `minute_buckets`, 발별 `FootState`, 최근 6개 1초 창 원본·상태, `gait` 누적기, 마지막 패킷 키를 유지한다.
- 정상 순서 패킷은 새 패킷이 영향을 주는 최근 테일 창만 재처리하고, 오래된 역순 패킷·보정 변경·상태 버전 불일치·상태 없음은 DB의 `sensor_packets`를 `(t0_ms, side, seq)` 순으로 재생해 전체 재구성한다. 중복 키는 DB 유니크·내용 해시로 무시/충돌 처리하고 서버 재시작 후에도 저장 상태를 이어 쓴다.
- 증분 결과는 기존 전체 `realtime.evaluate_session()` 결과와 동일해야 한다(테스트에서 `inference_ms` 제외 전 필드·보행 특징 일치 확인).
- `snapshot.gait_features`: `steps`, `contact_time_ms`, `step_interval_ms`(변동성 `std_ms`·`cv` 포함), `heel_to_ball_ms`, `contact_time_asymmetry_ms/pct`, `stationary_seconds`, `activity_by_minute[]`. 공개 재생 등 압력 미사용 시 null/빈 배열. 임계값 0.6/0.3은 합성·검증용이며 실측 보정 후 조정한다.
- `POST /api/sensor/packets` 응답에 `server_received_at_ms`(Unix epoch ms)와 `server_processing_ms`를 추가했다.

### 12.3 검증·문서
- 전체 테스트 88 passed. `ml/experiments/performance/long_run_incremental.json`에서 900초 가속 시뮬레이션 증분 평균 약 14.89ms(구간별 12~16ms 유지) vs 전체 재계산 240초 평균 115.04ms·마지막 30초 구간 231.8ms. RSS 약 186~201MB, 상태 JSON 272→288KB.
- 검증 참여자 1초 LR 검증 결과는 `ml/experiments/continuous/validation_transition_aux_lr.{json,csv}`. 보조 전환 방식은 68/68 전환 검출, 짧은 보행 43/55(78.2%) vs CNN-LSTM 30/55(54.5%), 전환 평균 지연 1.129초 vs 1.394초였으나 1초 LR 단독과 이벤트 검출률이 같고 실기기 검증 전이므로 활성 CNN-LSTM 유지.
- 프론트 연동 규격은 `API_SPEC.md`, 하드웨어 전달 규격은 `ARDUINO_INTEGRATION.md`, 2F 사전 결과는 `ml/reports/2f_prep_report.md` 참조. 프론트엔드 파일은 수정하지 않았다.
- 실제 ESP32-C3 ADC1/MPU-6050/FSR402 배선·단위·보정·50Hz 타이밍·현장 성능은 미검증이다.

## 13. 3단계 개인별 기준선·활동 변화 분석 및 FSR402 포화 계약 (2026-12-18)

### 13.1 기기 등록 버그·시리즈 분리
- 기존 A/B/C 가상 일별 시리즈는 `participant_id`, 고정 `device_pair_id=DEMO-PAIR-{id}`, `observation_scope=daily_steps_kst_0000_2400`, `source=virtual_demo_30d`로 조회한다. `device_pairs ORDER BY id LIMIT 1` 선택을 제거해 실시간 기기 쌍(`ARD-PAIR-*` 등)을 추가해도 30일·1550걸음 가상 데이터가 유지된다.
- 실시간 센서 일별 집계는 `sensor_session_daily`(세션·KST 날짜별) → 같은 참여자·기기 쌍·출처·scope 합산 구조다. `virtual_demo_30d`, `sensor_simulator`, `arduino_realtime`, `simul_public_replay`는 절대 합치지 않으며 공개 재생은 일별 판정에서 제외한다.

### 13.2 개인별 다지표 기준선·API
- 기존 `app/activity.py`의 걸음 수 MAD/CUSUM·동결·회복 규칙은 그대로 유지하고, `app/baseline.py`가 직전 최대 28개 유효 관측일 기준 다지표 기준선을 추가한다. 지표: 일일 걸음 수, 일일 활동(유효 착용) 시간, 일일 정지 시간, 평균 걸음 간격(양발 번갈아), 걸음 간격 CV, 같은 발 연속 접촉 간격 평균/CV(별도), 좌우 평균 접지 시간, 좌우 접지 시간 비대칭, 뒤꿈치→발볼 이동 시간, 시간대별 활동량(24시간). 값이 없는 지표는 `unconfirmed`/null로 유지한다.
- 결과 상태 `result_status`: 기준선 형성 중, 평소 범위, 활동량 하락 관찰, 급격한 활동량 감소(rapid_drop만), 점진적인 활동량 감소(cumulative_decline만), 안부 확인 필요(혼합/확인 신호), 데이터 부족, 기기 확인 필요(연속 결측 2일+). 기존 `activity_status` 문자열은 호환 유지한다.
- 보행 안정성: 걸음 간격 변동성(`step_interval_cv`), 좌우 접지 비대칭, 뒤꿈치→발볼 이동 시간, 같은 발·양발 번갈아 간격, 좌우 접지 시간 변화를 개인 중앙값·MAD·σ·Modified Z·변화율로 제공. 시연 기준(`demo_thresholds_unvalidated`, Z±2.0/변화±25%)과 실측 미확정 기준(`real_thresholds_unconfirmed`, thresholds_applied null)을 분리하며 질환·낙상 위험을 확정하지 않는다.
- 신규 API(역할 권한 유지): `GET /api/participants/{id}/{baseline|daily|trends|gait-stability|anomalies|observation-status}`. Query `source`, `device_pair_id`, `observation_scope`, `through_date`, `start_date`, `end_date`, `share_token`. 센서 소스에서 기기 쌍이 2개 이상이고 미지정이면 400 `device_pair_required`.
- 실시간→일별 유효 기준은 환경변수 `WALKCARE_DAILY_MIN_VALID_SECONDS`, `WALKCARE_DAILY_MIN_OBSERVED_SPAN_SECONDS`, `WALKCARE_DAILY_MIN_COVERAGE_RATIO`, `WALKCARE_DAILY_OBSERVE_START_HOUR/END_HOUR`로 설정한다. 기본 미설정 상태의 실측 일별 기록은 `insufficient`/`daily_validity_threshold_unconfigured`, `steps=null`이며 짧은 세션을 하루치로 환산하지 않는다. 유효 0걸음과 측정 누락/불충분을 구분한다.

### 13.3 FSR402 ADC 0~4095·포화·IMU 분리
- 하드웨어 확인: FSR402 상한 약 2kgf, ESP32-C3 12bit ADC 0~4095. `pressure_mode="adc"`의 heel/ball은 0~4095만 유효(0·4095 포함, 범위 밖 400 `invalid_sensor_packet`). `normalized` 입력은 ADC 범위검증·보정을 재적용하지 않으며 kgf/체중 환산(`ADC/4095×2kg`)을 하지 않는다.
- 4개 센서(좌우 heel/ball)별 `app/pressure_quality.py` 누적: 원시 ADC min/max/last, 상대 접촉 강도, 상한/하한 도달 횟수, 포화 방향(무부하·착용 보정값으로 increasing/decreasing/unknown 판단), 포화 횟수/비율, 현재·최대 연속 포화 시간, `saturation_quality`, `contact_timing_reliable`, raw_stats(overall/unloaded/light/loaded/walking의 count/min/max/mean/std/근사 백분위). 스냅샷 `pressure_sensors`로 노출.
- 단발성/짧은 포화는 `brief_saturation`(고장 단정 금지, 규칙·지표 계속). 최대 연속 ≥1000ms 또는 비율 ≥10%는 `saturation_suspected`(시연·검증용 잠정 기준)로 해당 발 접촉·해제 시점 신뢰 불가 → 해당 발 걸음 수·접지 시간·같은 발 간격·뒤꿈치→발볼 및 교차 지표(비대칭·양발 번갈아 간격) null, `rule_available=false`, `quality=insufficient`, `model_rule.comparison=unavailable`, `rule_reliability=pressure_saturation_contact_timing_uncertain`.
- IMU 12채널 CNN-LSTM은 압력 포화와 무관하게 기존 조건(착용·연결·보정·IMU 품질)으로 계속 추론한다. 규칙 비교 불가는 모델 불일치(`model_disagreement`/`model_rule_conflict`)로 처리하지 않는다(`model_rule.agreement=null, conflict=false`).
- 검증: `tests/test_3_stage3_extensions.py` 7개, `tests/test_3_pressure_saturation.py` 8개 추가, 전체 **103 passed**. 3단계 그래프 `ml/figures/stage3/01..06*.png`(가상 시연 자료 명시), 결과 `ml/experiments/stage3/stage3_scenarios.json`, 보고서 `ml/reports/stage3_baseline_report.md`.

## 14. 포화 복구·일별 정합성·가상 낙상 시연 계약 (2026-12-18)

### 14.1 압력 포화 현재 상태와 이력 분리
- `app/pressure_quality.py`는 센서별로 현재 상태(`current_saturation_duration_ms`, 최근 10초 `recent_saturation_ratio`, `normal_recovery_ms`, `release_after_saturation`)와 세션 이력(`session_max_saturation_duration_ms`, `cumulative_saturation_count`, `cumulative_saturation_ratio`)을 분리한다. 과거 최대 포화/누적 비율로 현재 신뢰도를 영구 차단하지 않는다.
- 포화가 장시간(≥`saturation_long_ms`, 기본 1000ms) 또는 최근 비율(≥`saturation_ratio_watch`, 기본 0.10, 최소 샘플 수 50)을 넘으면 `saturation_suspected`로 전환한다. 이후 정상 샘플이 `recovery_normal_ms`(기본 3000ms) 이상 연속이고 접촉 해제(상대 강도 ≤ `recovery_release_intensity`, 기본 0.30)를 확인하면 `recovery_state="recovered"`, `recovered_after_saturation=true`, `saturation_quality="recovered"`, `contact_timing_reliable=true`로 복귀한다. 단발 포화는 `brief_saturation`이며 복구 의무 없이 규칙을 유지한다.
- 복구 기준은 `WALKCARE_PRESSURE_*` 환경변수로 설정 가능하며 기본값은 `basis="demo_unvalidated"` 시연용이다. 실제 운영·실측 기준으로 확정하지 않는다.
- `saturation_suspected`/복구 확인 중인 1초 창은 `_process_window`에서 측정 불충분으로 분리한다(접촉 상태 해제, 걸음·보행 특징 미집계). 정상 창만 유효 시간·걸음·분별/시간별/일별 집계·개인 기준선에 반영한다. 포화 중 놓친 걸음은 복원하지 않고, 복구 후 새로운 접촉/걸음부터 다시 집계한다.
- 실시간 스냅샷과 일별 집계는 동일한 창 결과를 사용한다. 전체 포화일은 `valid_seconds=0`으로 `daily_validity`가 `insufficient`, `steps=null`이 되며, 정상 구간이 있는 날은 정상 구간만 보존하고 `pressure_unreliable_seconds`/`insufficient_seconds`에 포화·복구 구간을 분리한다. IMU CNN-LSTM은 압력과 독립적으로 계속 추론한다.
- `pressure_sensors`에 `recovery_state`, `recovered_after_saturation`, `normal_recovery_ms`, `release_after_saturation`, `recent_saturation_ratio`, `cumulative_saturation_count`, `session_max_saturation_duration_ms`, 적용 `config`/`demo_thresholds`를 노출한다.

### 14.2 가상 낙상 의심 시연 이벤트
- 별도 테이블 `fall_events`, `fall_event_history`를 사용하며 `source="simulated_fall"`, `demo_only=true`를 모든 응답에 명시한다. 기존 CNN-LSTM(걷기/서 있기)은 낙상 분류에 사용하지 않고 확률·정확도·위험 점수를 생성하지 않는다. 실제 전화·문자·푸시·119 신고는 실행하지 않는다.
- 기본 대상은 가상 참여자 A. 기존 B의 활동량 감소·상담·보호자 대기 상태(1550걸음, case/consultation)와 완전히 분리하며 `elder_respond()`는 호출하지 않는다.
- 상태: `normal`, `fall_suspected`, `awaiting_elder_check`, `elder_ok`, `elder_help_requested`, `awaiting_guardian_check`, `handed_to_social_worker`, `social_worker_acknowledged`, `completed`. 트리거 시 `fall_suspected` 이력을 남기고 현재 `awaiting_elder_check`로 시작한다.
- 본인 `ok` → `elder_ok`. 본인 `need_help|help_request` → `elder_help_requested` 후 보호자 대기 생략, 즉시 복지사 인계(`elder_help_request`). 본인 미응답 → 공유 동의된 활성 보호자 있으면 `awaiting_guardian_check`, 없으면 즉시 복지사 인계(`elder_timeout_no_guardian`). 보호자 `ok` → `completed`(`guardian_reported_ok`), `request_review|need_help` → 복지사 인계(`guardian_request_review`). 보호자 미응답/공유 중단 → 복지사 인계(`guardian_timeout`/`guardian_unavailable`). 복지사 인계 후 `acknowledge` → `social_worker_acknowledged`, `complete` → `completed`.
- 타이머는 환경변수 `WALKCARE_FALL_ELDER_TIMEOUT_SEC`(기본 15초), `WALKCARE_FALL_GUARDIAN_TIMEOUT_SEC`(기본 20초), `timer_basis="demo_unvalidated"`이며 조회/실시간/응답 시 지연 평가한다.
- API: `POST /api/fall-events`, `GET /api/fall-events/current`, `GET /api/fall-events/{id}`, `GET /api/fall-events/{id}/history`, `POST /api/fall-events/{id}/{elder-response|guardian-response|handoff|acknowledge|complete}`, `POST /api/fall-events/reset`. `/api/realtime`에 역할별 `fall_event`를 추가한다(복지사 participants[], 어르신 루트, 보호자 루트; 없으면 null). `fall_demo.py` CLI로 한 줄 트리거/상태/리셋을 제공한다.
- 중복 트리거는 기존 이벤트 반환(`duplicate:true`), 중복 동일 응답은 `duplicate:true`, 다른 응답은 409, 늦은 응답은 409로 상태를 되돌리지 않는다. 서버 재시작 후 이벤트·이력·타이머 유지. 참여 철회 시 진행 이벤트를 `completed`·`resolution="participation_withdrawn"`·비활성 처리하고 새 트리거/응답을 409로 거부, 보호자 접근을 403으로 차단한다. reset은 활성 이벤트를 종료(`is_active=0`)하고 다음 새 ID 트리거를 준비한다.
- **동시성 계약**: `/api/realtime` 조회에서 호출되는 `_fall_realtime_event()`는 별도 쓰기 트랜잭션(`BEGIN IMMEDIATE`)에서 이벤트를 다시 읽고 지연 타이머를 평가한다. `_fall_advance_timeouts()`·`_fall_handoff_to_sw()`·응답/접수/완료 전이는 `WHERE event_id=? AND is_active=1 AND status=?` 조건부 UPDATE의 rowcount가 1일 때만 상태 변경·이력(`fall_event_history`)·알림(`notifications`)을 같은 트랜잭션에서 저장한다. 이미 다른 요청이 전이했으면 이력·알림을 추가하지 않는다. 본인 응답과 타이머 만료가 동시에 발생하면 `BEGIN IMMEDIATE`로 직렬화되어 먼저 처리된 한쪽만 성공하고 다른 요청은 409 `late_response_ignored`/`response_already_recorded`로 처리된다.
- 전체 테스트 **116 passed** (기존 103 + `tests/test_3_pressure_saturation.py`에 추가한 포화 복구·정합성 5개 + `tests/test_3_fall_events.py` 8개: 기본/타임아웃/권한/CLI 6개 + 동시성 2개). 최종 실행 `.venv/bin/python -m pytest -q` → `116 passed in 27.78s`.

## 15. 팀원 CSV/9칸 samples 변환·검증 계약 (2026-12-18)

- `app/sensor_csv.py` 신규 오프라인 변환 모듈. 기존 서버 라우트·인증·발표 DB·v1 검증기·모델·프론트엔드는 변경하지 않았다.
- 입력: 팀원 CSV `imu`(`t_ms,ax,ay,az,gx,gy,gz`)와 `fsr`(`t_ms,fsr_heel,fsr_ball`)를 UTF-8 BOM과 `#` 주석 처리 후 **행 번호가 아닌 같은 발·같은 기록의 `t_ms`**로 병합한다. 빈칸은 None/결측, 실제 0은 0으로 보존한다. 중복 t_ms, 입력 역순, 한쪽 파일에만 있는 시각, IMU/FSR 필드 결측을 각각 보고한다(중복은 첫 행 유지·나머지 보고, 처리 시 t_ms 정렬).
- 형식: 팀원 9칸 `samples=[t,ax,ay,az,gx,gy,gz,fsr_heel,fsr_ball]` ↔ 서버 v1 11칸 `rows=[rel_ms,heel,ball,null,null,ax,ay,az,gx,gy,gz]`을 `sample9_to_v1_row()`/`v1_row_to_sample9()`로 명시 변환. `t_ms`는 경과 ms이며 `rel_ms = t_ms - floor(t_ms/1000)*1000`(예: 1120→120). 공통 절대 시작 시각(`t0_ms`)이 없으면 임의 생성하지 않는다.
- 메타: `imu_units="mpu6050_lsb"`, `mpu6050_accel_range_g=8`, `mpu6050_gyro_range_dps=500`, `pressure_mode="adc"`. 서버 `transform_packet_rows`에서 가속도 `/4096×9.80665`, 각속도 `/65.5×π/180`을 1회만 변환함을 시험으로 확인했다. `imu_calibrated`는 펌웨어 확인 전 true로 단정하지 않는다. FSR ADC 0~4095, kgf 환산 금지.
- 결측: v1 필수 IMU 칸 null 금지·11칸 규칙은 유지한다. 결측 IMU 행(합성 예시 `t_ms=740`, FSR 5·7 보존)은 v1 변환 불가 행으로 별도 보존하고 0 채움·시간 이동·보간하지 않는다. 1초 묶음별 유효 행 수 49/50/50, 첫 변환 행 `[0,5,2,null,null,130,-49,4026,-13,14,-7]`. 오른발 파일이 없으면 양발 CNN-LSTM 추론·좌우 비대칭·30초 분석은 미실시다.
- 합성 예시 진단: 발볼 FSR ADC 680ms=74(700ms=3), 각속도 크기는 700ms 0.487rad/s→720ms 1.071rad/s로 0.5rad/s 최초 초과(40ms 차). 기존 규칙은 접촉 중에만 각속도를 확인하므로 누락 가능성을 보고하되 문턱값·규칙은 변경하지 않는다.
- 오프라인 검증: 임시 테스트 DB에서 결측 IMU가 포함된 1초(49행)+다음 1초(50행)는 2초 창 미완성으로 `ml_window.valid=false`·추론 보류, 이후 정상 1초가 더해져 100샘플이 확보되면 같은 세션에서 `ml_window.valid=true`·정상 추론으로 복귀함을 확인했다. 이는 합성 예시의 형식·결측 검증이며 실측 학습/평가/발표 DB/기준선에 사용하지 않는다.
- 오프라인 CLI: `.venv/bin/python csv_dry_run.py --imu <imu.csv> --fsr <fsr.csv> --side left` (네트워크·DB·모델 호출 없음). 전체 테스트 **122 passed** (기존 116 + `tests/test_csv_conversion.py` 6).

## 16. 실시간 IMU 2초 입력 창 완전성 계약 (2026-12-18)

- `app/realtime.py`의 `_grid_side()`·`_build_imu_window()`가 최근 샘플 개수(`last 100`)만 보던 방식을 공통 최근 2초 시간 격자 검사로 교체했다. `grid_end = max(left_last,right_last)`, `grid_start = grid_end - 1980ms`, 50Hz 100슬롯(20ms) 기준 양발 모두 각 슬롯에 정확히 1개 유효 샘플이 있어야 `ml_window.valid=true`다.
- 이전 구간 샘플 끌어오기 금지: `grid_start..grid_end`(±8ms jitter tolerance) 밖 샘플은 사용하지 않으므로 정상 2초 후 세 번째 패킷에서 한 행이 빠져도 이전 초의 980ms 샘플로 100개를 채우지 못한다.
- 중복 시각(동일 abs_ms), 중복 슬롯, 미할당 샘플, 누락 슬롯, 비유한 센서값을 각각 검사해 `ml_window.left/right`에 보고한다. 중간 결측·중복·불완전 창은 `valid=false`, `reason="insufficient_window"`, 모델 `prediction_status="hold"`로 보류한다. 임의 0 채움·보간 없음.
- ±8ms 이내 미세 타임스탬프 지터는 슬롯 매칭으로 허용하되, 누락 샘플은 연속 40ms 간격이 되므로 누락 슬롯으로 판정한다. 최신 시각 차 >500ms는 `sensor_missing`, >60ms는 `sensor_sync_mismatch`다.
- 결측이 창에서 빠질 만큼 정상 2초가 새로 쌓이면 같은 세션에서 자동으로 `valid=true`·정상 추론으로 복구된다. 서버 재시작 후에도 저장된 버퍼로 동일한 불완전 판정이 유지된다. 2A 압력 100ms 시간 범위 품질 검사와 ML 100샘플 완전성 검사는 별도로 유지된다.
- 회귀 테스트: `tests/test_3_imu_window_integrity.py` 7개(좌/우/양발 동시 결측, 중복 시각 100개, 미세 지터, 자동 복구, 재시작 유지). 전체 **129 passed** (기존 122 + 7).

## 17. 고정 패킷 시간축·비동기 좌우 수신 계약 (2026-12-18)

- `_build_imu_window()`의 검사 격자를 최신 샘플 시각이 아니라 **좌우 공통 패킷의 `t0_ms`와 50Hz 예정 슬롯**으로 고정한다. 1초 패킷의 정상 종료 슬롯은 `t0_ms+980ms`, 2초 창은 `t0_ms-1000ms ~ t0_ms+980ms`의 100슬롯이다. 양발 마지막 980ms 샘플이 동시에 없어도 격자가 2960ms로 이동해 이전 샘플을 채우지 않는다.
- 타임스탬프 지터는 고정 슬롯과 비교하며 ±8ms 이내는 허용(실제 `abs_ms`는 보존, 격자/샘플 시각을 스냅하지 않음), ±9ms 이상은 불완전 창으로 보류한다. 중간 -5ms·마지막 +5ms 같은 지터도 통과한다.
- 좌우 최신 패킷의 `t0_ms`가 다르면 한쪽 패킷만 도착한 것으로 보고 pending 처리한다. `display.state="pending"`, `pending_inference`에 대기 방향·구간·마감을 제공하고 새 예측을 생성하지 않는다. 같은 `t0_ms`(허용 오차 8ms) 양발 패킷이 확보되면 한 번만 추론하며, 동일 창(`grid_start|grid_end|active_model|calibration|raw_hash`)은 추론 캐시를 재사용해 중복 패킷·재조회·재전송에서 중복 추론하지 않는다.
- 대기 중 직전 정상 예측은 `previous_prediction`으로 `last_measurement_ms`와 함께 보존한다. 허용 대기 시간은 `WALKCARE_REALTIME_PEER_WAIT_MS`(기본 2000ms)로 설정하며 초과 시 `display.state="insufficient"`, `hold_reason="peer_packet_timeout"`, `quality="insufficient"`로 처리한다. 연결 자체가 오래 끊긴 경우는 별도로 `connection_status="offline"`·`display.state="disconnected"`로 구분한다.
- 회귀 테스트: `tests/test_3_async_peer.py` 9개(양발 마지막/첫 샘플 동시 누락, 중간 -5ms·마지막 +5ms, ±8ms 경계, ±9ms 초과, 왼발/오른발 먼저 도착, 비동기 정상 도착·중복 추론 방지, 한쪽 패킷 미도착 대기 초과·연결 끊김 구분). 전체 **138 passed** (기존 129 + 9).

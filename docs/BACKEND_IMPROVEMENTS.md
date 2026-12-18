# 어르신 상태 기록·긴급 도움 요청 분리 — 백엔드 개선 요청서

작성: 2026-12-19 · 대상: 현재 데모 백엔드(`app/`, SQLite) 담당 · 관련 프론트: `static/js/elder.js`

## 1. 문제

현재 데모 백엔드는 어르신 응답 API가 다음 세 가지뿐입니다.

| API | `response_type` | 서버 동작 |
|---|---|---|
| `POST /api/elder/respond` | `ok` | `elder_responses`에 기록. 케이스·인계 없음 |
| `POST /api/elder/respond` | `need_help` | 기록 후 열린 케이스를 `social_worker_confirmed`로 **즉시 인계**하고 복지사 알림 생성 |
| `POST /api/elder/respond` | `help_request` | `need_help`와 동일(즉시 인계) |
| `POST /api/elder/help-request` | (내부적으로 `help_request`) | 즉시 인계 + 복지사 알림 |

- **일반 상태 기록 API가 없습니다.** “몸이 아파요”, “밥을 못 먹었어요”, “잠을 못 잤어요”, “적적해요”, “병원에 가야 해요”를 서버에 남기려면 `need_help`를 쓸 수밖에 없고, `need_help`는 곧바로 복지사 긴급 인계를 일으킵니다.
- `elder_responses` 테이블에는 상태 종류(`sick`, `lonely` 등)를 구분하는 컬럼이 없고 `response_type`과 자유 메시지만 있습니다.
- 복지사 화면(`/api/dashboard`, `/api/cases/{id}`)과 보호자 화면(`/api/guardian/summary`)은 일반 상태 기록을 조회하는 필드가 없습니다. 복지사는 인계된 케이스의 전이 이력(`handoff:elder_help_request`의 `detail.message`)을 통해서만 내용을 볼 수 있습니다.
- `need_help`는 안부 확인 요청에 대한 “도움이 필요해요” 응답과 어르신이 먼저 누르는 도움 요청을 구분하지 못합니다.

## 2. 이번 프론트엔드 조치 (백엔드 무수정)

기존 시연 환경(`app/`, DB)을 유지하면서 `static/js/elder.js`에서 다음과 같이 분리했습니다.

| 어르신 동작 | 프론트 처리 | 서버 호출 |
|---|---|---|
| **괜찮아요** | 바로 전달 | `POST /api/elder/respond` `{response_type:"ok"}` — 인계 없음 |
| **몸이 아파요 / 밥을 못 먹었어요 / 잠을 못 잤어요 / 적적해요 / 병원에 가야 해요** | 하단 확인 시트: “‘○○’ 상태를 선택하셨어요. 담당 복지사에게 도움을 요청할까요?” (취소 버튼에 기본 포커스) | **취소 시 호출 없음.** “도움 요청하기” 선택 시에만 `POST /api/elder/respond` `{response_type:"need_help", message:"<선택 문구>"}` |
| **긴급 도움 요청** (하단 빨간 버튼) | 확인 시트: “긴급 도움을 요청할까요?” + “119 신고가 아니에요. 아주 급하면 119에 전화해 주세요.” | 확인 시 `POST /api/elder/help-request` `{message:"긴급 도움 요청"}` |
| **안부 확인 카드: 네, 괜찮아요** | 바로 전달 | `POST /api/elder/respond` `{response_type:"ok"}` |
| **안부 확인 카드: 도움이 필요해요** | 확인 시트: “도움을 요청할까요?” | 확인 시 `POST /api/elder/respond` `{response_type:"need_help", message:"도움이 필요해요"}` |
| **가상 낙상 시연: 네, 괜찮아요 / 도움이 필요해요** | 시간 제한이 있는 명시적 응답이므로 추가 확인 없이 전달 | `POST /api/fall-events/{id}/elder-response` |

추가로 적용한 오조작 방지·전달 확인:

- 요청 처리 중에는 상태 버튼·긴급 버튼·안부 카드 버튼을 모두 비활성화합니다.
- 같은 요청(같은 종류·같은 문구)을 **10초 안에** 다시 보내면 서버를 호출하지 않고 기존 “전달 완료” 카드를 보여 줍니다. 다른 상태 선택은 막지 않습니다.
- 전달 성공 시 화면 안에 **전달 완료 카드**(제목·“전달 완료” 배지·내용·시각·닫기 버튼)를 표시합니다. 토스트로 하단 긴급 버튼을 가리지 않습니다.
- 취소 시에는 “요청을 보내지 않았어요” 안내만 표시하고 아무것도 전송하지 않습니다.
- 10초 중복 판정은 페이지를 새로고침해도 최근 응답 시각(`/api/elder/overview`의 `my_responses[0].created_at`)으로 복원됩니다.

### 현재 구조의 한계 (백엔드 개선 전까지)

1. **도움 요청 없이 상태만 기록하는 것은 불가능합니다.** 어르신이 “몸이 아파요”를 선택한 뒤 확인 시트에서 취소하면 그 상태는 서버 어디에도 남지 않습니다.
2. 일반 상태를 기록하려면 여전히 `need_help`를 써야 하므로, 기록하는 순간 복지사 인계가 발생합니다.
3. 복지사·보호자 화면에는 일반 상태를 표시할 데이터가 없습니다.
4. `need_help`가 “안부 확인 응답”과 “어르신발 도움 요청”을 구분하지 못합니다.

## 3. 신규 백엔드(v3) 설계와의 정합성

`telescopefish-backend-v3/docs/api-db-spec.md`(12-19 확정)와 `docs/features/09-elder-app.md`(I6·I7)는 이 문제를 이미 다음과 같이 해결하도록 설계되어 있습니다.

- `POST /me/reports` `{kind}` — `kind`: `ok`, `sick`, `no_meal`, `no_sleep`, `lonely`, `hospital`, `sos`
  - `sos`가 아닌 보고는 **기록하고 보여 주기만** 하며 케이스를 만들거나 점수를 바꾸지 않습니다.
  - `sos`는 열린 케이스가 없으면 만들고(`trigger: "sos"`), 있으면 `reasons`에 “긴급 도움 요청을 눌렀음”을 더한 뒤 `escalated`(`escalate_reason: "sos"`)로 바꿉니다. **60초 안에 다시 누르면 새로 만들지 않고 앞의 것을 돌려줍니다.**
  - 안부 요청을 새로 만들지 않으므로 30초를 기다리지 않습니다.
- `elder_reports` 테이블(`id, elder_id, kind, case_id?, created_at`)과 `last_report`(`GET /me/today`, `GET /me/elders`, `GET /elders`, `GET /elders/{id}`), `sos: {created_at, seen}` 필드.
- `last_report`는 오늘(KST) 것만 주고, `sos`는 확인하지 않은 채 날이 바뀌어도 유지됩니다. `sos`가 들어간 케이스가 `consulting`/`closed`가 되면 `seen: true`.
- 보호자 `GET /me/elders` 항목에 `sos`가 포함되고, `seen: false`인 사람이 복지사 목록 맨 앞에 옵니다.
- `kind` 값이 현재 프론트의 6개 상태 버튼과 1:1로 일치합니다(`ok`, `sick`, `no_meal`, `no_sleep`, `lonely`, `hospital` + `sos`).

즉, **v3가 연결되면 일반 상태는 확인 시트 없이 바로 `POST /me/reports`로 기록하고, 긴급만 확인 시트를 거쳐 `kind: "sos"`로 보내는 구조로 전환**할 수 있습니다. v3 서버는 현재 B01(공통·인증)과 B02 일부만 구현되어 있고 `POST /me/reports`(B03)는 아직 스텁입니다.

## 4. 현재 데모 백엔드에 필요한 개선 사항 (v3와 호환되는 최소 변경)

> 원칙: 기존 `/api/elder/respond`, `/api/elder/help-request`, `/api/fall-events/*`는 그대로 두고 아래를 **추가**해 기존 프론트·테스트·시연 DB와 호환을 유지합니다.

### 4-1. 일반 상태 기록 API (필수)

- `POST /api/elder/reports` (또는 `/api/elder/respond`에 `response_type:"status"` + `status_kind` 추가)
- 요청: `{"kind": "ok|sick|no_meal|no_sleep|lonely|hospital", "message": "선택"}` (v3와 동일한 `kind` 값 사용)
- 동작: `elder_reports`에 저장. **케이스 생성·상태 변경·인계·긴급 알림 없음.** 점수·기준선 변화 없음.
- 응답: `{"accepted": true, "report_id": "...", "kind": "sick", "created_at": ISO, "duplicate": false}`
- 같은 날 같은 `kind`를 반복하면 마지막 값 기준으로 조회(이력은 보존).
- `sos`는 이 API에 넣지 않고 별도 4-2로 분리하거나 `kind:"sos"`일 때만 인계 로직을 타게 합니다.

### 4-2. 긴급 도움 요청(SOS) 분리·중복 방지 (필수)

- 기존 `POST /api/elder/help-request`를 유지하되 응답에 `report_id`, `kind:"sos"`, `created_at`, `delivered_to`(복지사 계정, 활성 보호자 계정 또는 null), `duplicate`를 포함.
- **60초 중복 방지**: 같은 참여자의 `sos`가 60초 안에 다시 들어오면 새 행·새 인계·새 알림 없이 기존 결과를 `duplicate: true`로 반환.
- 케이스가 없으면 `trigger:"sos"`로 열고 복지사 확인 단계로 인계, 있으면 기존 케이스에 사유를 더하고 인계(이미 복지사 단계 이상이면 상태 유지).
- 알림: 복지사에게 1건(중복 방지 키 유지), 활성 공유 보호자가 있으면 보호자에게도 1건. 알림 문구에 위치·의료 정보 금지.
- `need_help`(안부 확인 응답)와 `sos`(어르신발 긴급 요청)를 데이터·알림·화면에서 구분.

### 4-3. 조회 API 확장 (필수)

| API | 추가 필드 |
|---|---|
| `GET /api/elder/overview` | `last_report: {kind, message?, created_at} \| null` (오늘 KST 마지막 일반 상태), `sos: {created_at, seen} \| null` (미확인 SOS는 날짜 무관 유지) |
| `GET /api/dashboard` `participants[]` | `last_report`, `sos` — 미확인 SOS 참여자를 목록 맨 앞·강조 |
| `GET /api/cases/{id}` | `elder_reports`(케이스·참여자 최근 상태 기록) 또는 `last_report` |
| `GET /api/guardian/summary` | `last_report`, `sos` (활성 공유·동의 시에만) |
| `GET /api/participants/{id}/...` | 필요 시 `last_report` 포함 |

### 4-4. 복지사·보호자 화면·알림 규칙

- 일반 상태(`sick`, `lonely` 등)는 **긴급 인계·긴급 알림을 만들지 않습니다.** 복지사 “오늘” 목록과 대상자 상세에 “오늘 상태: 몸이 아파요”처럼 표시하고, 보호자 화면에는 동의한 경우에만 최근 상태를 보여 줍니다.
- `sos`만 복지사·보호자에게 즉시 알립니다. 복지사가 케이스를 `consulting`/`closed`로 바꾸면 `sos.seen = true`.
- 알림 종류 예: `elder_report`(일반, 비긴급), `sos`(긴급). 기존 `notifications` 테이블의 `kind` 제약이 있다면 마이그레이션 필요.

### 4-5. 기존 API와의 관계

- `POST /api/elder/respond`의 `ok`는 그대로 유지(안부 확인 응답 겸 괜찮음 기록). `need_help`는 **안부 확인 요청에 대한 응답**으로 의미를 유지하고, 어르신이 먼저 누르는 일반 상태·긴급 요청은 새 API로 분리하는 것을 권장합니다.
- 기존 `fall-events`(가상 낙상 시연)는 별도 기능으로 유지합니다.

## 5. 프론트엔드 전환 계획 (백엔드 개선 후)

1. `static/js/elder.js`의 `sendResponse`에서 일반 상태 5개를 `POST /api/elder/reports`로 바로 전송(확인 시트 제거 또는 “기록됨” 안내만). 취소 개념이 없어져 “상태만 기록”이 가능해집니다.
2. 긴급 도움 요청만 확인 시트 유지 + `kind:"sos"` 전송. 60초 중복 방지는 서버 응답 `duplicate`를 사용.
3. 전달 완료 카드 문구를 “상태를 기록했어요(복지사 화면에 표시)”와 “긴급 도움 요청을 전달했어요”로 구분.
4. 복지사 “오늘” 행·상세와 보호자 화면에 `last_report`/`sos` 표시 추가.
5. 기존 `/api/elder/respond` `need_help`는 안부 확인 카드에서만 사용.

## 6. 수용 기준 (백엔드 개선 완료 판단)

- [ ] “몸이 아파요”를 기록해도 케이스 상태·점수·긴급 알림이 변하지 않는다.
- [ ] “몸이 아파요” 기록이 복지사 오늘 목록과 대상자 상세에 3초 안에 보인다.
- [ ] 긴급 도움 요청은 복지사(와 동의한 보호자)에게 즉시 전달되고, 60초 안 재요청은 새 행·새 알림을 만들지 않는다.
- [ ] `sos`는 복지사가 상담/종결하기 전까지 날짜가 바뀌어도 미확인으로 유지된다.
- [ ] 기존 `ok`/`need_help`/`help_request`/fall-events API와 기존 테스트가 그대로 통과한다.
- [ ] 알림 문구에 위치·의료 정보가 없다.

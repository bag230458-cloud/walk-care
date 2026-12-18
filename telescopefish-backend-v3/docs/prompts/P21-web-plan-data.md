# P21. 계획서 맞춤 1: 예시 서버와 자료

사업수행계획서와 화면을 견준 결과를 예시 데이터 서버에 반영한다. 화면은 다음 작업(P22, P23, P24)이 만든다. 이 작업이 만든 타입과 응답을 세 작업이 동시에 쓰므로 **이름을 명세와 똑같이** 한다.

먼저 읽을 것: `docs/api-db-spec.md`의 '계획서 비교 뒤 추가한 API'와 그 아래 '분류와 후보 형식', `docs/web-mock-data.md` 전체, `data/place-samples.json`, `web/src/api/*.ts`, `web/src/labels.ts`, `web/test/mock.test.ts`.

수정 가능: `web/src/api/**`, `web/src/labels.ts`, `web/src/styles/base.css`(색 변수 두 개만), `web/test/**`

## 할 일

1. **점수**: 어르신 B의 압축 뒤 값을 `docs/web-mock-data.md`의 표(35/11/30/0 = 76, 걸음 1900·1850, 하루 지표)로 바꾼다. 근거 문장의 좌우 접지 시간 차이는 사람마다 하루 자료에서 읽은 값을 쓴다(A 7.4%, B 4.8%).
2. **어르신의 보고**: `POST /me/reports`, `last_report`, `sos` 필드(`/me/today`에는 `last_report`만, `/me/elders`, `/elders`, `/elders/{id}`에는 둘 다). 저장소에 `reports`를 더하고 저장 이름을 `gait-mock-db-5`, `v: 5`로 바꾼다. 긴급 도움의 케이스 규칙은 명세 그대로다. 기다리는 안부 요청이 있는 케이스에 `sos`가 오면 그 요청은 그대로 두고(보호자가 계속 답할 수 있다) 케이스만 `escalated`로 바꾼다. 그 뒤 마감이 지나도 `escalate_reason`을 `no_answer`로 덮어쓰지 않는다. `GET /elders`는 `sos.seen`이 거짓인 사람을 맨 앞에 둔다. `seen`은 그 보고가 가리키는 케이스의 상태로 계산한다.
   - 보호자에게는 자기와 연결된 어르신의 것만, 알림 동의가 있을 때만 준다.
3. **보호자의 지원**: `GET /me/services`, `POST /me/services/{link_id}/request`. `summary`와 `link`는 `data/public-samples.json`의 서비스에서 찾고 시설이면 `null`. `service_links` 항목에 `requested_at`.
4. **추천**: 무료급식소 후보, 시설 거리(`distance_m`, 하버사인, 미터로 반올림), `empty_sources`, 종류 안의 순서(거리 있는 것을 가까운 순으로, 없는 것은 뒤에 원래 순서로). `Recommendation`의 `source` 타입에 `meal`이 들어가고 상담 저장(`services`)에서도 `meal`을 받는다. `PlaceRecommendation.extra`는 `{kind_code, kind_name}`(시설) 또는 `{target, days, time, address}`(급식소)다.
5. **가까운 기관** `GET /places/nearby?elder_id=`(worker): 명세의 형식. 시설 30곳 중 노인복지관·사회복지관·재가노인복지시설과 급식소 3곳을 거리순으로. `kind`는 `facility`, `meal`. `extra`는 위와 같다. 타입 이름은 `NearbyPlace`.
6. **히트맵**: `GET /elders/{id}/heatmap`은 `NOT_FOUND`. 쓰지 않게 된 예시 모양 생성 코드는 지운다.
7. **문구** `labels.ts`: `REPORT: Record<ReportKind, string>`(`괜찮아요`, `몸이 아파요`, `밥 못 먹었어요`, `잠 못 잤어요`, `적적해요`, `병원 가야 해요`, `긴급 도움 요청`), 케이스 이유 `sos` = `긴급 도움 요청`, 넘긴 이유 `sos` = `긴급 도움 요청을 누름`. 이미 있는 이유 사전에 더한다.
8. **색** `base.css`: `--sos`, `--sos-bg`를 `docs/web-design.md` 값으로 더하고 맨 위 주석 표에 적는다.
9. **시험**: 바뀐 값(86 → 76, `level: watch`)을 고치고 다음을 더한다. ① 보고 6종은 케이스와 점수를 바꾸지 않고 네 응답에 보인다 ② `sos`는 케이스 없는 시연자(9번)에게 케이스를 만들고 바로 `escalated`다. 60초 안의 두 번째는 같은 것이다. 안부 요청을 만들지 않는다 ③ 안부 확인 중(`checking`)인 B가 `sos`를 누르면 `escalated`, 이유 `sos`이고 마감이 지나도 그대로다 ④ 상담 저장 → 보호자 `GET /me/services` → 신청 요청 → 케이스의 `requested_at`, 두 번째는 `CONFLICT`, 남의 것은 `FORBIDDEN` ⑤ B의 급식소는 성동종합사회복지관 1,132m, 종로종합사회복지관 1,237m, 종로노인종합복지관 1,594m 순이다(±3m) ⑥ 초기화하면 보고가 사라진다.

예시 데이터의 사람, 처음 케이스, 시간 규칙은 바꾸지 않는다. 케이스나 요청이 시간이 지나기만 해도 새로 생기게 하지 않는다.

## 지킬 것

- `docs/web-design.md`를 처음부터 끝까지 읽고 그대로 따른다. 시안의 사람 이름, 수치는 옮기지 않는다. 우리 화면의 사람은 `어르신 A` 같은 가명이다.
- 이 프롬프트와 문서에 적힌 것 말고는 동작, 다시 읽는 간격, 문구를 바꾸지 않는다. 만들지 않는 것: 회원가입, 숫자 6개 로그인, 알림 설정, 대상자 등록, 조회 이력, 특보 띠, 전화 걸기. 눌러도 아무 일이 없는 버튼을 두지 않는다.
- 새 패키지를 넣지 않는다. 하위 에이전트를 띄우지 않는다. 커밋하지 않는다. 수정 가능 범위 밖의 파일을 바꿔야 하면 바꾸지 말고 보고에 적는다.
- 화면에 들어올 때의 움직임은 처음 한 번만이다. 몇 초마다 다시 읽을 때 `key`가 바뀌어 다시 움직이면 안 된다.
- 360px, 390px, 768px, 1280px, 1440px에서 옆으로 넘치지 않는다. `.sr`은 표에 직접 붙이지 않는다.

## 확인과 보고

`npm run build`와 `npm test`가 통과해야 한다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다. 바꾼 파일과 내용을 짧게, 명령의 실제 출력 끝부분, 확인하지 못한 것을 보고한다.

# 05. 공공데이터 수집

- **목표**: 공공데이터를 받아 DB에 저장하고, 저장한 자료만 조회하게 한다.
- **먼저 끝나야 할 작업**: 00
- **사람이 준비할 것**: API마다 활용신청이 승인됐는지 확인하고 `DATA_GO_KR_KEY`를 로컬 `.env`에 넣는다. 각 API의 요청 주소와 항목은 프롬프트 P12에 적어 두었다. 미리 받은 응답은 `data/samples/`에 있다.
- **모델**: DeepSeek V4.1 Flash 1214
- **보낼 프롬프트**: [P12](../prompts/P12-server-public-data.md). 이 문서와 다르면 P12를 따른다
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `CLAUDE.md`의 "공공데이터와 AI 에이전트" 앞부분
  - `docs/api-db-spec.md`의 "캐시 조회 경로", `GET /weather/alerts` 형식, "공공데이터·에이전트" 테이블
  - `docs/service-matching.md`의 "확인한 자료", "남은 일"
  - `data/build_samples.py`, `data/public-samples.json` (이미 받아 둔 자료의 모양)
- **수정 가능**: `server/app/welfare/**`, `server/tests/test_welfare.py`, `data/samples/**`

## 만들 것

1. 원천별 수집 함수: 중앙부처 복지서비스, 지자체 복지서비스, 사회서비스 제공기관, 사회복지시설, 무료급식소, 기상특보. XML은 JSON으로 바꿔 저장한다.
2. **먼저 받을 것**: `data/service-matching.json`에 있는 서비스 8개의 지원 대상·신청 방법 원문, 중구 시설 30곳의 주소와 전화.
3. `POST /admin/cache/refresh`: 원천 하나씩 다시 받는다. 실패하면 이미 저장한 자료를 지우지 않는다. 다시 받아도 `places.id`가 바뀌지 않는다. 제공기관은 전국 16만 건을 훑어야 해서 서버 명령으로 따로 받는다.
4. `GET /welfare/services`, `/welfare/services/{id}`, `/places/nearby`, `/weather/alerts`와 `README`에 약속한 조회 함수.
5. 받은 응답을 `data/samples/`에 저장한다. 인증키가 들어간 주소는 저장하지 않는다. 키가 없거나 호출에 실패하면 이 파일을 `cache: "sample"`로 넣는다.

**중앙부처 API는 하루 100건 제한이 있다.** 개발 중에는 저장한 응답으로 시험하고, 테스트에서 실제 API를 부르지 않는다. 특보만 10분마다 새로 받는다.

시설에 좌표가 없으면 `lat`, `lng`를 `null`로 두고 어림잡아 채우지 않는다.

## 하지 않을 것

추천 규칙, LLM 호출, 민간 자원(`resource`).

## 확인

```bash
cd server && python -m pytest tests/test_welfare.py -q
```

- [ ] 인터넷과 인증키 없이도 조회 경로 4개가 `cache: "sample"`로 답한다.
- [ ] 모든 응답에 `cache`와 `fetched_at`이 있다.
- [ ] 지원 대상 문장이 원문과 글자까지 같다.
- [ ] 로그와 오류 응답에 인증키가 나오지 않는다.
- [ ] 좌표가 없는 시설은 `distance_m: null`이고 결과에서 빠지지 않는다.

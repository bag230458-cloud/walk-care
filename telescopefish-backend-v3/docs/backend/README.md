# 백엔드 개발 문서

현재 상태: 설계·작업서·프롬프트 작성 완료. 서버 코드·실제 DB·배포는 아직 만들지 않았다.

사용자 요청 순서는 **DB부터 설계하고, 그 설계를 기반으로 7개 기능 모듈을 DeepSeek로 구현**하는 것이다. 먼저 [DB 설계 v3](database-design.md)를 읽는다. B01 안에서도 DB 마이그레이션·제약 검증을 끝낸 다음 서버·인증을 구현한다.

## 기준과 변경 범위

1. 프로젝트 규칙은 `CLAUDE.md`를 따른다.
2. API 경로·JSON은 `docs/api-db-spec.md`가 기준이다. 최신 프론트 요구는 P14·P10·P11·P15에 P21~P24를 적용한 내용이며 `docs/features/`, `docs/web-mock-data.md`로 교차 확인한다.
3. 확정한 Supabase PostgreSQL·RAG·업무 updated_at과 DB 확장은 [DB 설계 v3](database-design.md), [결정 기록](decisions.md), [수집 품질](data-quality.md)에 있다. API 명세의 DB 절도 동기화했다. B01은 문서를 대조하고 DB부터 구현한다. 공개 API 모양은 유지한다.
4. `docs/architecture.html`의 Next.js·Vercel·Supabase Auth·스마트폰 센서는 이전 설계다. 현재 서버는 FastAPI, DB는 Supabase PostgreSQL이다.
5. 현재 `web/`은 이전 시험 구현이다. 서버가 옛 `deadline_min`, `gait_score` 등에 맞춰 최신 계약을 되돌리면 안 된다. 프론트 연결 수정은 별도 작업으로 남긴다.
6. 이 묶음은 새 백엔드 실행 기준이다. 이전 P04~P09·P12·P13·P16과 tasks/00~10은 참고로 보존하며 새 프롬프트와 섞어 보내지 않는다. 보낸 프롬프트 원문은 수정하지 않는다.

## 확정한 운영 구조

브라우저 → FastAPI(Render) → Supabase PostgreSQL(care_app). 기존 4역할·API·보호자 우선 흐름을 유지한다. 동 중심 기반 직선거리, 업무 updated_at, wear_min/valid/missing_reason을 적용한다. 가입·초대·기관 관리·coverage_pct·증분 조회·벡터 검색은 이번 범위에서 추가하지 않는다.

[압축본 사용 안내](package-readme.md)에 ZIP 구성과 실행 전 확인 사항이 있다. 32개는 최종 테이블 수이며 B01의 세 마이그레이션과 모듈별 테스트로 단계적으로 만든다.

## 7개 모듈

| 번호 | 개발 작업서 | DeepSeek용 프롬프트 | 핵심 책임 |
| --- | --- | --- | --- |
| B01 | [DB·서버 기반·인증](modules/01-database-foundation.md) | [B01](../prompts/backend/B01-database-foundation.md) | 32개 테이블, 마이그레이션, 공용 기반, 로그인 |
| B02 | [대상자·조회](modules/02-elder-queries.md) | [B02](../prompts/backend/B02-elder-queries.md) | 화면 응답, 권한별 투영, 수집 상태, 출처 선택 |
| B03 | [케이스·안부·긴급 요청](modules/03-cases-checkins.md) | [B03](../prompts/backend/B03-cases-checkins.md) | 사건 중복, 자동 요청, 무응답, 늦은 답, SOS |
| B04 | [상담·연계·신청 요청](modules/04-consults-links.md) | [B04](../prompts/backend/B04-consults-links.md) | 상담 저장, 연계 상태, 보호자 요청, 종결 |
| B05 | [보행·분석](modules/05-gait-analysis.md) | [B05](../prompts/backend/B05-gait-analysis.md) | 수신, 개인 학습, 기준선, 점수, 위험 사건 |
| B06 | [공공데이터·RAG](modules/06-public-rag.md) | [B06](../prompts/backend/B06-public-rag.md) | 캐시, 원문·청크 색인, 검색, 근거 기반 설명 |
| B07 | [재생·시연·알림·통합](modules/07-demo-notifications-integration.md) | [B07](../prompts/backend/B07-demo-notifications-integration.md) | 공개 재생, 압축, 동의, outbox, Push, API 통합 |

## 실행 순서

첫 실행은 차례대로 진행한다. 번호는 기능 구분이며 실행 순서는 의존성을 따른다.

`B01 DB → B01 서버·인증 → B02 → B03 → B05 → B06 → B04 → B07`

```mermaid
flowchart LR
    DB[B01 DB·제약 검증] --> BASE[B01 서버·인증]
    BASE --> B02[B02 조회]
    B02 --> B03[B03 케이스·안부]
    B03 --> B05[B05 보행·분석]
    B05 --> B06[B06 공공데이터·RAG]
    B06 --> B04[B04 상담·연계]
    B04 --> B07[B07 재생·알림·통합]
```

선행 모듈을 fake로 바꿨다면 해당 결과는 단위 검증이다. 실제 연결 전에는 전체 흐름 완료라고 보고하지 않는다. B07에서 내부 업무 서비스의 fake를 제거한 API 통합 흐름을 검증한다. 외부 LLM·Push·공공 API는 자동 통합 테스트에서도 네트워크 fake를 사용하며, 실제 서비스 연동은 별도 표시한다.

## 공통 구현 계약

- `server/app/<module>/router.py`는 HTTP, `service.py`는 업무 로직, `jobs.py`는 `JOBS = [(초, 함수)]`다. 공용 main/core는 B01만 소유한다.
- 서비스는 호출자가 전달한 conn의 트랜잭션을 임의로 커밋하지 않는다. 주기 작업은 시작 직후에도 실행하며 예외·중복 실행을 격리한다.
- 기존 `docs/tasks/README.md`의 함수 이름·인자는 보존한다. 추가 계약은 B02 selected_source, B03 transition_case, B06 rag 내부 검색이다.
- DB에 source·시각·고유 제약을 저장한다. API에서 null을 0으로 채우거나 출처를 합치지 않는다.
- 미구현 stub은 성공값을 돌려주지 않는다. 완료 모듈에 남은 stub은 영향 경로를 보고한다.
- 파일 소유권을 지키고 남의 변경을 되돌리지 않는다. API 변경은 이유·호환 영향을 먼저 보고한다.
- B01이 고정한 패키지 외에 임의 의존성을 추가하지 않는다. BM25·청크 처리는 표준 라이브러리를 쓴다.
- 실제 개인정보·자격증명을 프롬프트/로그에 넣지 않는다. 실제 기관 신청과 연락은 수행하지 않는다.

## RAG 완료 조건

`공공 원문 캐시 → 버전 있는 문서·청크 → 후보·지역 한정 BM25 검색 → 검색 근거를 포함한 LLM 입력 → ID·인용 검증 → 실행·검색 근거 저장`

고정 추천 목록을 LLM에 붙이는 것만으로 완료 처리하지 않는다. 기대 청크의 Recall@5를 검증하고 실제 청크·원문·조회 시각을 DB에 남긴다. RAG 검색 순위가 자격 판정이나 화면의 시설 추천 순위가 되지 않게 한다.

이번 기본 구현은 어휘 검색 기반 RAG다. 임베딩·벡터 검색은 구현했다고 주장하지 않으며, 확장 시 모델·차원·인프라·평가를 별도로 정한다. 프론트 응답에는 기존 cited_from을 유지한다.

## DeepSeek에 전달

1. `opencode models`에서 지급 크레딧에 연결된 OpenRouter DeepSeek 모델 ID를 확인한다. 과거 문서 모델명이 현재 제공된다고 가정하지 않는다.
2. 모듈마다 새 세션을 열어 프롬프트 파일 **전체**를 전달한다.

```bash
opencode run -m '<확인한 OpenRouter DeepSeek 모델 ID>' --title 'B01-database-foundation' \
  "$(cat docs/prompts/backend/B01-database-foundation.md)"
```

3. 실제 테스트 결과와 파일을 확인한 뒤 다음 세션으로 진행한다. 코드가 없는데 다음 작업을 완료 처리하지 않는다.
4. `docs/prompts/README.md` 방식으로 세션을 내보내고 아래 상태를 갱신한다. 재요청은 새 프롬프트 파일로 기록한다.

## 검증 단계

| 단계 | 증거 |
| --- | --- |
| DB | 실제 PostgreSQL의 32개 업무 테이블·재실행·FK·고유 제약·동시성 테스트 |
| 모듈 | 각 작업서의 pytest와 compileall 실제 출력 |
| 서버 통합 | 보행/압축→자동 요청→응답/마감→RAG→상담→연계→종결, 재시작 복구 |
| 프론트 연결 | VITE_USE_MOCK=0, 최신 프론트 빌드·존재하는 테스트. 테스트 스크립트가 없으면 없다고 보고 |
| 장비·휴대폰 | 실제 센서·공개 원본·Push·HTTPS를 직접 확인한 항목만 통과 |

문서 작성 시점에는 위 실행 검증을 하지 않았다. 문서의 링크·모듈 책임·DB 설계 일관성만 검토했다.

## 세션 상태

| 모듈 | 상태 | 세션 기록 | 실제 검증·남은 일 |
| --- | --- | --- | --- |
| B01 | 보내기 전 | | |
| B02 | 보내기 전 | | |
| B03 | 보내기 전 | | |
| B04 | 보내기 전 | | |
| B05 | 보내기 전 | | |
| B06 | 보내기 전 | | |
| B07 | 보내기 전 | | |

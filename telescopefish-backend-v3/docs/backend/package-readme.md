# ZIP 사용 안내

이 묶음은 **DB 설계·7개 모듈 작업서·DeepSeek 구현 프롬프트와 필요한 참고 자료**다. 백엔드 서버 코드, DB 접속정보, 실제 배포본은 포함하지 않는다. 함께 들어 있는 web/ml/data 코드는 기존 참고 자료이며 최신 문서보다 우선하지 않는다.

## 먼저 읽을 순서

1. [개발 안내](README.md)
2. [확정한 결정](decisions.md)
3. [DB 설계 v3](database-design.md), [수집 품질](data-quality.md)
4. [B01 개발 작업서](modules/01-database-foundation.md)
5. [B01 전체 프롬프트](../prompts/backend/B01-database-foundation.md)

루트 START_HERE.md가 이 안내로 연결된다. ZIP을 풀면 경로 구조가 유지되므로 프로젝트 루트에서 모델을 실행한다. 기존 저장소에 적용할 때는 다른 작업을 덮어쓰지 말고 변경된 문서를 검토해 반영한다. 참고 web/로 최신 프론트를 덮어쓰지 않는다.

## 묶음 구조

| 위치 | 내용 |
| --- | --- |
| START_HERE.md | 시작 안내와 실행 순서 |
| CLAUDE.md, AGENTS.md | 저장소 작업 규칙 |
| docs/backend/ | 설계 v3·결정 기록·수집 품질·작업서7개 |
| docs/prompts/backend/ | 실행할 DeepSeek 프롬프트7개 |
| docs/api-db-spec.md | 기존 API와 v3 DB 계약 |
| docs/features/, docs/tasks/, docs/prompts/ | 기능·구형 작업서·프론트/원천 API 참고. 구형 프롬프트는 새로 실행하지 않음 |
| docs/web-design.md, web-mock-data.md, gait-signals.md, service-matching.md | 프론트·분석·추천 규칙 |
| data/ | 공개 응답 샘플·매칭 규칙·가상 자료 |
| web/, ml/ | 현재 저장소의 참고 코드. 프론트 재작성 요청이 아님 |
| PACKAGE_MANIFEST.json | 포함 파일의 크기와 SHA-256 |

PDF/HWP 원문, .env·자격증명, .git·.orca, node_modules, 빌드 결과, 과거 세션 대화 로그는 제외한다. 과거 README가 링크하는 세션 로그·제외된 원문 문서는 이 묶음에서 열리지 않는 것이 정상이다. 새 설계와 7개 작업서·프롬프트의 링크는 모두 포함한다.

## 실행

`B01 DB → B01 서버·인증 → B02 → B03 → B05 → B06 → B04 → B07`

모듈마다 별도 DeepSeek 세션을 사용한다. opencode models에서 실제 지급 크레딧에 연결된 OpenRouter DeepSeek 모델 ID를 확인한 뒤 파일 전체를 전달한다. DB 생성·검증 전에 다음 모듈을 완료 처리하지 않는다.

```bash
opencode run -m '<확인한 OpenRouter DeepSeek 모델 ID>' --title 'B01-database-foundation' \
  "$(cat docs/prompts/backend/B01-database-foundation.md)"
```

## 인수 기준

- DB는 care_app의32개 업무 테이블과 schema_migrations. B01이 실제 PostgreSQL에서 제약·재실행·updated_at을 검증한다.
- Supabase 비밀번호와 키는 서버 환경변수로만 준비한다. 문서 작성 단계에서 프로젝트 생성·자격증명 입력을 실행하지 않았다.
- 자동 테스트의 외부 LLM·공공 API·Push는 fake다. 실제 연동·휴대폰·장비 확인은 별도로 기록한다.
- 최종 목표는 B의 압축→자동 보호자 요청→응답/무응답→RAG 추천→상담→연계→종결이다.
- 기존 테스트 스크립트나 프론트 경로가 참고 문서와 다르면 실제 차이를 보고하고 성공을 지어내지 않는다.

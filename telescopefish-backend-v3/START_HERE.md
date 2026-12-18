# 백엔드 개발 묶음 v3

합의한 DB 설계·7개 모듈 작업서·DeepSeek 프롬프트입니다. 백엔드 구현과 실제 DB 생성은 아직 하지 않았습니다.

1. [개발 안내](docs/backend/README.md)
2. [설계 결정](docs/backend/decisions.md), [DB 설계](docs/backend/database-design.md)
3. [수집 품질 계약](docs/backend/data-quality.md)
4. [B01 작업서](docs/backend/modules/01-database-foundation.md)
5. [DeepSeek B01 프롬프트](docs/prompts/backend/B01-database-foundation.md)
6. [ZIP 상세 안내](docs/backend/package-readme.md)

실행 순서: B01 DB → B01 서버·인증 → B02 → B03 → B05 → B06 → B04 → B07.

기준: Supabase PostgreSQL + FastAPI, care_app 스키마, 기존 API·4역할·보호자 우선 유지, 업무 updated_at, 기존 수집 품질 필드, BM25 RAG.

B01 파일 전체를 별도 DeepSeek 세션에 전달합니다. 과거 P번호 프롬프트는 참고용입니다. 참고 web/ 소스로 최신 프론트를 덮어쓰지 마세요. 실제 자격증명·PDF/HWP·세션 대화 로그는 제외했습니다.

PACKAGE_MANIFEST.json에 포함 파일의 SHA-256을 기록했습니다. 파일 무결성·설계/명세 일치·새 문서 링크만 검사했으며 실제 PostgreSQL·Supabase·LLM·Push 실행 검증은 수행하지 않았습니다.

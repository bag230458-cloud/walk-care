# 어르신 B 실제 서버 시연 데이터 (2026-12-19 05:37 KST 기준)

## 현재 시연 DB(`care_app`) 최초 상태 — 승인 전

- 사례: `elder_id=2`(어르신 B), `case_id=6`, `agent_run_id=8`, `recommendation_revision=1`
- 진입: `GET /api/v1/elders` → 어르신 B `open_case_id: 6` → `GET /api/v1/cases/6/recommendations`(복지사)
- 일별 활동(가상): `source='virtual'` 30일, 28일 평소 패턴(중앙값 4,000·MAD 400) + 최근 2일 1,900·1,850걸음(2026-12-18·19). `analysis.recompute` 실제 계산 결과 `trend='sudden_drop'`, `change_date=2026-12-18`, `score=None`, `score_range=50~65`, `level_range=low~watch`, `weights_version='demo-1'`. 기존 이용 이력 `급식·돌봄 지원`이 미확인이라 복지 공백을 15~30점 범위로 표시.
- 추천 14건 모두 `review_status='pending'`:
  - 서비스 4건
    - `141` `WLF00003191` 노인맞춤돌봄서비스 — `excluded`(장기요양등급 있음 예시 사실과 중복) · 인용 3개 · 승인 불가
    - `142` `WLF00001155` 노인일자리 및 사회활동 지원사업 — `first` · 인용 3개 · 승인 가능
    - `143` `WLF00006237` 안부살핌 우편서비스 사업 — `first` · 인용 1개 · 승인 가능
    - `144` `WLF00005567` 정신건강 심리상담 바우처사업 — `check` · 인용 1개 · 승인 가능
  - 시설·급식 10건(`145`~`154`, facility 7 + meal 3)
- 모든 서비스 인용은 실제 `rag_chunks.content`의 200자 이하 부분문자열과 일치하며 서비스별 1~3개다. 출처·조회 시각은 `cited_from`에 저장.
- 외부 생성형 AI 호출 없음: `llm='skipped'`, `answer=null`, `note='설명 없이 규칙으로 고른 결과입니다'`. 규칙+RAG 검색 기반 추천.
- 보호자1 승인 전 `GET /me/recommendations` → 0건. 9번 시연자 데이터 0건.

## 발표/검증 순서

1. 복지사 화면 AI 추천 검토에서 `142` 승인(+사유·보호자 안내), `143` 반려, `144` 보류, `141` 보류(제외).
2. 보호자1(별도 브라우저) 화면에서 승인된 `142` 1건만 표시 확인 → 서비스 상세에서 `신청 도움 요청` 1회.
3. 복지사 `신청 도움 요청` 화면에서 요청 확인 및 `신청 진행 시작` 단계 변경.
- 새로고침·재로그인 후 서버 상태 유지. 같은 항목 재신청은 409.

## 백업·복원

- 변경 전 백업: `v3_runtime/backups/v3_demo_before_rag_scoring_20261219-053334.dump`
- 기존 승인 전 백업: `v3_runtime/backups/v3_demo_backup_...` 목록 참조. 검증 후 `care_app`은 승인 전 pending 상태로 유지.
- 시드/재생성 도구: `server/tools/seed_virtual_demo.py`(elder 2만 대상, 승인/요청 이력이 있으면 중단).

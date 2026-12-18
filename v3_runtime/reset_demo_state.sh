#!/bin/bash
# 발표 전 시연 상태 초기화 (로컬 v3 런타임 전용)
# - 케이스 6(어르신 B 활동량 급감 예시)의 추천 검토 이력·보호자 신청 도움 요청만 삭제하고
#   추천 항목을 모두 '검토 대기(pending)'로 되돌린다.
# - 대상자·동의·위치·공공데이터·케이스·에이전트 실행은 유지한다.
# - 추천 검토 이력/요청 이력은 append-only 트리거가 걸려 있어, 로컬 초기화 중에만 잠시 비활성화한다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/v3_runtime/env.sh"
CASE_ID="${DEMO_CASE_ID:-6}"
DB_NAME="${DEMO_DB_NAME:-$V3_DB_NAME}"

"$PGBIN/psql" -h 127.0.0.1 -p "$PGPORT" -U postgres -d "$DB_NAME" -v ON_ERROR_STOP=1 -v case_id="$CASE_ID" <<'SQL'
BEGIN;
ALTER TABLE care_app.recommendation_review_events DISABLE TRIGGER recommendation_review_events_immutable;
ALTER TABLE care_app.guardian_service_request_events DISABLE TRIGGER guardian_request_events_immutable;
DELETE FROM care_app.guardian_service_request_events
 WHERE request_id IN (
   SELECT r.id FROM care_app.guardian_service_requests r
   JOIN care_app.recommendation_items i ON i.id = r.recommendation_item_id
   WHERE i.case_id = :case_id
 );
DELETE FROM care_app.guardian_service_requests
 WHERE recommendation_item_id IN (SELECT id FROM care_app.recommendation_items WHERE case_id = :case_id);
DELETE FROM care_app.recommendation_review_events
 WHERE recommendation_item_id IN (SELECT id FROM care_app.recommendation_items WHERE case_id = :case_id);
UPDATE care_app.recommendation_items SET review_status = 'pending' WHERE case_id = :case_id;
ALTER TABLE care_app.recommendation_review_events ENABLE TRIGGER recommendation_review_events_immutable;
ALTER TABLE care_app.guardian_service_request_events ENABLE TRIGGER guardian_request_events_immutable;
COMMIT;
SELECT 'reset case ' || :case_id AS result,
       count(*) FILTER (WHERE review_status = 'pending') AS pending,
       count(*) FILTER (WHERE review_status = 'approved') AS approved
  FROM care_app.recommendation_items WHERE case_id = :case_id;
SQL

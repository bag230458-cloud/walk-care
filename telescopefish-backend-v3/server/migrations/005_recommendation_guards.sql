-- 005_recommendation_guards.sql: guard review/request visibility and cross-channel duplicate requests

ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS recommendation_current_revision integer NOT NULL DEFAULT 0
    CHECK (recommendation_current_revision >= 0);

UPDATE agent_runs ar
SET recommendation_current_revision = COALESCE(
    (SELECT max(ri.recommendation_revision) FROM recommendation_items ri WHERE ri.agent_run_id = ar.id),
    0
);

CREATE OR REPLACE FUNCTION apply_recommendation_review() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    reviewer_role text;
    item_record recommendation_items%ROWTYPE;
BEGIN
    IF NEW.action = 'approved' THEN
        SELECT * INTO item_record FROM recommendation_items WHERE id = NEW.recommendation_item_id FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'recommendation item not found' USING ERRCODE = '23503';
        END IF;
        IF item_record.group_name = 'excluded' THEN
            RAISE EXCEPTION 'excluded service cannot be approved' USING ERRCODE = '23514';
        END IF;
        IF COALESCE(item_record.data_confidence->>'level', '') <> 'high' THEN
            RAISE EXCEPTION 'insufficient data confidence for approval' USING ERRCODE = '23514';
        END IF;
    END IF;
    SELECT role INTO reviewer_role FROM users WHERE id = NEW.reviewer_id;
    IF reviewer_role IS DISTINCT FROM 'worker' THEN
        RAISE EXCEPTION 'only worker can review recommendations' USING ERRCODE = '23514';
    END IF;
    UPDATE recommendation_items SET review_status = NEW.action WHERE id = NEW.recommendation_item_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'recommendation item not found' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION enforce_guardian_service_request() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    item_record recommendation_items%ROWTYPE;
    latest_action text;
    is_linked boolean;
    consent_granted boolean;
    is_current boolean;
BEGIN
    SELECT * INTO item_record FROM recommendation_items WHERE id = NEW.recommendation_item_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'recommendation item not found' USING ERRCODE = '23503';
    END IF;
    IF item_record.review_status <> 'approved' THEN
        RAISE EXCEPTION 'only approved recommendations can be requested' USING ERRCODE = '23514';
    END IF;
    IF item_record.group_name = 'excluded' THEN
        RAISE EXCEPTION 'excluded recommendation cannot be requested' USING ERRCODE = '23514';
    END IF;
    IF COALESCE(item_record.data_confidence->>'level', '') <> 'high' THEN
        RAISE EXCEPTION 'insufficient data confidence for request' USING ERRCODE = '23514';
    END IF;
    SELECT action INTO latest_action
    FROM recommendation_review_events
    WHERE recommendation_item_id = item_record.id
    ORDER BY reviewed_at DESC, id DESC
    LIMIT 1;
    IF latest_action IS DISTINCT FROM 'approved' THEN
        RAISE EXCEPTION 'latest recommendation review is not approved' USING ERRCODE = '23514';
    END IF;
    IF NEW.case_id <> item_record.case_id OR NEW.elder_id <> item_record.elder_id THEN
        RAISE EXCEPTION 'request does not match recommendation elder/case' USING ERRCODE = '23514';
    END IF;
    SELECT EXISTS (
        SELECT 1
        FROM agent_runs ar
        JOIN cases c ON c.id = ar.case_id
        WHERE ar.id = item_record.agent_run_id
          AND c.elder_id = item_record.elder_id
          AND ar.recommendation_current_revision = item_record.recommendation_revision
          AND ar.id = (
              SELECT ar2.id
              FROM agent_runs ar2 JOIN cases c2 ON c2.id = ar2.case_id
              WHERE c2.elder_id = item_record.elder_id
              ORDER BY ar2.created_at DESC, ar2.id DESC
              LIMIT 1
          )
    ) INTO is_current;
    IF NOT is_current THEN
        RAISE EXCEPTION 'recommendation is no longer current' USING ERRCODE = '23514';
    END IF;
    SELECT EXISTS (
        SELECT 1 FROM guardians WHERE elder_id = NEW.elder_id AND user_id = NEW.guardian_user_id
    ) INTO is_linked;
    IF NOT is_linked THEN
        RAISE EXCEPTION 'guardian is not linked to this elder' USING ERRCODE = '23514';
    END IF;
    SELECT granted INTO consent_granted
    FROM consents
    WHERE elder_id = NEW.elder_id AND scope = 'guardian_alert'
    ORDER BY changed_at DESC, id DESC
    LIMIT 1;
    IF consent_granted IS NOT TRUE THEN
        RAISE EXCEPTION 'guardian_alert consent is not granted' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM service_links sl
        JOIN cases c ON c.id = sl.case_id
        WHERE c.elder_id = item_record.elder_id
          AND (sl.requested_at IS NOT NULL OR sl.status IN ('applied', 'linked'))
          AND (
              (item_record.kind = 'service' AND sl.source = item_record.source AND sl.service_id = item_record.service_id)
              OR (item_record.kind = 'place' AND sl.place_id = item_record.place_id)
          )
    ) THEN
        RAISE EXCEPTION 'duplicate request exists in consultation service_links' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION prevent_service_link_duplicate_request() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    elder_id_value integer;
BEGIN
    IF NEW.requested_at IS NULL AND NEW.status NOT IN ('applied', 'linked') THEN
        RETURN NEW;
    END IF;
    SELECT elder_id INTO elder_id_value FROM cases WHERE id = NEW.case_id;
    IF EXISTS (
        SELECT 1
        FROM guardian_service_requests gsr
        JOIN recommendation_items ri ON ri.id = gsr.recommendation_item_id
        WHERE gsr.elder_id = elder_id_value
          AND (
              (ri.kind = 'service' AND ri.source = NEW.source AND ri.service_id = NEW.service_id)
              OR (ri.kind = 'place' AND ri.place_id = NEW.place_id)
          )
    ) THEN
        RAISE EXCEPTION 'duplicate request exists in recommendation guardian requests' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER service_links_request_guard
    BEFORE INSERT OR UPDATE ON service_links
    FOR EACH ROW EXECUTE FUNCTION prevent_service_link_duplicate_request();

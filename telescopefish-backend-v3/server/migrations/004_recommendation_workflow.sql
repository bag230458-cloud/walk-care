-- 004_recommendation_workflow.sql: recommendation review workflow, guardian requests, consented location

-- 1. Extend consent scopes for smartphone location consent (existing rows/history preserved).
ALTER TABLE consents DROP CONSTRAINT IF EXISTS consents_scope_check;
ALTER TABLE consents ADD CONSTRAINT consents_scope_check
    CHECK (scope IN ('gait', 'guardian_alert', 'location'));

-- 2. Immutable recommendation result snapshots per AI run/revision.
CREATE TABLE recommendation_items (
    id bigserial PRIMARY KEY,
    agent_run_id integer NOT NULL REFERENCES agent_runs(id),
    case_id integer NOT NULL REFERENCES cases(id),
    elder_id integer NOT NULL REFERENCES elders(id),
    recommendation_revision integer NOT NULL DEFAULT 1 CHECK (recommendation_revision >= 1),
    kind text NOT NULL CHECK (kind IN ('service', 'place')),
    source text NOT NULL CHECK (source IN ('central', 'local', 'provider', 'facility', 'meal')),
    service_id text,
    place_id integer REFERENCES places(id),
    name text NOT NULL,
    reason text,
    summary text,
    group_name text NOT NULL CHECK (group_name IN ('first', 'check', 'excluded')),
    group_reason text,
    eligibility jsonb,
    apply text,
    contact text,
    link text,
    usage text,
    facility_group text,
    subtype text,
    distance_m integer,
    extra_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    cited_from jsonb NOT NULL,
    evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
    data_confidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    activity_changes jsonb NOT NULL DEFAULT '[]'::jsonb,
    necessity jsonb NOT NULL DEFAULT '{}'::jsonb,
    recommendation_version text NOT NULL,
    snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    generated_at timestamptz NOT NULL,
    review_status text NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'approved', 'held', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((service_id IS NOT NULL) <> (place_id IS NOT NULL)),
    CHECK ((kind = 'service' AND service_id IS NOT NULL) OR (kind = 'place' AND place_id IS NOT NULL)),
    CHECK (
        (kind = 'service' AND source IN ('central', 'local'))
        OR (kind = 'place' AND source IN ('provider', 'facility', 'meal'))
    )
);
CREATE UNIQUE INDEX uq_recommendation_items_run_service
    ON recommendation_items(agent_run_id, recommendation_revision, source, service_id)
    WHERE service_id IS NOT NULL;
CREATE UNIQUE INDEX uq_recommendation_items_run_place
    ON recommendation_items(agent_run_id, recommendation_revision, place_id)
    WHERE place_id IS NOT NULL;
CREATE INDEX idx_recommendation_items_case ON recommendation_items(case_id, generated_at DESC, id DESC);
CREATE INDEX idx_recommendation_items_elder ON recommendation_items(elder_id, review_status);

-- 3. Append-only review history; trigger copies latest action into recommendation_items.review_status.
CREATE TABLE recommendation_review_events (
    id bigserial PRIMARY KEY,
    recommendation_item_id bigint NOT NULL REFERENCES recommendation_items(id),
    action text NOT NULL CHECK (action IN ('approved', 'held', 'rejected')),
    reviewer_id integer NOT NULL REFERENCES users(id),
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    guardian_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (action <> 'approved' OR (guardian_message IS NOT NULL AND btrim(guardian_message) <> ''))
);
CREATE INDEX idx_review_events_item ON recommendation_review_events(recommendation_item_id, reviewed_at DESC, id DESC);

CREATE FUNCTION apply_recommendation_review() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    reviewer_role text;
BEGIN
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
CREATE TRIGGER recommendation_review_apply
    AFTER INSERT ON recommendation_review_events
    FOR EACH ROW EXECUTE FUNCTION apply_recommendation_review();

CREATE FUNCTION prevent_history_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'history table is append-only' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER recommendation_review_events_immutable
    BEFORE UPDATE OR DELETE ON recommendation_review_events
    FOR EACH ROW EXECUTE FUNCTION prevent_history_mutation();

-- 4. Guardian service request lifecycle (help request -> application -> institution confirmed -> service started).
CREATE TABLE guardian_service_requests (
    id bigserial PRIMARY KEY,
    recommendation_item_id bigint NOT NULL UNIQUE REFERENCES recommendation_items(id),
    case_id integer NOT NULL,
    elder_id integer NOT NULL,
    guardian_user_id integer NOT NULL REFERENCES users(id),
    status text NOT NULL DEFAULT 'help_requested'
        CHECK (status IN ('help_requested', 'application_in_progress', 'institution_confirmed', 'service_started')),
    help_requested_at timestamptz NOT NULL DEFAULT now(),
    application_started_at timestamptz,
    institution_confirmed_at timestamptz,
    service_started_at timestamptz,
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (case_id, elder_id) REFERENCES cases(id, elder_id),
    CHECK (
        (status = 'help_requested' AND application_started_at IS NULL AND institution_confirmed_at IS NULL AND service_started_at IS NULL)
        OR (status = 'application_in_progress' AND application_started_at IS NOT NULL AND institution_confirmed_at IS NULL AND service_started_at IS NULL)
        OR (status = 'institution_confirmed' AND application_started_at IS NOT NULL AND institution_confirmed_at IS NOT NULL AND service_started_at IS NULL)
        OR (status = 'service_started' AND application_started_at IS NOT NULL AND institution_confirmed_at IS NOT NULL AND service_started_at IS NOT NULL)
    )
);
CREATE INDEX idx_guardian_service_requests_elder ON guardian_service_requests(elder_id, created_at DESC, id DESC);

CREATE TABLE guardian_service_request_events (
    id bigserial PRIMARY KEY,
    request_id bigint NOT NULL REFERENCES guardian_service_requests(id),
    status text NOT NULL CHECK (status IN ('help_requested', 'application_in_progress', 'institution_confirmed', 'service_started')),
    actor_user_id integer NOT NULL REFERENCES users(id),
    note text,
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_guardian_request_events_request ON guardian_service_request_events(request_id, occurred_at, id);

CREATE FUNCTION enforce_guardian_service_request() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    item_record recommendation_items%ROWTYPE;
    latest_action text;
    is_linked boolean;
    consent_granted boolean;
BEGIN
    SELECT * INTO item_record FROM recommendation_items WHERE id = NEW.recommendation_item_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'recommendation item not found' USING ERRCODE = '23503';
    END IF;
    IF item_record.review_status <> 'approved' THEN
        RAISE EXCEPTION 'only approved recommendations can be requested' USING ERRCODE = '23514';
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
    RETURN NEW;
END;
$$;
CREATE TRIGGER guardian_service_requests_approval_guard
    BEFORE INSERT OR UPDATE ON guardian_service_requests
    FOR EACH ROW EXECUTE FUNCTION enforce_guardian_service_request();

CREATE FUNCTION log_guardian_request_event() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    actor_id integer;
BEGIN
    actor_id := NULLIF(current_setting('app.actor_user_id', true), '')::integer;
    IF actor_id IS NULL THEN
        IF TG_OP = 'INSERT' THEN
            actor_id := NEW.guardian_user_id;
        ELSE
            actor_id := COALESCE(NEW.guardian_user_id, OLD.guardian_user_id);
        END IF;
    END IF;
    IF TG_OP = 'INSERT' THEN
        INSERT INTO guardian_service_request_events(request_id, status, actor_user_id, note, occurred_at)
        VALUES (NEW.id, NEW.status, actor_id, NEW.note, NEW.help_requested_at);
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO guardian_service_request_events(request_id, status, actor_user_id, note, occurred_at)
        VALUES (NEW.id, NEW.status, actor_id, NEW.note, now());
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER guardian_service_requests_log
    AFTER INSERT OR UPDATE OF status ON guardian_service_requests
    FOR EACH ROW EXECUTE FUNCTION log_guardian_request_event();

CREATE TRIGGER guardian_request_events_immutable
    BEFORE UPDATE OR DELETE ON guardian_service_request_events
    FOR EACH ROW EXECUTE FUNCTION prevent_history_mutation();

-- 5. Smartphone consented location snapshots (not exposed to LLM/RAG; consent withdrawal deletes rows).
CREATE TABLE elder_locations (
    id bigserial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    lat numeric(9, 6) NOT NULL CHECK (lat >= -90 AND lat <= 90),
    lng numeric(9, 6) NOT NULL CHECK (lng >= -180 AND lng <= 180),
    accuracy_m integer CHECK (accuracy_m IS NULL OR (accuracy_m >= 0 AND accuracy_m <= 1000)),
    source text NOT NULL CHECK (source IN ('phone')),
    consent_id integer NOT NULL REFERENCES consents(id),
    captured_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (expires_at > captured_at)
);
CREATE INDEX idx_elder_locations_elder ON elder_locations(elder_id, captured_at DESC, id DESC);
CREATE INDEX idx_elder_locations_expires ON elder_locations(expires_at);

CREATE FUNCTION validate_location_consent() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    consent_record consents%ROWTYPE;
BEGIN
    SELECT * INTO consent_record FROM consents WHERE id = NEW.consent_id;
    IF NOT FOUND OR consent_record.elder_id <> NEW.elder_id
       OR consent_record.scope <> 'location' OR consent_record.granted IS NOT TRUE THEN
        RAISE EXCEPTION 'active location consent required' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER elder_locations_consent_guard
    BEFORE INSERT OR UPDATE ON elder_locations
    FOR EACH ROW EXECUTE FUNCTION validate_location_consent();

CREATE FUNCTION cleanup_locations_on_consent_revoke() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.scope = 'location' AND NEW.granted IS FALSE THEN
        DELETE FROM elder_locations WHERE elder_id = NEW.elder_id;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER consents_location_revoke_cleanup
    AFTER INSERT ON consents
    FOR EACH ROW EXECUTE FUNCTION cleanup_locations_on_consent_revoke();

-- 001_init.sql: 26 business tables for care_app (v3)
-- Executed by app/core/migrate.py inside a per-version transaction with search_path set to the target schema.

CREATE TABLE users (
    id serial PRIMARY KEY,
    role text NOT NULL CHECK (role IN ('worker', 'guardian', 'elder', 'admin')),
    username text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    display_name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE elders (
    id serial PRIMARY KEY,
    alias text NOT NULL,
    birth_year integer,
    sex text,
    region_code text NOT NULL,
    dong text NOT NULL,
    lat numeric,
    lng numeric,
    worker_id integer NOT NULL REFERENCES users(id),
    user_id integer UNIQUE REFERENCES users(id),
    virtual_history jsonb NOT NULL DEFAULT '[]'::jsonb,
    is_demo boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((lat IS NULL) = (lng IS NULL))
);
CREATE INDEX idx_elders_worker_region ON elders(worker_id, region_code);

CREATE TABLE guardians (
    elder_id integer NOT NULL REFERENCES elders(id),
    user_id integer NOT NULL REFERENCES users(id),
    relation text NOT NULL,
    priority integer NOT NULL DEFAULT 1 CHECK (priority > 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (elder_id, user_id)
);
CREATE INDEX idx_guardians_user_elder ON guardians(user_id, elder_id);

CREATE TABLE consents (
    id serial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    scope text NOT NULL CHECK (scope IN ('gait', 'guardian_alert')),
    granted boolean NOT NULL,
    changed_by integer NOT NULL REFERENCES users(id),
    changed_at timestamptz NOT NULL
);
CREATE INDEX idx_consents_elder_scope_changed ON consents(elder_id, scope, changed_at DESC, id DESC);

CREATE TABLE access_logs (
    id bigserial PRIMARY KEY,
    user_id integer NOT NULL REFERENCES users(id),
    action text NOT NULL,
    target_type text NOT NULL,
    target_id integer NOT NULL,
    at timestamptz NOT NULL,
    ip text
);
CREATE INDEX idx_access_logs_target_at ON access_logs(target_type, target_id, at);

CREATE TABLE devices (
    device_id text PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    side text NOT NULL CHECK (side IN ('L', 'R')),
    fw text,
    key_hash text NOT NULL,
    last_seen_at timestamptz,
    last_boot bigint,
    last_seq integer,
    last_rssi integer,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (elder_id, side)
);

CREATE TABLE gait_batches (
    id bigserial PRIMARY KEY,
    device_id text NOT NULL REFERENCES devices(device_id),
    boot bigint NOT NULL,
    seq integer NOT NULL CHECK (seq >= 1),
    t0_ms bigint NOT NULL,
    clock text NOT NULL CHECK (clock IN ('ntp', 'uptime')),
    hz integer NOT NULL CHECK (hz = 50),
    samples jsonb NOT NULL,
    events jsonb NOT NULL,
    alert jsonb,
    received_at timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz,
    UNIQUE (device_id, boot, seq)
);
CREATE INDEX idx_gait_batches_device_t0 ON gait_batches(device_id, t0_ms);
CREATE INDEX idx_gait_batches_received_at ON gait_batches(received_at);

CREATE TABLE ingest_receipts (
    device_id text NOT NULL REFERENCES devices(device_id),
    boot bigint NOT NULL,
    seq integer NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, boot, seq)
);

CREATE TABLE gait_profiles (
    elder_id integer NOT NULL REFERENCES elders(id),
    version text NOT NULL,
    window_s integer NOT NULL CHECK (window_s > 0),
    sides jsonb NOT NULL,
    stand jsonb NOT NULL,
    features jsonb NOT NULL,
    n_windows integer NOT NULL CHECK (n_windows > 0),
    recorded_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (elder_id, version, window_s)
);
CREATE INDEX idx_gait_profiles_elder_window_created ON gait_profiles(elder_id, window_s, created_at DESC);

CREATE TABLE step_cycles (
    id bigserial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    side text NOT NULL CHECK (side IN ('L', 'R')),
    source text NOT NULL CHECK (source IN ('slipper', 'replay')),
    heel_at timestamptz NOT NULL,
    ball_at timestamptz,
    toe_off_at timestamptz,
    stance_ms integer CHECK (stance_ms IS NULL OR stance_ms >= 0),
    stride_ms integer CHECK (stride_ms IS NULL OR stride_ms >= 0),
    heel_to_ball_ms integer CHECK (heel_to_ball_ms IS NULL OR heel_to_ball_ms >= 0),
    peak_heel integer CHECK (peak_heel IS NULL OR peak_heel BETWEEN 0 AND 4095),
    peak_ball integer CHECK (peak_ball IS NULL OR peak_ball BETWEEN 0 AND 4095),
    UNIQUE (elder_id, side, source, heel_at)
);
CREATE INDEX idx_step_cycles_elder_source_heel ON step_cycles(elder_id, source, heel_at);

CREATE TABLE minute_stats (
    elder_id integer NOT NULL REFERENCES elders(id),
    minute timestamptz NOT NULL,
    side text NOT NULL CHECK (side IN ('L', 'R')),
    source text NOT NULL CHECK (source IN ('slipper', 'replay')),
    steps integer CHECK (steps IS NULL OR steps >= 0),
    still_s integer CHECK (still_s IS NULL OR (still_s >= 0 AND still_s <= 60)),
    worn boolean,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (elder_id, minute, side, source)
);
CREATE INDEX idx_minute_stats_elder_source_minute ON minute_stats(elder_id, source, minute);

CREATE TABLE daily_metrics (
    elder_id integer NOT NULL REFERENCES elders(id),
    date date NOT NULL,
    source text NOT NULL CHECK (source IN ('slipper', 'replay', 'virtual')),
    valid boolean NOT NULL,
    steps integer CHECK (steps IS NULL OR steps >= 0),
    active_min integer CHECK (active_min IS NULL OR active_min >= 0),
    still_max_min integer CHECK (still_max_min IS NULL OR still_max_min >= 0),
    night_still_min integer CHECK (night_still_min IS NULL OR night_still_min >= 0),
    stance_diff_pct numeric CHECK (stance_diff_pct IS NULL OR stance_diff_pct >= 0),
    stride_diff_pct numeric CHECK (stride_diff_pct IS NULL OR stride_diff_pct >= 0),
    stride_cv_pct numeric CHECK (stride_cv_pct IS NULL OR stride_cv_pct >= 0),
    heel_to_ball_ms integer CHECK (heel_to_ball_ms IS NULL OR heel_to_ball_ms >= 0),
    load_ratio_lr numeric CHECK (load_ratio_lr IS NULL OR load_ratio_lr >= 0),
    gait_changed boolean,
    gait_out integer CHECK (gait_out IS NULL OR gait_out >= 0),
    gait_valid integer CHECK (gait_valid IS NULL OR gait_valid >= 0),
    wear_min integer CHECK (wear_min IS NULL OR wear_min >= 0),
    missing_reason jsonb,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (elder_id, date, source),
    CHECK (gait_out IS NULL OR gait_valid IS NULL OR gait_out <= gait_valid)
);
CREATE INDEX idx_daily_metrics_elder_source_date ON daily_metrics(elder_id, source, date DESC);

CREATE TABLE baselines (
    elder_id integer NOT NULL REFERENCES elders(id),
    source text NOT NULL CHECK (source IN ('slipper', 'replay', 'virtual')),
    metric text NOT NULL,
    as_of date NOT NULL,
    median numeric,
    mad numeric CHECK (mad IS NULL OR mad >= 0),
    n_valid_days integer NOT NULL CHECK (n_valid_days >= 0),
    status text NOT NULL CHECK (status IN ('forming', 'ready')),
    cusum numeric,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (elder_id, source, metric, as_of)
);

CREATE TABLE care_scores (
    id serial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    source text NOT NULL CHECK (source IN ('slipper', 'replay', 'virtual')),
    computed_at timestamptz NOT NULL,
    score integer CHECK (score IS NULL OR (score >= 0 AND score <= 100)),
    level text CHECK (level IS NULL OR level IN ('low', 'watch', 'high')),
    trend text NOT NULL CHECK (trend IN ('forming', 'stable', 'sudden_drop', 'gradual_decline')),
    change_date date,
    activity_pts numeric,
    stability_pts numeric,
    gap_pts numeric,
    env_pts numeric,
    evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
    missing jsonb NOT NULL DEFAULT '[]'::jsonb,
    weights_version text NOT NULL,
    UNIQUE (id, elder_id)
);
CREATE INDEX idx_care_scores_elder_source_computed ON care_scores(elder_id, source, computed_at DESC, id DESC);

CREATE TABLE cases (
    id serial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    trigger text NOT NULL CHECK (trigger IN ('sudden_drop', 'gradual_decline', 'threshold', 'posture', 'edge_alert', 'manual', 'sos')),
    score_id integer,
    status text NOT NULL CHECK (status IN ('candidate', 'checking', 'escalated', 'consulting', 'closed')),
    assignee_id integer NOT NULL REFERENCES users(id),
    opened_at timestamptz NOT NULL,
    closed_at timestamptz,
    outcome text CHECK (outcome IS NULL OR outcome IN ('linked', 'stable', 'declined')),
    reasons jsonb NOT NULL DEFAULT '[]'::jsonb,
    escalated_at timestamptz,
    escalate_reason text CHECK (escalate_reason IS NULL OR escalate_reason IN ('no_guardian', 'no_consent', 'consent_withdrawn', 'no_answer', 'needs_help', 'no_contact', 'sos')),
    facts jsonb NOT NULL DEFAULT '{"ltc_grade":"unknown","lives_alone":"unknown","low_income":"unknown"}'::jsonb,
    need_type text CHECK (need_type IS NULL OR need_type IN ('mobility', 'outing', 'unstable', 'steady')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, elder_id),
    FOREIGN KEY (score_id, elder_id) REFERENCES care_scores(id, elder_id),
    CONSTRAINT cases_closed_consistent CHECK (
        (status = 'closed' AND closed_at IS NOT NULL)
        OR (status <> 'closed' AND closed_at IS NULL AND outcome IS NULL)
    ),
    CONSTRAINT cases_facts_valid CHECK (
        jsonb_typeof(facts) = 'object'
        AND COALESCE(facts->>'ltc_grade', '') IN ('yes', 'no', 'unknown')
        AND COALESCE(facts->>'lives_alone', '') IN ('yes', 'no', 'unknown')
        AND COALESCE(facts->>'low_income', '') IN ('yes', 'no', 'unknown')
    )
);
CREATE UNIQUE INDEX idx_cases_one_open_per_elder ON cases(elder_id) WHERE status <> 'closed';
CREATE INDEX idx_cases_assignee_status_opened ON cases(assignee_id, status, opened_at);

CREATE TABLE checkins (
    id serial PRIMARY KEY,
    case_id integer NOT NULL,
    elder_id integer NOT NULL,
    target_user_id integer NOT NULL REFERENCES users(id),
    sent_at timestamptz NOT NULL,
    deadline_at timestamptz NOT NULL,
    answered_at timestamptz,
    result text CHECK (result IS NULL OR result IN ('ok', 'needs_help', 'no_contact', 'no_answer', 'cancelled')),
    note text CHECK (note IS NULL OR char_length(note) <= 200),
    requested_by text NOT NULL CHECK (requested_by IN ('server', 'worker')),
    late_result text CHECK (late_result IS NULL OR late_result IN ('ok', 'needs_help', 'no_contact')),
    late_note text CHECK (late_note IS NULL OR char_length(late_note) <= 200),
    late_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (case_id, elder_id) REFERENCES cases(id, elder_id),
    CHECK (deadline_at > sent_at),
    CHECK (result IS NOT NULL OR answered_at IS NULL),
    CHECK ((late_result IS NULL) = (late_at IS NULL)),
    CHECK (late_note IS NULL OR late_result IS NOT NULL),
    CHECK (late_result IS NULL OR result IS NOT NULL)
);
CREATE UNIQUE INDEX idx_checkins_one_pending_case ON checkins(case_id) WHERE result IS NULL;
CREATE INDEX idx_checkins_pending_deadline ON checkins(deadline_at) WHERE result IS NULL;
CREATE INDEX idx_checkins_target_sent ON checkins(target_user_id, sent_at DESC);

CREATE TABLE consults (
    id serial PRIMARY KEY,
    case_id integer NOT NULL REFERENCES cases(id),
    worker_id integer NOT NULL REFERENCES users(id),
    held_at timestamptz NOT NULL,
    summary text NOT NULL CHECK (btrim(summary) <> ''),
    decision text NOT NULL CHECK (decision IN ('link', 'monitor', 'false_alarm', 'no_need')),
    next_action text,
    next_date date
);
CREATE INDEX idx_consults_case_held ON consults(case_id, held_at DESC, id DESC);

CREATE TABLE welfare_services (
    source text NOT NULL CHECK (source IN ('central', 'local')),
    service_id text NOT NULL,
    region_code text,
    name text NOT NULL,
    summary text,
    target text,
    detail jsonb NOT NULL DEFAULT '{}'::jsonb,
    cache text NOT NULL CHECK (cache IN ('live', 'sample')),
    fetched_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, service_id)
);
CREATE INDEX idx_welfare_services_region_source ON welfare_services(region_code, source);

CREATE TABLE places (
    id serial PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('provider', 'facility', 'meal')),
    name text NOT NULL,
    address text,
    lat numeric,
    lng numeric,
    phone text,
    source_id text NOT NULL,
    extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    cache text NOT NULL CHECK (cache IN ('live', 'sample')),
    fetched_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (kind, source_id),
    CHECK ((lat IS NULL) = (lng IS NULL))
);
CREATE INDEX idx_places_kind_lat_lng ON places(kind, lat, lng);

CREATE TABLE weather_alerts (
    id serial PRIMARY KEY,
    region_code text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('cold', 'heat')),
    level text NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz,
    fetched_at timestamptz NOT NULL,
    cache text NOT NULL CHECK (cache IN ('live', 'sample')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (ends_at IS NULL OR ends_at > starts_at)
);
CREATE INDEX idx_weather_alerts_region_starts ON weather_alerts(region_code, starts_at);

CREATE TABLE cache_status (
    source text PRIMARY KEY CHECK (source IN ('central', 'local', 'provider', 'facility', 'meal', 'weather')),
    cache text NOT NULL CHECK (cache IN ('live', 'sample')),
    count integer NOT NULL CHECK (count >= 0),
    fetched_at timestamptz NOT NULL,
    error text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE service_links (
    id serial PRIMARY KEY,
    case_id integer NOT NULL REFERENCES cases(id),
    consult_id integer NOT NULL REFERENCES consults(id),
    source text NOT NULL CHECK (source IN ('central', 'local', 'provider', 'facility', 'meal')),
    service_id text,
    place_id integer REFERENCES places(id),
    name text NOT NULL,
    status text NOT NULL CHECK (status IN ('proposed', 'applied', 'rejected', 'linked')),
    requested_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (source, service_id) REFERENCES welfare_services(source, service_id),
    CONSTRAINT service_links_exactly_one_target CHECK (
        (service_id IS NOT NULL AND place_id IS NULL AND source IN ('central', 'local'))
        OR (service_id IS NULL AND place_id IS NOT NULL AND source IN ('provider', 'facility', 'meal'))
    )
);
CREATE UNIQUE INDEX idx_service_links_case_service ON service_links(case_id, source, service_id) WHERE service_id IS NOT NULL;
CREATE UNIQUE INDEX idx_service_links_case_place ON service_links(case_id, place_id) WHERE place_id IS NOT NULL;

CREATE TABLE elder_reports (
    id serial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    kind text NOT NULL CHECK (kind IN ('ok', 'sick', 'no_meal', 'no_sleep', 'lonely', 'hospital', 'sos')),
    case_id integer,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (case_id, elder_id) REFERENCES cases(id, elder_id)
);
CREATE INDEX idx_elder_reports_elder_created ON elder_reports(elder_id, created_at DESC, id DESC);
CREATE INDEX idx_elder_reports_sos ON elder_reports(elder_id, created_at DESC) WHERE kind = 'sos';

CREATE TABLE notifications (
    id serial PRIMARY KEY,
    user_id integer NOT NULL REFERENCES users(id),
    kind text NOT NULL CHECK (kind IN ('checkin_request', 'checkin_answer', 'checkin_no_answer', 'checkin_late', 'case_escalated')),
    title text NOT NULL,
    body text NOT NULL,
    case_id integer REFERENCES cases(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at timestamptz,
    dedup_key text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, dedup_key)
);
CREATE INDEX idx_notifications_user_created ON notifications(user_id, created_at DESC, id DESC);
CREATE INDEX idx_notifications_user_read ON notifications(user_id, read_at);

CREATE TABLE push_subscriptions (
    id serial PRIMARY KEY,
    user_id integer NOT NULL REFERENCES users(id),
    endpoint text NOT NULL UNIQUE,
    p256dh text NOT NULL,
    auth text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_push_subscriptions_user ON push_subscriptions(user_id);

CREATE TABLE agent_runs (
    id serial PRIMARY KEY,
    case_id integer NOT NULL REFERENCES cases(id),
    requested_by integer NOT NULL REFERENCES users(id),
    question text,
    answer text,
    recommendations jsonb NOT NULL DEFAULT '[]'::jsonb,
    unconfirmed jsonb NOT NULL DEFAULT '[]'::jsonb,
    tool_calls jsonb NOT NULL DEFAULT '[]'::jsonb,
    model text,
    classification jsonb NOT NULL,
    facts jsonb NOT NULL,
    llm text NOT NULL CHECK (llm IN ('ok', 'skipped', 'timeout', 'invalid')),
    input_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_agent_runs_case_created ON agent_runs(case_id, created_at DESC, id DESC);
CREATE INDEX idx_agent_runs_case_input_hash ON agent_runs(case_id, input_hash);

-- Common updated_at trigger: only real business column changes advance updated_at.
CREATE FUNCTION touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW) - 'updated_at') IS DISTINCT FROM (to_jsonb(OLD) - 'updated_at') THEN
        NEW.updated_at := statement_timestamp();
    ELSE
        NEW.updated_at := OLD.updated_at;
    END IF;
    RETURN NEW;
END;
$$;

DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'users', 'elders', 'guardians', 'devices', 'minute_stats', 'daily_metrics',
        'baselines', 'cases', 'checkins', 'service_links', 'notifications',
        'push_subscriptions', 'welfare_services', 'places', 'weather_alerts',
        'cache_status', 'agent_runs'
    ] LOOP
        EXECUTE format('CREATE TRIGGER set_updated_at BEFORE UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION touch_updated_at()', t);
    END LOOP;
END;
$$;

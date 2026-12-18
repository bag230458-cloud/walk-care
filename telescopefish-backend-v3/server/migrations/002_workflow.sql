-- 002_workflow.sql: 3 workflow business tables

CREATE TABLE case_events (
    id bigserial PRIMARY KEY,
    case_id integer NOT NULL,
    elder_id integer NOT NULL,
    source text CHECK (source IS NULL OR source IN ('slipper', 'replay', 'virtual')),
    event_key text NOT NULL,
    trigger text NOT NULL CHECK (trigger IN ('sudden_drop', 'gradual_decline', 'threshold', 'posture', 'edge_alert', 'manual', 'sos')),
    "text" text NOT NULL,
    occurred_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (case_id, elder_id) REFERENCES cases(id, elder_id),
    UNIQUE (elder_id, event_key)
);
CREATE INDEX idx_case_events_case_occurred ON case_events(case_id, occurred_at, id);

CREATE TABLE demo_runs (
    id serial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    kind text NOT NULL CHECK (kind IN ('timeline', 'replay')),
    dataset text,
    subject text,
    speed numeric,
    seconds_per_day numeric,
    started_at timestamptz NOT NULL,
    next_tick_at timestamptz,
    virtual_date date,
    day integer NOT NULL DEFAULT 0,
    total_days integer NOT NULL,
    status text NOT NULL CHECK (status IN ('running', 'completed', 'stopped', 'failed')),
    stopped_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX idx_demo_runs_one_running ON demo_runs(elder_id, kind) WHERE status = 'running';
CREATE INDEX idx_demo_runs_status_next_tick ON demo_runs(status, next_tick_at);

CREATE TABLE notification_outbox (
    id bigserial PRIMARY KEY,
    notification_id integer NOT NULL UNIQUE REFERENCES notifications(id),
    status text NOT NULL CHECK (status IN ('pending', 'processing', 'sent', 'failed', 'skipped')),
    attempts integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL,
    locked_at timestamptz,
    completed_at timestamptz,
    last_error text,
    delivery_state jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_notification_outbox_pending ON notification_outbox(available_at, id) WHERE status = 'pending';

DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['demo_runs', 'notification_outbox'] LOOP
        EXECUTE format('CREATE TRIGGER set_updated_at BEFORE UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION touch_updated_at()', t);
    END LOOP;
END;
$$;

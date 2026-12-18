-- 006_fall_events.sql: real-time fall-suspicion events and response state machine

CREATE TABLE fall_events (
    id bigserial PRIMARY KEY,
    elder_id integer NOT NULL REFERENCES elders(id),
    case_id integer REFERENCES cases(id),
    event_key text NOT NULL,
    source text NOT NULL CHECK (source IN ('slipper', 'replay')),
    status text NOT NULL DEFAULT 'awaiting_elder'
        CHECK (status IN ('awaiting_elder', 'awaiting_guardian', 'escalated', 'resolved')),
    detected_at timestamptz NOT NULL DEFAULT now(),
    impact_at timestamptz NOT NULL,
    last_detected_at timestamptz NOT NULL DEFAULT now(),
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    thresholds jsonb NOT NULL DEFAULT '{}'::jsonb,
    quality jsonb NOT NULL DEFAULT '{}'::jsonb,
    elder_response text CHECK (elder_response IS NULL OR elder_response IN ('ok', 'help')),
    elder_responded_at timestamptz,
    guardian_response text CHECK (guardian_response IS NULL OR guardian_response IN ('ok', 'help', 'no_contact')),
    guardian_responded_at timestamptz,
    escalated_at timestamptz,
    escalation_reason text,
    resolved_at timestamptz,
    resolved_by integer REFERENCES users(id),
    resolution_note text,
    rag_status text NOT NULL DEFAULT 'not_requested'
        CHECK (rag_status IN ('not_requested', 'ok', 'failed')),
    rag_error text,
    rag_checked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (elder_id, event_key)
);

CREATE UNIQUE INDEX idx_fall_events_one_active_per_elder
    ON fall_events(elder_id) WHERE status <> 'resolved';
CREATE INDEX idx_fall_events_elder_detected
    ON fall_events(elder_id, detected_at DESC, id DESC);

CREATE TRIGGER set_updated_at BEFORE UPDATE ON fall_events
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

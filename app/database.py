"""SQLite 스키마와 연결 관리."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path(os.environ.get("WALKCARE_DB", "data/presentation.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK(role IN ('social_worker', 'elder', 'guardian')),
    display_name TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    participant_id TEXT,
    sort_order INTEGER NOT NULL DEFAULT 100
);

CREATE TABLE IF NOT EXISTS participants (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    is_virtual INTEGER NOT NULL DEFAULT 1,
    participation_consent INTEGER NOT NULL DEFAULT 0,
    sharing_consent INTEGER NOT NULL DEFAULT 0,
    sharing_revoked_at TEXT,
    sharing_expired_at TEXT,
    withdrawn_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS social_worker_assignments (
    account_id TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    PRIMARY KEY (account_id, participant_id)
);

CREATE TABLE IF NOT EXISTS guardian_links (
    guardian_account_id TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    share_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    PRIMARY KEY (guardian_account_id, participant_id)
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS device_pairs (
    id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL,
    label TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS observation_days (
    participant_id TEXT NOT NULL,
    device_pair_id TEXT NOT NULL,
    observation_scope TEXT NOT NULL,
    source TEXT NOT NULL,
    date TEXT NOT NULL,
    scheduled INTEGER NOT NULL DEFAULT 1,
    steps INTEGER,
    quality TEXT NOT NULL CHECK(quality IN ('valid', 'missing', 'insufficient', 'not_scheduled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (participant_id, device_pair_id, observation_scope, source, date)
);

CREATE TABLE IF NOT EXISTS observation_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id TEXT NOT NULL,
    device_pair_id TEXT NOT NULL,
    observation_scope TEXT NOT NULL,
    source TEXT NOT NULL,
    date TEXT NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    actor_account_id TEXT,
    reason TEXT,
    corrected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY,
    dedup_key TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    observation_scope TEXT NOT NULL,
    source TEXT NOT NULL,
    cause TEXT NOT NULL CHECK(cause IN ('activity_decline', 'device_missing')),
    device_pair_id TEXT NOT NULL,
    status TEXT NOT NULL,
    is_open INTEGER NOT NULL DEFAULT 1,
    trigger_date TEXT NOT NULL,
    review_required INTEGER NOT NULL DEFAULT 0,
    review_reason TEXT,
    opened_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT,
    recontact_planned_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS cases_one_open_per_key
ON cases(dedup_key) WHERE is_open = 1;

CREATE TABLE IF NOT EXISTS activity_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    device_pair_id TEXT NOT NULL,
    observation_scope TEXT NOT NULL,
    source TEXT NOT NULL,
    observation_date TEXT NOT NULL,
    cause TEXT NOT NULL,
    rule TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    deactivated_at TEXT,
    deactivation_reason TEXT,
    UNIQUE(case_id, device_pair_id, observation_date, rule)
);

CREATE TABLE IF NOT EXISTS case_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT NOT NULL,
    event TEXT NOT NULL,
    actor_account_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor_account_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS guardian_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    guardian_account_id TEXT NOT NULL,
    response_type TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(case_id, guardian_account_id)
);

CREATE TABLE IF NOT EXISTS consultations (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL UNIQUE,
    author_account_id TEXT NOT NULL,
    consultation_text TEXT NOT NULL,
    desired_support TEXT NOT NULL DEFAULT '',
    recontact_date TEXT,
    service_usage_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK(service_usage_status IN ('unknown', 'currently_using', 'not_using')),
    recommendation_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS consultation_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consultation_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    editor_account_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(consultation_id, version)
);

CREATE TABLE IF NOT EXISTS welfare_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    evidence_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    service_id TEXT,
    org_id TEXT,
    snapshot_json TEXT NOT NULL,
    attached_by TEXT NOT NULL,
    attached_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(case_id, evidence_key)
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    case_id TEXT,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    read_at TEXT,
    UNIQUE(account_id, dedupe_key)
);

CREATE TABLE IF NOT EXISTS elder_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id TEXT NOT NULL,
    case_id TEXT,
    response_type TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id TEXT NOT NULL,
    case_id TEXT,
    event_type TEXT NOT NULL,
    actor_account_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS welfare_lookup_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_key TEXT NOT NULL,
    scenario TEXT NOT NULL,
    query TEXT NOT NULL,
    upstream_calls INTEGER NOT NULL DEFAULT 0,
    cache_hit INTEGER NOT NULL DEFAULT 0,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sensor_sessions (
    session_id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL,
    device_pair_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('sensor_simulator', 'arduino_realtime')),
    measurement_active INTEGER NOT NULL DEFAULT 1,
    wear_state TEXT NOT NULL DEFAULT 'unconfirmed' CHECK(wear_state IN ('worn', 'not_worn', 'unconfirmed')),
    closed INTEGER NOT NULL DEFAULT 0,
    packet_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    conflict_count INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_packet_at TEXT,
    latest_result_json TEXT,
    latest_result_at TEXT,
    replay_source TEXT NOT NULL DEFAULT '',
    replay_file TEXT NOT NULL DEFAULT '',
    replay_participant_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS sensor_packets (
    session_id TEXT NOT NULL,
    side TEXT NOT NULL CHECK(side IN ('left', 'right')),
    device_id TEXT NOT NULL,
    boot_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    t0_ms REAL NOT NULL,
    device_pair_id TEXT,
    rows_json TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    wear_state TEXT NOT NULL CHECK(wear_state IN ('worn', 'not_worn', 'unconfirmed')),
    measuring INTEGER NOT NULL DEFAULT 1,
    received_at TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (session_id, side, device_id, boot_id, seq)
);

CREATE INDEX IF NOT EXISTS sensor_packets_session_order
ON sensor_packets(session_id, t0_ms, side, seq);

CREATE TABLE IF NOT EXISTS sensor_calibrations (
    device_pair_id TEXT NOT NULL,
    side TEXT NOT NULL CHECK(side IN ('left', 'right', 'both')),
    status TEXT NOT NULL CHECK(status IN ('uncalibrated', 'partial', 'calibrated')),
    data_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (device_pair_id, side)
);

CREATE TABLE IF NOT EXISTS sensor_session_state (
    session_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sensor_session_daily (
    session_id TEXT NOT NULL,
    date TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    device_pair_id TEXT NOT NULL,
    source TEXT NOT NULL,
    observation_scope TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, date)
);

CREATE INDEX IF NOT EXISTS sensor_session_daily_lookup
ON sensor_session_daily(participant_id, source, device_pair_id, observation_scope, date);

CREATE TABLE IF NOT EXISTS fall_events (
    event_id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'simulated_fall' CHECK(source = 'simulated_fall'),
    demo_only INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    elder_deadline_at TEXT,
    guardian_deadline_at TEXT,
    elder_responded_at TEXT,
    elder_response_type TEXT,
    elder_response_message TEXT,
    guardian_account_id TEXT,
    guardian_requested_at TEXT,
    guardian_responded_at TEXT,
    guardian_response_type TEXT,
    guardian_response_message TEXT,
    handoff_reason TEXT,
    handed_off_at TEXT,
    handoff_to_account_id TEXT,
    acknowledged_at TEXT,
    acknowledged_by TEXT,
    completed_at TEXT,
    resolution TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    reset_at TEXT
);

CREATE INDEX IF NOT EXISTS fall_events_participant_active
ON fall_events(participant_id, is_active, occurred_at);

CREATE TABLE IF NOT EXISTS fall_event_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    at TEXT NOT NULL,
    status TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor_account_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS fall_event_history_event
ON fall_event_history(event_id, id);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path is not None else Path(os.environ.get("WALKCARE_DB", "data/presentation.db"))
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if str(path) != ":memory:":
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def table_names(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]

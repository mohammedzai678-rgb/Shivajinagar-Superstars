-- =====================================================================
-- HW-2 Astronaut Vitals Wearable — PostgreSQL 16 Schema (20 Tables)
-- Research prototype — NOT a medical device.
-- =====================================================================

CREATE TABLE IF NOT EXISTS astronauts (
    astronaut_id      VARCHAR(32) PRIMARY KEY,
    full_name         VARCHAR(128) NOT NULL,
    call_sign         VARCHAR(64),
    date_of_birth     VARCHAR(16),
    mission           VARCHAR(128),
    tz_offset_min     INTEGER NOT NULL DEFAULT 330,
    share_ai_history  BOOLEAN NOT NULL DEFAULT FALSE,
    safety_net_json   JSONB,
    reminder_version  INTEGER NOT NULL DEFAULT 1,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS users (
    id                      SERIAL PRIMARY KEY,
    username                VARCHAR(64) NOT NULL UNIQUE,
    password_hash           VARCHAR(255) NOT NULL,
    full_name               VARCHAR(128) NOT NULL,
    role                    VARCHAR(32) NOT NULL CHECK (role IN ('astronaut', 'operator', 'medical_officer', 'admin')),
    astronaut_id            VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    failed_login_count      INTEGER NOT NULL DEFAULT 0,
    first_failed_login_at   TIMESTAMPTZ,
    recovery_token_hash     VARCHAR(64),
    recovery_expires_at     TIMESTAMPTZ,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_users_role ON users(role);
CREATE INDEX IF NOT EXISTS ix_users_astronaut_id ON users(astronaut_id);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id                  SERIAL PRIMARY KEY,
    user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    refresh_token_hash  VARCHAR(64) NOT NULL UNIQUE,
    user_agent          VARCHAR(256),
    ip_address          VARCHAR(64),
    expires_at          TIMESTAMPTZ NOT NULL,
    revoked_at          TIMESTAMPTZ,
    replaced_by_hash    VARCHAR(64),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_auth_sessions_user_id ON auth_sessions(user_id);

CREATE TABLE IF NOT EXISTS devices (
    device_id           VARCHAR(32) PRIMARY KEY,
    label               VARCHAR(128),
    token_hash          VARCHAR(64) NOT NULL,
    astronaut_id        VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    online              BOOLEAN NOT NULL DEFAULT FALSE,
    monitoring          BOOLEAN NOT NULL DEFAULT FALSE,
    current_session_id  VARCHAR(80),
    last_seen_at        TIMESTAMPTZ,
    fw_version          VARCHAR(32),
    battery_pct         INTEGER,
    battery_mv          INTEGER,
    battery_charging    BOOLEAN,
    battery_valid       BOOLEAN,
    rssi                INTEGER,
    transport           VARCHAR(16),
    time_src            VARCHAR(24),
    sensors_json        JSONB,
    outbox_depth        INTEGER NOT NULL DEFAULT 0,
    baseline_version    INTEGER,
    comm_lost_alert_id  VARCHAR(96),
    downlink_seq        INTEGER NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_devices_astronaut_id ON devices(astronaut_id);

CREATE TABLE IF NOT EXISTS monitoring_sessions (
    session_id       VARCHAR(80) PRIMARY KEY,
    device_id        VARCHAR(32) NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    astronaut_id     VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    status           VARCHAR(24) NOT NULL DEFAULT 'active',
    started_at       TIMESTAMPTZ NOT NULL,
    ended_at         TIMESTAMPTZ,
    samples_count    INTEGER NOT NULL DEFAULT 0,
    sensors_ok_json  JSONB,
    source           VARCHAR(24) NOT NULL DEFAULT 'device',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_monitoring_sessions_device_id ON monitoring_sessions(device_id);
CREATE INDEX IF NOT EXISTS ix_monitoring_sessions_astronaut_id ON monitoring_sessions(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_monitoring_sessions_started_at ON monitoring_sessions(started_at);

CREATE TABLE IF NOT EXISTS sensor_readings (
    id               BIGSERIAL PRIMARY KEY,
    device_id        VARCHAR(32) NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    astronaut_id     VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    session_id       VARCHAR(80),
    ts_utc           TIMESTAMPTZ NOT NULL,
    ts_ms            BIGINT,
    hr_v             DOUBLE PRECISION,
    hr_q             VARCHAR(24) NOT NULL DEFAULT 'INVALID',
    hr_state         VARCHAR(16) NOT NULL DEFAULT 'UNRELIABLE',
    hr_z             DOUBLE PRECISION,
    spo2_v           DOUBLE PRECISION,
    spo2_q           VARCHAR(24) NOT NULL DEFAULT 'INVALID',
    spo2_state       VARCHAR(16) NOT NULL DEFAULT 'UNRELIABLE',
    spo2_z           DOUBLE PRECISION,
    spo2_calibrated  BOOLEAN NOT NULL DEFAULT FALSE,
    temp_v           DOUBLE PRECISION,
    temp_q           VARCHAR(24) NOT NULL DEFAULT 'INVALID',
    temp_state       VARCHAR(16) NOT NULL DEFAULT 'UNRELIABLE',
    temp_z           DOUBLE PRECISION,
    temp_site        VARCHAR(16) NOT NULL DEFAULT 'skin',
    activity         VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    enmo_mg          DOUBLE PRECISION,
    gyro_dps         DOUBLE PRECISION,
    pitch            DOUBLE PRECISION,
    roll             DOUBLE PRECISION,
    impact           BOOLEAN NOT NULL DEFAULT FALSE,
    still_s          INTEGER,
    ppg_pi           DOUBLE PRECISION,
    ppg_ir_dc        INTEGER,
    ppg_red_dc       INTEGER,
    overall          VARCHAR(16) NOT NULL DEFAULT 'UNRELIABLE',
    battery_pct      INTEGER,
    rssi             INTEGER,
    acq_lat_ms       INTEGER,
    source           VARCHAR(24) NOT NULL DEFAULT 'device',
    time_src         VARCHAR(24) NOT NULL DEFAULT 'rtc',
    time_valid       BOOLEAN NOT NULL DEFAULT TRUE,
    sync_status      VARCHAR(16) NOT NULL DEFAULT 'live',
    received_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_sensor_readings_device_ts UNIQUE (device_id, ts_utc)
);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_astronaut_ts ON sensor_readings(astronaut_id, ts_utc);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_session_id ON sensor_readings(session_id);

CREATE TABLE IF NOT EXISTS baseline_versions (
    id                   SERIAL PRIMARY KEY,
    astronaut_id         VARCHAR(32) NOT NULL REFERENCES astronauts(astronaut_id) ON DELETE CASCADE,
    version              INTEGER NOT NULL,
    status               VARCHAR(24) NOT NULL,
    review_status        VARCHAR(24) NOT NULL,
    metrics_json         JSONB NOT NULL,
    diff_json            JSONB,
    training_duration_s  INTEGER NOT NULL DEFAULT 0,
    valid_observations   INTEGER NOT NULL DEFAULT 0,
    excluded_epochs      INTEGER NOT NULL DEFAULT 0,
    confidence           DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    simulated            BOOLEAN NOT NULL DEFAULT FALSE,
    reviewed_by          VARCHAR(64),
    reviewed_at          TIMESTAMPTZ,
    review_note          TEXT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_baseline_versions_astronaut_ver UNIQUE (astronaut_id, version)
);
CREATE INDEX IF NOT EXISTS ix_baseline_versions_astronaut_id ON baseline_versions(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_baseline_versions_review_status ON baseline_versions(review_status);

CREATE TABLE IF NOT EXISTS personal_baselines (
    astronaut_id          VARCHAR(32) PRIMARY KEY REFERENCES astronauts(astronaut_id) ON DELETE CASCADE,
    current_version_id    INTEGER REFERENCES baseline_versions(id) ON DELETE SET NULL,
    candidate_version_id  INTEGER REFERENCES baseline_versions(id) ON DELETE SET NULL,
    status                VARCHAR(24) NOT NULL DEFAULT 'learning',
    training_duration_s   INTEGER NOT NULL DEFAULT 0,
    valid_observations    INTEGER NOT NULL DEFAULT 0,
    confidence            DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    simulated             BOOLEAN NOT NULL DEFAULT FALSE,
    cusum_state_json      JSONB,
    last_updated          TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id               VARCHAR(96) PRIMARY KEY,
    astronaut_id           VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    device_id              VARCHAR(32) REFERENCES devices(device_id) ON DELETE SET NULL,
    session_id             VARCHAR(80),
    metric                 VARCHAR(24) NOT NULL,
    level                  VARCHAR(16) NOT NULL,
    previous_level         VARCHAR(16),
    kind                   VARCHAR(24) NOT NULL,
    status                 VARCHAR(24) NOT NULL DEFAULT 'open',
    rule                   VARCHAR(32) NOT NULL,
    value                  DOUBLE PRECISION,
    z_score                DOUBLE PRECISION,
    baseline_json          JSONB,
    activity               VARCHAR(16),
    quality                VARCHAR(24),
    reason                 TEXT NOT NULL,
    source                 VARCHAR(24) NOT NULL DEFAULT 'device',
    events_history_json    JSONB NOT NULL DEFAULT '[]'::jsonb,
    started_at             TIMESTAMPTZ NOT NULL,
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at            TIMESTAMPTZ,
    acknowledged_by        VARCHAR(64),
    acknowledged_at        TIMESTAMPTZ,
    ack_note               TEXT,
    review_classification  VARCHAR(32),
    reviewed_by            VARCHAR(64),
    reviewed_at            TIMESTAMPTZ,
    review_note            TEXT
);
CREATE INDEX IF NOT EXISTS ix_alerts_astronaut_id ON alerts(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_alerts_status ON alerts(status);
CREATE INDEX IF NOT EXISTS ix_alerts_level ON alerts(level);
CREATE INDEX IF NOT EXISTS ix_alerts_started_at ON alerts(started_at);
CREATE INDEX IF NOT EXISTS ix_alerts_updated_at ON alerts(updated_at);

CREATE TABLE IF NOT EXISTS sos_events (
    event_id             VARCHAR(96) PRIMARY KEY,
    astronaut_id         VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    device_id            VARCHAR(32) REFERENCES devices(device_id) ON DELETE SET NULL,
    session_id           VARCHAR(80),
    status               VARCHAR(24) NOT NULL,
    cancel_requested     BOOLEAN NOT NULL DEFAULT FALSE,
    trigger              VARCHAR(24) NOT NULL,
    triggered_at         TIMESTAMPTZ NOT NULL,
    received_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    acknowledged_by      VARCHAR(64),
    acknowledged_at      TIMESTAMPTZ,
    ack_note             TEXT,
    resolved_by          VARCHAR(64),
    resolved_at          TIMESTAMPTZ,
    resolution_note      TEXT,
    latest_vitals_json   JSONB,
    motion_json          JSONB,
    battery_json         JSONB,
    source               VARCHAR(24) NOT NULL DEFAULT 'device',
    attempts             INTEGER NOT NULL DEFAULT 1,
    status_history_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sos_events_astronaut_id ON sos_events(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_sos_events_status ON sos_events(status);
CREATE INDEX IF NOT EXISTS ix_sos_events_updated_at ON sos_events(updated_at);

CREATE TABLE IF NOT EXISTS reminders (
    reminder_id          VARCHAR(64) PRIMARY KEY,
    astronaut_id         VARCHAR(32) NOT NULL REFERENCES astronauts(astronaut_id) ON DELETE CASCADE,
    title                VARCHAR(200) NOT NULL,
    category             VARCHAR(32) NOT NULL,
    due_at               TIMESTAMPTZ NOT NULL,
    status               VARCHAR(24) NOT NULL DEFAULT 'scheduled',
    repeat               VARCHAR(16) NOT NULL DEFAULT 'none',
    repeat_interval_min  INTEGER NOT NULL DEFAULT 0,
    snooze_until         TIMESTAMPTZ,
    notes                TEXT NOT NULL DEFAULT '',
    created_by           VARCHAR(64) NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_reminders_astronaut_id ON reminders(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_reminders_status ON reminders(status);
CREATE INDEX IF NOT EXISTS ix_reminders_due_at ON reminders(due_at);
CREATE INDEX IF NOT EXISTS ix_reminders_updated_at ON reminders(updated_at);

CREATE TABLE IF NOT EXISTS reminder_events (
    event_id      VARCHAR(64) PRIMARY KEY,
    reminder_id   VARCHAR(64) NOT NULL REFERENCES reminders(reminder_id) ON DELETE CASCADE,
    astronaut_id  VARCHAR(32) NOT NULL REFERENCES astronauts(astronaut_id) ON DELETE CASCADE,
    action        VARCHAR(24) NOT NULL,
    at            TIMESTAMPTZ NOT NULL,
    snooze_until  TIMESTAMPTZ,
    actor         VARCHAR(64) NOT NULL,
    source        VARCHAR(24) NOT NULL DEFAULT 'server',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_reminder_events_reminder_id ON reminder_events(reminder_id);
CREATE INDEX IF NOT EXISTS ix_reminder_events_astronaut_id ON reminder_events(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_reminder_events_created_at ON reminder_events(created_at);

CREATE TABLE IF NOT EXISTS crew_messages (
    message_id      VARCHAR(64) PRIMARY KEY,
    astronaut_id    VARCHAR(32) NOT NULL REFERENCES astronauts(astronaut_id) ON DELETE CASCADE,
    sender          VARCHAR(128) NOT NULL,
    sender_user_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    text            TEXT NOT NULL,
    priority        VARCHAR(16) NOT NULL DEFAULT 'normal',
    delivered_mqtt  BOOLEAN NOT NULL DEFAULT FALSE,
    lcd_received_at TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_crew_messages_astronaut_id ON crew_messages(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_crew_messages_created_at ON crew_messages(created_at);

CREATE TABLE IF NOT EXISTS ai_conversations (
    id                SERIAL PRIMARY KEY,
    request_id        VARCHAR(96) NOT NULL UNIQUE,
    astronaut_id      VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    asked_by_user_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    channel           VARCHAR(24) NOT NULL DEFAULT 'app',
    question          TEXT NOT NULL,
    transcript        TEXT,
    answer            TEXT NOT NULL,
    intent            VARCHAR(64) NOT NULL,
    data_facts_json   JSONB NOT NULL DEFAULT '[]'::jsonb,
    sources_json      JSONB NOT NULL DEFAULT '[]'::jsonb,
    model             VARCHAR(64),
    used_llm          BOOLEAN NOT NULL DEFAULT FALSE,
    latency_ms_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    audio_id          VARCHAR(64),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_ai_conversations_astronaut_id ON ai_conversations(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_ai_conversations_created_at ON ai_conversations(created_at);

CREATE TABLE IF NOT EXISTS device_health (
    id                BIGSERIAL PRIMARY KEY,
    device_id         VARCHAR(32) NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    ts_utc            TIMESTAMPTZ NOT NULL,
    online            BOOLEAN NOT NULL DEFAULT TRUE,
    fw_version        VARCHAR(32),
    uptime_s          INTEGER,
    heap_free         INTEGER,
    rssi              INTEGER,
    transport         VARCHAR(16),
    battery_pct       INTEGER,
    battery_mv        INTEGER,
    battery_charging  BOOLEAN,
    sensors_json      JSONB,
    time_src          VARCHAR(24),
    monitoring        BOOLEAN NOT NULL DEFAULT FALSE,
    session_id        VARCHAR(80),
    outbox_depth      INTEGER NOT NULL DEFAULT 0,
    baseline_version  INTEGER
);
CREATE INDEX IF NOT EXISTS ix_device_health_device_ts ON device_health(device_id, ts_utc);

CREATE TABLE IF NOT EXISTS mission_logs (
    id            SERIAL PRIMARY KEY,
    astronaut_id  VARCHAR(32) REFERENCES astronauts(astronaut_id) ON DELETE SET NULL,
    category      VARCHAR(32) NOT NULL,
    severity      VARCHAR(16) NOT NULL DEFAULT 'info',
    summary       TEXT NOT NULL,
    details_json  JSONB,
    created_by    VARCHAR(64) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_mission_logs_astronaut_id ON mission_logs(astronaut_id);
CREATE INDEX IF NOT EXISTS ix_mission_logs_created_at ON mission_logs(created_at);

CREATE TABLE IF NOT EXISTS audit_logs (
    id            BIGSERIAL PRIMARY KEY,
    actor         VARCHAR(96) NOT NULL,
    actor_role    VARCHAR(32),
    action        VARCHAR(64) NOT NULL,
    target_type   VARCHAR(32),
    target_id     VARCHAR(96),
    ip_address    VARCHAR(64),
    details_json  JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_audit_logs_actor ON audit_logs(actor);
CREATE INDEX IF NOT EXISTS ix_audit_logs_action ON audit_logs(action);
CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs(created_at);

CREATE TABLE IF NOT EXISTS research_documents (
    source_id               VARCHAR(64) PRIMARY KEY,
    title                   TEXT NOT NULL,
    authors_json            JSONB NOT NULL DEFAULT '[]'::jsonb,
    year                    INTEGER,
    publisher               VARCHAR(200),
    doi                     VARCHAR(128),
    url                     TEXT,
    document_type           VARCHAR(32) NOT NULL,
    topics_json             JSONB NOT NULL DEFAULT '[]'::jsonb,
    supports_features_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    verification_status     VARCHAR(32) NOT NULL,
    license                 VARCHAR(64),
    ingested_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    chunk_id        VARCHAR(96) PRIMARY KEY,
    source_id       VARCHAR(64) NOT NULL REFERENCES research_documents(source_id) ON DELETE CASCADE,
    chunk_index     INTEGER NOT NULL,
    page            INTEGER,
    section         VARCHAR(200),
    content         TEXT NOT NULL,
    token_estimate  INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_knowledge_chunks_source_id ON knowledge_chunks(source_id);

CREATE TABLE IF NOT EXISTS ingest_dedup (
    dedup_key    VARCHAR(128) PRIMARY KEY,
    device_id    VARCHAR(32),
    msg_type     VARCHAR(32) NOT NULL,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_ingest_dedup_device_id ON ingest_dedup(device_id);
CREATE INDEX IF NOT EXISTS ix_ingest_dedup_received_at ON ingest_dedup(received_at);

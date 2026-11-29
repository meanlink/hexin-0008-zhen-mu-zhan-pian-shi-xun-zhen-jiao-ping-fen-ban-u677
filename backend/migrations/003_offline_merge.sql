CREATE TABLE IF NOT EXISTS offline_zero_readings (
    id VARCHAR(32) PRIMARY KEY,
    group_code VARCHAR(24) NOT NULL,
    read_at DATETIME NOT NULL,
    tension_zero_n DOUBLE NOT NULL,
    recorded_by VARCHAR(150) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (group_code, read_at)
);
CREATE TABLE IF NOT EXISTS offline_measurements (
    id VARCHAR(32) PRIMARY KEY,
    group_code VARCHAR(24) NOT NULL,
    felt_code VARCHAR(24) NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal BETWEEN 1 AND 100),
    pitch_mm DOUBLE NOT NULL CHECK (pitch_mm > 0),
    offset_mm DOUBLE NOT NULL,
    tension_n DOUBLE NOT NULL CHECK (tension_n > 0),
    measured_at DATETIME NOT NULL,
    label VARCHAR(12) NOT NULL CHECK (label IN ('unchecked','transition')),
    note VARCHAR(200),
    recorded_by VARCHAR(150) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (group_code, felt_code, ordinal),
    FOREIGN KEY (felt_code) REFERENCES felts(code)
);
CREATE TABLE IF NOT EXISTS offline_merged_measurements (
    measurement_id VARCHAR(32) PRIMARY KEY,
    status VARCHAR(16) NOT NULL CHECK (status IN ('ready','raw','invalid')),
    effective_tension_n DOUBLE,
    zero_before_id VARCHAR(32),
    zero_after_id VARCHAR(32),
    reason VARCHAR(120),
    computed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (measurement_id) REFERENCES offline_measurements(id)
);
CREATE TABLE IF NOT EXISTS needle_decisions (
    felt_code VARCHAR(24) NOT NULL,
    ordinal INTEGER NOT NULL,
    measurement_id VARCHAR(32) NOT NULL,
    candidate_hash VARCHAR(64) NOT NULL,
    status VARCHAR(12) NOT NULL CHECK (status IN ('active','reopened')),
    decided_by VARCHAR(150) NOT NULL,
    decided_at DATETIME NOT NULL,
    reopened_at DATETIME,
    PRIMARY KEY (felt_code, ordinal),
    FOREIGN KEY (felt_code) REFERENCES felts(code)
);
CREATE TABLE IF NOT EXISTS needle_decision_archive (
    id VARCHAR(32) PRIMARY KEY,
    felt_code VARCHAR(24) NOT NULL,
    ordinal INTEGER NOT NULL,
    measurement_id VARCHAR(32) NOT NULL,
    candidate_hash VARCHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL,
    decided_by VARCHAR(150) NOT NULL,
    decided_at DATETIME NOT NULL,
    archived_by VARCHAR(150) NOT NULL,
    archived_at DATETIME NOT NULL,
    reason VARCHAR(120) NOT NULL
);
CREATE TABLE IF NOT EXISTS needle_scores (
    felt_code VARCHAR(24) NOT NULL,
    ordinal INTEGER NOT NULL,
    measurement_id VARCHAR(32) NOT NULL,
    score DOUBLE NOT NULL,
    disposition VARCHAR(12) NOT NULL,
    standard_json VARCHAR(240) NOT NULL,
    computed_at DATETIME NOT NULL,
    PRIMARY KEY (felt_code, ordinal),
    FOREIGN KEY (felt_code) REFERENCES felts(code)
);
CREATE INDEX idx_offline_zero_group ON offline_zero_readings (group_code, read_at);
CREATE INDEX idx_offline_measurement_felt ON offline_measurements (felt_code, ordinal);
CREATE INDEX idx_offline_measurement_group ON offline_measurements (group_code);

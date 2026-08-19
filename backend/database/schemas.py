CREATE_TELEMETRY_TABLE = """
CREATE TABLE IF NOT EXISTS telemetry_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    sensor_id TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL,
    source TEXT NOT NULL,
    trust_score REAL NOT NULL,
    status TEXT NOT NULL,
    explanation TEXT
);
"""

CREATE_COMMANDS_TABLE = """
CREATE TABLE IF NOT EXISTS control_commands (
    command_id TEXT PRIMARY KEY,
    zone_id TEXT NOT NULL,
    previous_position REAL NOT NULL,
    target_position REAL NOT NULL,
    created_at TEXT NOT NULL,
    approved_at TEXT,
    status TEXT NOT NULL,
    expected_response TEXT NOT NULL,
    observed_response TEXT,
    verification_status TEXT NOT NULL,
    source TEXT NOT NULL
);
"""

CREATE_EVENTS_TABLE = """
CREATE TABLE IF NOT EXISTS event_logs (
    event_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    severity TEXT NOT NULL,
    zone_id TEXT,
    sensor_id TEXT,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    context TEXT
);
"""

CREATE_CALIBRATION_TABLE = """
CREATE TABLE IF NOT EXISTS valve_calibration (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    zone_id TEXT NOT NULL,
    valve_position REAL NOT NULL,
    observed_flow REAL NOT NULL,
    pressure_diff REAL NOT NULL,
    pump_speed REAL NOT NULL,
    calibrated_at TEXT NOT NULL
);
"""

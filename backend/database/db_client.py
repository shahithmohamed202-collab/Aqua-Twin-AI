import sqlite3
import os
import json
from pathlib import Path
from typing import Dict, List, Optional
from datetime import datetime

from backend.database.schemas import (
    CREATE_TELEMETRY_TABLE,
    CREATE_COMMANDS_TABLE,
    CREATE_EVENTS_TABLE,
    CREATE_CALIBRATION_TABLE
)
from backend.models.pydantic_models import (
    SensorReading,
    ControlCommand,
    EventLog,
    SourceType,
    TrustStatus,
    CommandStatus
)

DB_PATH = Path(__file__).resolve().parent / "aquatwin.db"

class DatabaseClient:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self._initialize_db()

    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize_db(self):
        os.makedirs(self.db_path.parent, exist_ok=True)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(CREATE_TELEMETRY_TABLE)
            cursor.execute(CREATE_COMMANDS_TABLE)
            cursor.execute(CREATE_EVENTS_TABLE)
            cursor.execute(CREATE_CALIBRATION_TABLE)
            conn.commit()

    # Telemetry methods
    def save_telemetry_reading(self, reading: SensorReading):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO telemetry_history (timestamp, sensor_id, value, unit, source, trust_score, status, explanation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reading.timestamp,
                    reading.sensor_id,
                    reading.value,
                    reading.unit,
                    reading.source.value,
                    reading.trust_score,
                    reading.status.value,
                    reading.explanation
                )
            )
            conn.commit()

    def get_telemetry_history(self, sensor_id: str, limit: int = 100) -> List[SensorReading]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT timestamp, sensor_id, value, unit, source, trust_score, status, explanation
                FROM telemetry_history
                WHERE sensor_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (sensor_id, limit)
            )
            rows = cursor.fetchall()
            readings = []
            for r in rows:
                readings.append(SensorReading(
                    sensor_id=r["sensor_id"],
                    timestamp=r["timestamp"],
                    value=r["value"],
                    unit=r["unit"],
                    source=SourceType(r["source"]),
                    trust_score=r["trust_score"],
                    status=TrustStatus(r["status"]),
                    explanation=r["explanation"]
                ))
            return readings

    # Command methods
    def save_command(self, command: ControlCommand):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO control_commands 
                (command_id, zone_id, previous_position, target_position, created_at, approved_at, status, expected_response, observed_response, verification_status, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    command.command_id,
                    command.zone_id,
                    command.previous_position,
                    command.target_position,
                    command.created_at,
                    command.approved_at,
                    command.status.value,
                    command.expected_response,
                    command.observed_response,
                    command.verification_status,
                    command.source.value
                )
            )
            conn.commit()

    def get_command(self, command_id: str) -> Optional[ControlCommand]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM control_commands WHERE command_id = ?",
                (command_id,)
            )
            r = cursor.fetchone()
            if not r:
                return None
            return ControlCommand(
                command_id=r["command_id"],
                zone_id=r["zone_id"],
                previous_position=r["previous_position"],
                target_position=r["target_position"],
                created_at=r["created_at"],
                approved_at=r["approved_at"],
                status=CommandStatus(r["status"]),
                expected_response=r["expected_response"],
                observed_response=r["observed_response"],
                verification_status=r["verification_status"],
                source=SourceType(r["source"])
            )

    def get_all_commands(self, limit: int = 50) -> List[ControlCommand]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM control_commands ORDER BY created_at DESC LIMIT ?",
                (limit,)
            )
            rows = cursor.fetchall()
            commands = []
            for r in rows:
                commands.append(ControlCommand(
                    command_id=r["command_id"],
                    zone_id=r["zone_id"],
                    previous_position=r["previous_position"],
                    target_position=r["target_position"],
                    created_at=r["created_at"],
                    approved_at=r["approved_at"],
                    status=CommandStatus(r["status"]),
                    expected_response=r["expected_response"],
                    observed_response=r["observed_response"],
                    verification_status=r["verification_status"],
                    source=SourceType(r["source"])
                ))
            return commands

    # Event Logging methods
    def log_event(self, event: EventLog):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO event_logs (event_id, timestamp, severity, zone_id, sensor_id, event_type, message, context)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.timestamp,
                    event.severity,
                    event.zone_id,
                    event.sensor_id,
                    event.event_type,
                    event.message,
                    event.context
                )
            )
            conn.commit()

    def get_event_logs(self, severity: Optional[str] = None, limit: int = 100) -> List[EventLog]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if severity:
                cursor.execute(
                    """
                    SELECT event_id, timestamp, severity, zone_id, sensor_id, event_type, message, context
                    FROM event_logs
                    WHERE severity = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                    """,
                    (severity, limit)
                )
            else:
                cursor.execute(
                    """
                    SELECT event_id, timestamp, severity, zone_id, sensor_id, event_type, message, context
                    FROM event_logs
                    ORDER BY timestamp DESC
                    LIMIT ?
                    """,
                    (limit,)
                )
            rows = cursor.fetchall()
            events = []
            for r in rows:
                events.append(EventLog(
                    event_id=r["event_id"],
                    timestamp=r["timestamp"],
                    severity=r["severity"],
                    zone_id=r["zone_id"],
                    sensor_id=r["sensor_id"],
                    event_type=r["event_type"],
                    message=r["message"],
                    context=r["context"]
                ))
            return events

    # Calibration methods
    def save_calibration_point(self, zone_id: str, valve_position: float, observed_flow: float, pressure_diff: float, pump_speed: float):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO valve_calibration (zone_id, valve_position, observed_flow, pressure_diff, pump_speed, calibrated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    zone_id,
                    valve_position,
                    observed_flow,
                    pressure_diff,
                    pump_speed,
                    datetime.now().isoformat()
                )
            )
            conn.commit()

    def get_calibration_points(self, zone_id: str) -> List[dict]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT valve_position, observed_flow, pressure_diff, pump_speed
                FROM valve_calibration
                WHERE zone_id = ?
                ORDER BY valve_position ASC
                """,
                (zone_id,)
            )
            rows = cursor.fetchall()
            points = []
            for r in rows:
                points.append({
                    "valve_position": r["valve_position"],
                    "observed_flow": r["observed_flow"],
                    "pressure_diff": r["pressure_diff"],
                    "pump_speed": r["pump_speed"]
                })
            return points

# Singleton instance for simple access
db_client = DatabaseClient()

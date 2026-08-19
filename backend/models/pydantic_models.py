from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

class SourceType(str, Enum):
    MEASURED = "MEASURED"
    ESTIMATED = "ESTIMATED"
    SIMULATED = "SIMULATED"

class TrustStatus(str, Enum):
    TRUSTED = "TRUSTED"
    DEGRADED = "DEGRADED"
    SUSPICIOUS = "SUSPICIOUS"
    OFFLINE = "OFFLINE"

class CommandStatus(str, Enum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    DISPATCHING = "DISPATCHING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    APPLIED = "APPLIED"
    VERIFYING = "VERIFYING"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    DISPATCH_FAILED = "DISPATCH_FAILED"
    TIMEOUT = "TIMEOUT"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"

class WaterLossState(str, Enum):
    NORMAL = "NORMAL"
    WATCH = "WATCH"
    POSSIBLE_WATER_LOSS = "POSSIBLE WATER LOSS"
    HIGH_WATER_LOSS_RISK = "HIGH WATER LOSS RISK"

class SensorReading(BaseModel):
    sensor_id: str
    timestamp: str
    value: float
    unit: str
    source: SourceType
    quality: float = 1.0  # Raw telemetry health status
    trust_score: float = 100.0  # Calculated trust score (0-100)
    status: TrustStatus = TrustStatus.TRUSTED
    explanation: Optional[str] = None

class ZoneState(BaseModel):
    zone_id: str
    demand: float  # Requested flow (L/min)
    flow: float  # Measured flow (L/min)
    pressure: float  # Measured pressure (bar)
    valve_position: float  # Position (0-100%)
    supply_satisfaction: float  # flow / demand ratio (0-1)
    trust: float  # Aggregated sensor trust (0-100)
    status: TrustStatus = TrustStatus.TRUSTED
    source: SourceType = SourceType.SIMULATED

class PumpState(BaseModel):
    flow_rate: float = 0.0
    speed: float = 0.0
    current_draw: float = 0.0
    status: str = "OFF"
    source: SourceType = SourceType.SIMULATED

class TankState(BaseModel):
    level: float = 100.0  # Level percentage
    capacity: float = 50.0  # Capacity in Liters
    status: str = "NORMAL"
    source: SourceType = SourceType.SIMULATED

class DigitalTwinState(BaseModel):
    tank: TankState
    pump: PumpState
    main_flow: float = 0.0
    main_pressure: float = 0.0
    zones: Dict[str, ZoneState]
    water_loss_status: WaterLossState = WaterLossState.NORMAL
    water_loss_flow: float = 0.0
    water_loss_percentage: float = 0.0
    water_loss_confidence: float = 100.0
    network_confidence: float = 100.0
    active_alerts: List[str] = []
    last_update: str

class ControlCommand(BaseModel):
    command_id: str
    zone_id: str
    previous_position: float
    target_position: float
    created_at: str
    approved_at: Optional[str] = None
    status: CommandStatus = CommandStatus.DRAFT
    expected_response: str
    observed_response: Optional[str] = None
    verification_status: str = "PENDING"  # PENDING, VERIFIED, FAILED
    source: SourceType = SourceType.SIMULATED

class Recommendation(BaseModel):
    recommendation_id: str
    timestamp: str
    current_valves: Dict[str, float]
    proposed_valves: Dict[str, float]
    expected_satisfaction: Dict[str, float]
    expected_water_loss: float
    confidence: float
    constraints_passed: bool
    reason: str

class Scenario(BaseModel):
    scenario_id: str
    name: str
    description: str
    inputs: Dict[str, float]  # Overrides like zone demand, valve position, etc.
    predicted_flows: Dict[str, float]
    predicted_pressures: Dict[str, float]
    demand_satisfaction: Dict[str, float]
    water_loss_estimate: float
    confidence: float
    constraint_violations: List[str]
    score: float

class EventLog(BaseModel):
    event_id: str
    timestamp: str
    severity: str  # INFO, WARNING, CRITICAL
    zone_id: Optional[str] = None
    sensor_id: Optional[str] = None
    event_type: str
    message: str
    context: Optional[str] = None

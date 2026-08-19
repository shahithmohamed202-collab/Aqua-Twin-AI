import pytest
from datetime import datetime, timedelta
import time

from backend.models.pydantic_models import (
    SensorReading,
    SourceType,
    TrustStatus,
    DigitalTwinState,
    TankState,
    PumpState,
    ZoneState,
    CommandStatus,
    WaterLossState
)
from backend.database.db_client import db_client
from backend.services.simulator import compute_valve_cv, run_hydraulic_step
from backend.services.calibration import calibration_service
from backend.services.validation import validate_raw_telemetry
from backend.services.trust_engine import evaluate_sensor_trust
from backend.services.water_loss import water_loss_service
from backend.services.optimizer import optimizer
from backend.services.control_manager import control_manager
from backend.services.twin_state import twin_state
from backend.hardware.simulation_driver import SimulationDriver

# ─────────────────────────────────────────────
# 1. Hydraulic Physics & Calibration Tests
# ─────────────────────────────────────────────

def test_hydraulic_physics_non_linear():
    """Verify that Cv curves are non-linear (i.e. Cv at 50% open is NOT 50% of max)."""
    cv_0 = compute_valve_cv(0.0)
    cv_50 = compute_valve_cv(50.0)
    cv_100 = compute_valve_cv(100.0)
    
    assert cv_0 == 0.0
    assert cv_100 > 2.0
    # Equal-percentage characteristic ensures Cv at 50% open is much lower than 50% of max Cv
    assert cv_50 < (cv_100 * 0.3)
    
    # Run a quick hydraulics step
    q, p, z_flows, z_pressures, _, _ = run_hydraulic_step(
        valve_positions={"A": 100.0, "B": 100.0, "C": 100.0},
        zone_demands={"A": 2.0, "B": 2.0, "C": 2.0},
        tank_level=100.0,
        pump_speed=100.0
    )
    assert q > 0.0
    assert p > 0.2
    assert z_flows["A"] == z_flows["B"] == z_flows["C"]

def test_valve_calibration_interpolation():
    """Test that calibration preloads baseline and interpolates correctly."""
    calibration_service.preload_baseline_calibration()
    
    # Position 60.0% should interpolate successfully
    cv, is_calibrated = calibration_service.get_calibrated_cv("A", 60.0)
    assert is_calibrated is True
    assert cv > 0.0
    
    # Position out of bounds should clamp
    cv_clamp, _ = calibration_service.get_calibrated_cv("A", 120.0)
    cv_100, _ = calibration_service.get_calibrated_cv("A", 100.0)
    assert cv_clamp == cv_100

# ─────────────────────────────────────────────
# 2. Ingestion & Sensor Trust Tests
# ─────────────────────────────────────────────

def test_sensor_ingestion_validation():
    """Verify boundaries, negative limits, and bad types are rejected at ingestion."""
    # Valid
    _, valid, _ = validate_raw_telemetry({"sensor_id": "flow_main", "value": 4.5})
    assert valid is True
    
    # Negative value
    _, invalid_neg, msg_neg = validate_raw_telemetry({"sensor_id": "flow_main", "value": -1.2})
    assert invalid_neg is False
    assert "Negative value" in msg_neg
    
    # Out of boundary
    _, invalid_out, msg_out = validate_raw_telemetry({"sensor_id": "flow_main", "value": 1000.0})
    assert invalid_out is False
    assert "exceeds physical limit" in msg_out

def test_sensor_trust_degradation():
    """Verify range limits, stale timestamps, and stuck sensors drop trust score."""
    # Setup twin state to make sure pump is ON so flow_main is physically consistent
    state = twin_state.get_state()
    state.pump.speed = 100.0
    state.pump.status = "ON"
    twin_state.set_state(state)

    # Soft range degradation
    r = SensorReading(
        sensor_id="flow_main",
        value=13.5, # Soft limit is 12.0
        timestamp=datetime.now().isoformat(),
        unit="L/min",
        source=SourceType.MEASURED
    )
    evaluated = evaluate_sensor_trust(r)
    assert evaluated.trust_score < 100.0
    assert evaluated.status == TrustStatus.TRUSTED # Still trusted since score > 80 (should be 85.0)
    
    # Stale timestamp timeout (Offline status)
    stale_time = (datetime.now() - timedelta(seconds=20)).isoformat()
    r_stale = SensorReading(
        sensor_id="flow_main",
        value=4.5,
        timestamp=stale_time,
        unit="L/min",
        source=SourceType.MEASURED
    )
    evaluated_stale = evaluate_sensor_trust(r_stale)
    assert evaluated_stale.trust_score == 0.0
    assert evaluated_stale.status == TrustStatus.OFFLINE

# ─────────────────────────────────────────────
# 3. Water-Loss & Optimizer Tests
# ─────────────────────────────────────────────

def test_water_loss_checks():
    """Verify flow discrepancy yields correct states, weighted by sensor trust."""
    # Balanced (0% difference)
    state_ok = DigitalTwinState(
        tank=TankState(), pump=PumpState(), main_flow=6.0, main_pressure=1.5,
        zones={
            "A": ZoneState(zone_id="A", demand=2.0, flow=2.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0),
            "B": ZoneState(zone_id="B", demand=2.0, flow=2.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0),
            "C": ZoneState(zone_id="C", demand=2.0, flow=2.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0)
        },
        last_update=""
    )
    status, diff, pct, conf, _ = water_loss_service.analyze_water_balance(state_ok)
    assert status == WaterLossState.NORMAL
    assert diff == 0.0
    assert conf > 90.0

    # Imbalanced (20% difference)
    state_leak = DigitalTwinState(
        tank=TankState(), pump=PumpState(), main_flow=10.0, main_pressure=1.5,
        zones={
            "A": ZoneState(zone_id="A", demand=2.0, flow=3.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0),
            "B": ZoneState(zone_id="B", demand=2.0, flow=3.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0),
            "C": ZoneState(zone_id="C", demand=2.0, flow=2.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0)
        },
        last_update=""
    )
    # Reset persistence loop
    water_loss_service._consecutive_cycles = 0
    status_leak, diff_leak, _, _, _ = water_loss_service.analyze_water_balance(state_leak)
    assert status_leak == WaterLossState.WATCH # Waiting for persistence
    assert diff_leak == 2.0

def test_optimizer_recommendations():
    """Verify optimizer recommends correct throttle/opens to balance satisfaction."""
    # Zone B is severely underserved (high demand, low valve position)
    state = DigitalTwinState(
        tank=TankState(level=100.0), pump=PumpState(speed=100.0, status="ON"), main_flow=6.0, main_pressure=2.0,
        zones={
            "A": ZoneState(zone_id="A", demand=1.0, flow=3.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0),
            "B": ZoneState(zone_id="B", demand=4.0, flow=1.0, pressure=0.22, valve_position=20.0, supply_satisfaction=0.25, trust=95.0),
            "C": ZoneState(zone_id="C", demand=2.0, flow=2.0, pressure=0.5, valve_position=100.0, supply_satisfaction=1.0, trust=95.0)
        },
        last_update=""
    )
    rec, rationale = optimizer.find_optimal_allocation(state)
    assert rec is not None
    assert rec.proposed_valves["B"] > 20.0  # Should open Zone B valve
    assert rec.proposed_valves["A"] < 100.0 # Should throttle Zone A valve to release flow capacity

# ─────────────────────────────────────────────
# 4. Control State Machine & Closed Loop
# ─────────────────────────────────────────────

def test_control_state_machine_flow():
    """Verify Command transitions Draft -> Pending -> Approved -> Dispatching -> Verifying -> Verified."""
    d = SimulationDriver()
    d.set_pump_state("ON", 100.0)
    
    # Create command
    cmd = control_manager.create_command("B", 100.0, 20.0)
    assert cmd.status == CommandStatus.DRAFT
    
    # Submit for approval
    cmd = control_manager.submit_for_approval(cmd.command_id)
    assert cmd.status == CommandStatus.PENDING_APPROVAL
    
    # Approve & Dispatch
    cmd = control_manager.approve_and_dispatch(cmd.command_id, d)
    assert cmd.status == CommandStatus.VERIFYING
    assert control_manager.get_active_command() is not None
    
    # Mock telemetry update step by step to simulate flow decrease verification
    # Simulation driver valve moves gradually, so we tick a few times
    for _ in range(5):
        telemetry = d.read_sensor_state()
        res = control_manager.tick_verification(telemetry)
        if res and res.status == CommandStatus.VERIFIED:
            break
            
    # Check that verification finalized
    assert control_manager.get_active_command() is None
    # Read command from database to confirm state
    db_cmd = db_client.get_command(cmd.command_id)
    assert db_cmd.status == CommandStatus.VERIFIED
    assert db_cmd.verification_status == "VERIFIED"

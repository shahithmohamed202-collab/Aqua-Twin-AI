import os
import uuid
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from fastapi import FastAPI, Request, HTTPException, BackgroundTasks, status
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from backend.models.pydantic_models import (
    DigitalTwinState,
    TankState,
    PumpState,
    ZoneState,
    SensorReading,
    WaterLossState,
    TrustStatus,
    SourceType,
    ControlCommand,
    CommandStatus,
    EventLog
)
from backend.database.db_client import db_client
from backend.services.twin_state import twin_state
from backend.services.validation import validate_raw_telemetry
from backend.services.trust_engine import evaluate_sensor_trust
from backend.services.water_loss import water_loss_service
from backend.services.optimizer import optimizer
from backend.services.simulator import simulation_engine
from backend.services.calibration import calibration_service
from backend.services.control_manager import control_manager
from backend.hardware.simulation_driver import SimulationDriver
from backend.hardware.esp32_driver import ESP32Driver

# Logging
logging.basicConfig(level=logging.INFO)
LOGGER = logging.getLogger("app")

# Project directories
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"

app = FastAPI(title="AquaTwin API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Active Hardware Abstraction Layer drivers
sim_driver = SimulationDriver()
esp32_driver = ESP32Driver()
current_mode = "SIMULATION" # or "HARDWARE"

# Preload baseline calibrations
calibration_service.preload_baseline_calibration()

# Active Recommendations Cache
active_recommendation = None

# Background Telemetry Ingestion Worker
def get_active_hal():
    global current_mode
    if current_mode == "HARDWARE":
        return esp32_driver
    return sim_driver

def telemetry_ingestion_loop():
    """
    Autoritative background polling loop. Runs every 1 second to pull data from HAL,
    validate it, score trust, update Digital Twin, detect leaks, and run verification.
    """
    global active_recommendation
    LOGGER.info("Starting Authoritative Digital Twin Polling Loop...")
    
    while True:
        try:
            hal = get_active_hal()
            source = SourceType.MEASURED if current_mode == "HARDWARE" else SourceType.SIMULATED
            
            # 1. Pull raw telemetry from active HAL
            raw_data = hal.read_sensor_state()
            esp32_connected = hal.get_connection_status() if current_mode == "HARDWARE" else True
            
            # Gather pump states
            pump_info = hal.get_pump_state()
            
            # Map raw dictionary into SensorReadings, validating and applying trust
            validated_readings: Dict[str, SensorReading] = {}
            active_alerts = []
            
            for key, val in raw_data.items():
                payload = {
                    "sensor_id": key,
                    "value": val,
                    "timestamp": datetime.now().isoformat(),
                    "unit": "%" if "level" in key else ("bar" if "pressure" in key else "L/min"),
                    "source": source.value
                }
                
                # Validation boundary checks
                reading, is_valid, msg = validate_raw_telemetry(payload)
                
                if is_valid and reading:
                    # Grade trust score
                    graded_reading = evaluate_sensor_trust(reading)
                    # Cache in state engine
                    twin_state.cache_sensor_reading(graded_reading)
                    validated_readings[key] = graded_reading
                    
                    if graded_reading.status == TrustStatus.SUSPICIOUS:
                        active_alerts.append(f"Sensor anomaly detected on {key}: {graded_reading.explanation}")
                        # Log to database events
                        db_client.log_event(EventLog(
                            event_id=uuid.uuid4().hex[:8].upper(),
                            timestamp=datetime.now().isoformat(),
                            severity="WARNING",
                            sensor_id=key,
                            event_type="SENSOR_SUSPICIOUS",
                            message=f"Sensor trust score degraded: {graded_reading.explanation}"
                        ))
                    elif graded_reading.status == TrustStatus.OFFLINE:
                        active_alerts.append(f"Sensor offline: {key}")
                else:
                    LOGGER.warning(f"Validation failed for raw payload {key}: {msg}")
                    
            # 2. Update authoritative Digital Twin state
            current_twin = twin_state.get_state()
            
            # Update tank state
            current_twin.tank.level = raw_data.get("level_tank", current_twin.tank.level)
            current_twin.tank.source = source
            current_twin.tank.status = "CRITICAL" if current_twin.tank.level < 10.0 else "NORMAL"
            
            # Update pump state
            current_twin.pump.speed = pump_info.get("speed", 0.0)
            current_twin.pump.status = pump_info.get("status", "OFF")
            current_twin.pump.current_draw = pump_info.get("current", 0.0)
            current_twin.pump.source = source
            
            # Main lines
            current_twin.main_flow = raw_data.get("flow_main", 0.0)
            current_twin.main_pressure = raw_data.get("pressure_main", 0.2)
            
            # Update zones
            for zone_id in ["A", "B", "C"]:
                zone = current_twin.zones[zone_id]
                flow_key = f"flow_{zone_id}"
                press_key = f"pressure_{zone_id}"
                
                zone.flow = raw_data.get(flow_key, 0.0)
                zone.pressure = raw_data.get(press_key, 0.2)
                zone.valve_position = hal.get_valve_state(zone_id)
                zone.source = source
                
                # Fetch trust from graded reading
                if flow_key in validated_readings:
                    zone.trust = validated_readings[flow_key].trust_score
                    zone.status = validated_readings[flow_key].status
                else:
                    zone.trust = 0.0
                    zone.status = TrustStatus.OFFLINE
                    
                # Calculate satisfaction
                if zone.demand > 0.0:
                    zone.supply_satisfaction = min(1.0, zone.flow / zone.demand)
                else:
                    zone.supply_satisfaction = 1.0

            # 3. Water loss calculation
            # Use leak coefficient from simulator for simulation mode
            leak_coeff = sim_driver._leak_coefficient if current_mode == "SIMULATION" else 0.0
            wl_state, diff_flow, diff_percent, wl_confidence, wl_explanation = water_loss_service.analyze_water_balance(current_twin)
            
            current_twin.water_loss_status = wl_state
            current_twin.water_loss_flow = round(diff_flow, 2)
            current_twin.water_loss_percentage = round(diff_percent, 1)
            current_twin.water_loss_confidence = round(wl_confidence, 1)
            
            if wl_state in [WaterLossState.POSSIBLE_WATER_LOSS, WaterLossState.HIGH_WATER_LOSS_RISK]:
                active_alerts.append(f"Water Loss Warning: {wl_explanation}")
                
            # 4. Aggregated Network Trust Confidence
            trust_values = [r.trust_score for r in validated_readings.values()]
            network_confidence = sum(trust_values) / len(trust_values) if trust_values else 100.0
            current_twin.network_confidence = round(network_confidence, 1)
            
            # Add ESP32 connection warnings
            if current_mode == "HARDWARE" and not esp32_connected:
                active_alerts.append("ESP32 microcontroller connection lost")
                current_twin.network_confidence = 0.0
                
            current_twin.active_alerts = active_alerts
            current_twin.last_update = datetime.now().isoformat()
            
            # Save state
            twin_state.set_state(current_twin)
            
            # 5. Persist telemetry readings to database periodically
            # To avoid huge database growth, we save only every 5 seconds (or if values differ)
            if int(time.time()) % 5 == 0:
                for reading in validated_readings.values():
                    db_client.save_telemetry_reading(reading)
                    
            # 6. Tick Closed-Loop Control Verification
            active_cmd = control_manager.get_active_command()
            if active_cmd and active_cmd.status == CommandStatus.VERIFYING:
                telemetry_dict = {
                    "flow_A": current_twin.zones["A"].flow,
                    "flow_B": current_twin.zones["B"].flow,
                    "flow_C": current_twin.zones["C"].flow
                }
                control_manager.tick_verification(telemetry_dict)

            # 7. Generate Adaptive Recommendations
            # Run optimizer in background to always have fresh recommendations
            rec, rec_explanation = optimizer.find_optimal_allocation(current_twin, leak_coefficient=leak_coeff)
            active_recommendation = rec

        except Exception as e:
            LOGGER.error(f"Error in telemetry ingestion loop: {e}", exc_info=True)
            
        time.sleep(1.0)

# Start polling thread
worker_thread = threading.Thread(target=telemetry_ingestion_loop, daemon=True)
worker_thread.start()

# ─────────────────────────────────────────────
# Static file serving
# ─────────────────────────────────────────────
# Mount css and js subdirectories
app.mount("/css", StaticFiles(directory=str(FRONTEND_DIR / "css")), name="css")
app.mount("/js", StaticFiles(directory=str(FRONTEND_DIR / "js")), name="js")

@app.get("/", response_class=HTMLResponse)
def serve_index():
    index_path = FRONTEND_DIR / "index.html"
    return index_path.read_text(encoding="utf-8")

# ─────────────────────────────────────────────
# Operational API Endpoints
# ─────────────────────────────────────────────

@app.get("/api/state", response_model=DigitalTwinState)
def get_twin_state():
    """Returns the current state of the Digital Twin."""
    return twin_state.get_state()

@app.get("/api/recommendation")
def get_recommendation():
    """Returns the active adaptive recommendations from the Optimizer."""
    global active_recommendation
    if active_recommendation:
        return active_recommendation
    return {"error": "No recommendation available at this time."}

@app.post("/api/simulation/whatif")
def post_whatif_scenario(overrides: dict):
    """Evaluates a what-if scenario override against the current twin state."""
    current = twin_state.get_state()
    # If simulated mode, feed the current leak coefficient as well
    leak_coeff = sim_driver._leak_coefficient if current_mode == "SIMULATION" else 0.0
    
    scenario = simulation_engine.run_scenario(
        name=overrides.get("name", "Custom Scenario"),
        description=overrides.get("description", "Evaluated overrides"),
        overrides=overrides,
        current_state=current,
        leak_coefficient=leak_coeff
    )
    return scenario

@app.post("/api/control/approve/{command_id}")
def approve_valve_command(command_id: str):
    """Engineer approves a command, which triggers HAL dispatching."""
    hal = get_active_hal()
    cmd = control_manager.approve_and_dispatch(command_id, hal)
    if not cmd:
        raise HTTPException(status_code=400, detail="Command not found or ineligible for approval")
    return cmd

@app.post("/api/control/reject/{command_id}")
def reject_valve_command(command_id: str):
    """Engineer rejects a command."""
    cmd = control_manager.reject_command(command_id)
    if not cmd:
        raise HTTPException(status_code=400, detail="Command not found or ineligible for rejection")
    return cmd

@app.post("/api/control/create")
def create_valve_command(payload: dict):
    """Manually creates a new command (requires engineer approval afterwards)."""
    zone_id = payload.get("zone_id")
    target = payload.get("target_position")
    
    if not zone_id or target is None:
        raise HTTPException(status_code=400, detail="Missing zone_id or target_position")
        
    current = twin_state.get_state()
    if zone_id not in current.zones:
        raise HTTPException(status_code=404, detail="Zone not found")
        
    current_pos = current.zones[zone_id].valve_position
    source = SourceType.MEASURED if current_mode == "HARDWARE" else SourceType.SIMULATED
    
    cmd = control_manager.create_command(zone_id, current_pos, target, source)
    
    # Auto submit for approval for immediate operational review
    cmd = control_manager.submit_for_approval(cmd.command_id)
    return cmd

@app.get("/api/control/active")
def get_active_command():
    cmd = control_manager.get_active_command()
    if cmd:
        return cmd
    return {"status": "IDLE"}

@app.get("/api/control/history")
def get_commands_history():
    return db_client.get_all_commands(limit=25)

@app.get("/api/events")
def get_events(severity: Optional[str] = None):
    return db_client.get_event_logs(severity=severity, limit=50)

# ─────────────────────────────────────────────
# System / Configuration Endpoints
# ─────────────────────────────────────────────

@app.get("/api/system/config")
def get_system_config():
    global current_mode
    hal = get_active_hal()
    
    # Count calibration points in SQLite
    cal_count = len(db_client.get_calibration_points("A"))
    
    return {
        "mode": current_mode,
        "esp32_ip": esp32_driver.host_ip,
        "esp32_connected": esp32_driver._connected if current_mode == "HARDWARE" else False,
        "calibration_points_count": cal_count
    }

@app.post("/api/system/mode")
def post_system_mode(payload: dict):
    global current_mode
    mode = payload.get("mode")
    if mode not in ["SIMULATION", "HARDWARE"]:
        raise HTTPException(status_code=400, detail="Invalid mode")
        
    current_mode = mode
    
    # Log event
    db_client.log_event(EventLog(
        event_id=uuid.uuid4().hex[:8].upper(),
        timestamp=datetime.now().isoformat(),
        severity="INFO",
        event_type="SYSTEM_MODE_CHANGED",
        message=f"System operation mode toggled to {mode}."
    ))
    return {"status": "success", "mode": current_mode}

@app.post("/api/system/settings")
def post_system_settings(payload: dict):
    ip = payload.get("esp32_ip")
    if not ip:
        raise HTTPException(status_code=400, detail="Missing esp32_ip")
        
    esp32_driver.host_ip = ip
    return {"status": "success", "esp32_ip": ip}

@app.post("/api/system/clear-db")
def post_clear_db():
    try:
        # Purge only telemetry readings to keep config, commands and event logs intact
        with db_client._get_connection() as conn:
            conn.cursor().execute("DELETE FROM telemetry_history")
            conn.commit()
        return {"status": "success", "message": "Telemetry database history purged."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/system/trigger-scenario")
def post_trigger_scenario(payload: dict):
    """Triggers specific physical alterations inside the Simulation Driver."""
    scenario = payload.get("scenario")
    
    if scenario == "NORMAL":
        sim_driver.set_leak(0.0)
        sim_driver.set_pump_degradation(1.0)
        sim_driver.set_tank_level(100.0)
        sim_driver.set_pump_state("ON", 80.0)
        sim_driver.set_valve_position("A", 100.0)
        sim_driver.set_valve_position("B", 100.0)
        sim_driver.set_valve_position("C", 100.0)
        sim_driver.set_fault("flow_A", None)
        twin_state.update_zone_demands({"A": 2.0, "B": 2.0, "C": 2.0})
        
    elif scenario == "ZONE_IMBALANCE":
        sim_driver.set_leak(0.0)
        sim_driver.set_pump_degradation(1.0)
        sim_driver.set_tank_level(100.0)
        sim_driver.set_pump_state("ON", 80.0)
        # Set mismatch positions
        sim_driver.set_valve_position("A", 100.0)
        sim_driver.set_valve_position("B", 20.0)
        sim_driver.set_valve_position("C", 100.0)
        # Setup demands
        twin_state.update_zone_demands({"A": 1.0, "B": 4.0, "C": 2.0})
        
    elif scenario == "SENSOR_FAULT":
        # Force Zone A flow sensor to report exactly 0.0 (stuck fault)
        sim_driver.set_fault("flow_A", 0.0)
        
    elif scenario == "WATER_LOSS":
        # Inject leak coefficient in main line (flow difference)
        sim_driver.set_leak(1.1)
        
    elif scenario == "HIGH_DEMAND":
        twin_state.update_zone_demands({"A": 5.0, "B": 5.0, "C": 5.0})
        
    elif scenario == "LOW_TANK":
        sim_driver.set_tank_level(8.0) # below 10%
        
    elif scenario == "PUMP_DEGRADATION":
        sim_driver.set_pump_degradation(0.60) # 60% capacity
        
    else:
        raise HTTPException(status_code=400, detail=f"Unknown scenario {scenario}")
        
    db_client.log_event(EventLog(
        event_id=uuid.uuid4().hex[:8].upper(),
        timestamp=datetime.now().isoformat(),
        severity="INFO",
        event_type="DEMO_SCENARIO_TRIGGERED",
        message=f"Demo Scenario '{scenario}' triggered in simulation driver."
    ))
    return {"status": "success", "scenario": scenario}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=5000)

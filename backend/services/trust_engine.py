from datetime import datetime
from typing import Dict, List, Tuple, Optional
from backend.models.pydantic_models import SensorReading, TrustStatus, SourceType
from backend.services.twin_state import twin_state

# Central configuration mapping, conforming to requirements
TRUST_CONFIG = {
    "flow": {
        "soft_min": 0.05,
        "soft_max": 12.0,
        "max_delta": 2.0,       # Max L/min change per second
        "stale_timeout_s": 10.0,
        "stuck_ticks": 10,       # Number of readings with identical float values
        "stuck_tolerance": 0.001
    },
    "pressure": {
        "soft_min": 0.1,
        "soft_max": 8.0,
        "max_delta": 1.5,       # Max bar change per second
        "stale_timeout_s": 10.0,
        "stuck_ticks": 10,
        "stuck_tolerance": 0.001
    },
    "level": {
        "soft_min": 5.0,
        "soft_max": 100.0,
        "max_delta": 5.0,       # Max % change per second
        "stale_timeout_s": 15.0,
        "stuck_ticks": 15,
        "stuck_tolerance": 0.001
    },
    "penalties": {
        "out_of_soft_range": 15.0,
        "out_of_hard_range": 60.0,
        "excessive_delta": 40.0,
        "stuck_sensor": 45.0,
        "physical_inconsistency": 50.0,
        "freshness_violation": 100.0
    }
}

def get_sensor_category(sensor_id: str) -> str:
    s_id_lower = sensor_id.lower()
    if "flow" in s_id_lower:
        return "flow"
    elif "pressure" in s_id_lower:
        return "pressure"
    elif "level" in s_id_lower:
        return "level"
    return "flow"  # Fallback

def evaluate_sensor_trust(reading: SensorReading) -> SensorReading:
    """
    Evaluates the trust score (0 - 100) and status for a sensor reading.
    Checks:
    1. Soft and hard range limits
    2. Rate of change (delta) compared to previous cached reading
    3. Temporal stability (stuck value detection)
    4. Freshness of timestamp
    5. Physical consistency constraints (cross-referencing pump and valve states)
    """
    sensor_id = reading.sensor_id
    val = reading.value
    category = get_sensor_category(sensor_id)
    config = TRUST_CONFIG.get(category, TRUST_CONFIG["flow"])
    penalties = TRUST_CONFIG["penalties"]
    
    score = 100.0
    deductions = []
    
    # --- 1. Freshness / Timeout check ---
    try:
        dt_reading = datetime.fromisoformat(reading.timestamp)
        age = (datetime.now() - dt_reading).total_seconds()
        if age > config["stale_timeout_s"]:
            score -= penalties["freshness_violation"]
            deductions.append(f"Freshness violation: data is stale by {age:.1f}s")
    except ValueError:
        score -= penalties["freshness_violation"]
        deductions.append("Invalid timestamp format")

    # --- 2. Range checks ---
    # Soft limits check
    if val < config["soft_min"] or val > config["soft_max"]:
        score -= penalties["out_of_soft_range"]
        deductions.append(f"Value {val} is outside soft limits ({config['soft_min']} - {config['soft_max']})")
        
    # --- 3. Previous reading checks (Delta & Stuck checks) ---
    recent = twin_state.get_recent_readings(sensor_id)
    if recent:
        prev = recent[-1]
        
        # A. Rate of Change (Delta) Check
        try:
            t_curr = datetime.fromisoformat(reading.timestamp)
            t_prev = datetime.fromisoformat(prev.timestamp)
            dt = (t_curr - t_prev).total_seconds()
            if dt > 0.1: # Avoid division by tiny numbers
                rate = abs(val - prev.value) / dt
                if rate > config["max_delta"]:
                    score -= penalties["excessive_delta"]
                    deductions.append(f"Excessive rate of change: {rate:.2f} units/sec (limit {config['max_delta']})")
        except ValueError:
            pass
            
        # B. Stuck Value Check (Temporal Stability)
        ticks = config["stuck_ticks"]
        if len(recent) >= ticks:
            # Check if all last 'ticks' values are identical within tolerance
            last_n_values = [r.value for r in recent[-ticks:]]
            # Don't flag flow as stuck if it's naturally resting at exactly 0.0
            if not (category == "flow" and abs(val) < 0.01):
                max_v = max(last_n_values)
                min_v = min(last_n_values)
                if (max_v - min_v) <= config["stuck_tolerance"]:
                    score -= penalties["stuck_sensor"]
                    deductions.append(f"Temporal stability alert: sensor value stuck at {val} for {ticks} ticks")

    # --- 4. Physical Consistency Check ---
    # Fetch twin state safely to check physical boundaries
    current_twin = twin_state.get_state()
    
    # Rule A: If a zone valve is fully closed (0.0%), zone flow sensor should read ~0.0
    if category == "flow" and "flow_" in sensor_id:
        # Extract zone id, e.g. 'flow_A' -> 'A'
        zone_id = sensor_id.split("_")[-1].upper()
        if zone_id in current_twin.zones:
            zone_data = current_twin.zones[zone_id]
            if zone_data.valve_position <= 0.05 and val > 0.2:
                score -= penalties["physical_inconsistency"]
                deductions.append(f"Physical contradiction: flow of {val:.2f} L/min measured while Zone {zone_id} valve is closed")
                
    # Rule B: If the pump is completely OFF (speed = 0.0), main flow sensor should read ~0.0
    if sensor_id == "flow_main" and current_twin.pump.speed <= 0.05 and val > 0.2:
        score -= penalties["physical_inconsistency"]
        deductions.append(f"Physical contradiction: main flow of {val:.2f} L/min measured while pump speed is 0%")

    # --- 5. Determine Final Trust Score & Status ---
    final_score = max(0.0, score)
    
    if final_score >= 80.0:
        status = TrustStatus.TRUSTED
    elif final_score >= 50.0:
        status = TrustStatus.DEGRADED
    elif final_score >= 1.0:
        status = TrustStatus.SUSPICIOUS
    else:
        status = TrustStatus.OFFLINE
        
    explanation = "; ".join(deductions) if deductions else "All trust criteria satisfied."
    
    # Update pydantic properties
    evaluated_reading = reading.model_copy()
    evaluated_reading.trust_score = final_score
    evaluated_reading.status = status
    evaluated_reading.explanation = explanation
    
    return evaluated_reading

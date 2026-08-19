import math
from typing import Dict, Any, Tuple, Optional
from datetime import datetime
from backend.models.pydantic_models import SensorReading, SourceType, TrustStatus

# Hard constraints for validation
VALIDATION_LIMITS = {
    "flow": {"min": 0.0, "max": 15.0, "unit": "L/min"},
    "pressure": {"min": 0.0, "max": 10.0, "unit": "bar"},
    "level": {"min": 0.0, "max": 100.0, "unit": "%"}
}

def get_sensor_type(sensor_id: str) -> str:
    """Helper to classify sensor type from id."""
    s_id_lower = sensor_id.lower()
    if "flow" in s_id_lower:
        return "flow"
    elif "pressure" in s_id_lower:
        return "pressure"
    elif "level" in s_id_lower:
        return "level"
    return "unknown"

def validate_raw_telemetry(payload: Dict[str, Any]) -> Tuple[Optional[SensorReading], bool, str]:
    """
    Validates a raw sensor payload for:
    - Missing required fields
    - NaN or Infinity values
    - Impossible ranges
    - Time parsing
    
    Returns: (SensorReading if valid, is_valid_boolean, explanation_message)
    """
    sensor_id = payload.get("sensor_id")
    value = payload.get("value")
    timestamp = payload.get("timestamp")
    unit = payload.get("unit")
    source_str = payload.get("source", "MEASURED")
    
    # Check 1: Missing critical fields
    if not sensor_id or value is None:
        return None, False, "Missing sensor_id or value"
        
    # Check 2: Invalid float formats (NaN, Inf)
    try:
        val = float(value)
        if math.isnan(val) or math.isinf(val):
            return None, False, "Value is NaN or Infinity"
    except (ValueError, TypeError):
        return None, False, f"Value '{value}' is not a valid number"
        
    # Set default timestamp if missing
    if not timestamp:
        timestamp = datetime.now().isoformat()
        
    # Set default unit if missing
    sensor_type = get_sensor_type(sensor_id)
    if not unit:
        if sensor_type in VALIDATION_LIMITS:
            unit = VALIDATION_LIMITS[sensor_type]["unit"]
        else:
            unit = "N/A"
            
    # Resolve source
    try:
        source = SourceType(source_str.upper())
    except ValueError:
        source = SourceType.SIMULATED

    # Check 3: Check hard impossible ranges (e.g. negative values, or values order of magnitude too high)
    if sensor_type in VALIDATION_LIMITS:
        limits = VALIDATION_LIMITS[sensor_type]
        if val < 0.0:
            return None, False, f"Negative value {val} not allowed for {sensor_type} sensor"
        # If value is completely out of possible physical limits (e.g., flow rate = 1000 L/min)
        # we reject it immediately at ingestion rather than grading it suspicious
        absolute_limit = limits["max"] * 3.0
        if val > absolute_limit:
            return None, False, f"Value {val} exceeds physical limit of {absolute_limit}"
            
    # If it passes validation, construct SensorReading (will be passed to trust engine)
    reading = SensorReading(
        sensor_id=sensor_id,
        timestamp=timestamp,
        value=val,
        unit=unit,
        source=source,
        quality=1.0,  # Telemetry quality is raw OK
        trust_score=100.0,
        status=TrustStatus.TRUSTED,
        explanation=None
    )
    return reading, True, "Passed validation"

import threading
from datetime import datetime
from typing import Dict, List, Optional

from backend.models.pydantic_models import (
    DigitalTwinState,
    TankState,
    PumpState,
    ZoneState,
    SensorReading,
    WaterLossState,
    TrustStatus,
    SourceType
)

class DigitalTwinStateEngine:
    def __init__(self):
        self._lock = threading.Lock()
        
        # Initialize default Digital Twin state
        self._state = DigitalTwinState(
            tank=TankState(level=100.0, capacity=50.0, status="NORMAL", source=SourceType.SIMULATED),
            pump=PumpState(flow_rate=0.0, speed=0.0, current_draw=0.0, status="OFF", source=SourceType.SIMULATED),
            main_flow=0.0,
            main_pressure=0.0,
            zones={
                "A": ZoneState(zone_id="A", demand=2.0, flow=0.0, pressure=0.0, valve_position=100.0, supply_satisfaction=0.0, trust=100.0, status=TrustStatus.TRUSTED, source=SourceType.SIMULATED),
                "B": ZoneState(zone_id="B", demand=2.0, flow=0.0, pressure=0.0, valve_position=100.0, supply_satisfaction=0.0, trust=100.0, status=TrustStatus.TRUSTED, source=SourceType.SIMULATED),
                "C": ZoneState(zone_id="C", demand=2.0, flow=0.0, pressure=0.0, valve_position=100.0, supply_satisfaction=0.0, trust=100.0, status=TrustStatus.TRUSTED, source=SourceType.SIMULATED)
            },
            water_loss_status=WaterLossState.NORMAL,
            water_loss_flow=0.0,
            water_loss_percentage=0.0,
            water_loss_confidence=100.0,
            network_confidence=100.0,
            active_alerts=[],
            last_update=datetime.now().isoformat()
        )
        
        # In-memory cache for recent readings (useful for trust engine rate-of-change and temporal validation)
        # Structure: { sensor_id: [SensorReading, ... (max 20)] }
        self._recent_telemetry: Dict[str, List[SensorReading]] = {}
        self._max_cache_size = 20

    def get_state(self) -> DigitalTwinState:
        with self._lock:
            # Return a copy by reconstruct or pydantic model copy
            return self._state.model_copy(deep=True)

    def set_state(self, new_state: DigitalTwinState):
        with self._lock:
            self._state = new_state.model_copy(deep=True)
            self._state.last_update = datetime.now().isoformat()

    def update_zone_valves(self, valve_positions: Dict[str, float]):
        """Helper to quickly update valve positions in the twin state."""
        with self._lock:
            for zone_id, pos in valve_positions.items():
                if zone_id in self._state.zones:
                    self._state.zones[zone_id].valve_position = pos
            self._state.last_update = datetime.now().isoformat()

    def update_zone_demands(self, zone_demands: Dict[str, float]):
        """Helper to update zone demands in the twin state."""
        with self._lock:
            for zone_id, dem in zone_demands.items():
                if zone_id in self._state.zones:
                    self._state.zones[zone_id].demand = dem
            self._state.last_update = datetime.now().isoformat()

    def cache_sensor_reading(self, reading: SensorReading):
        with self._lock:
            s_id = reading.sensor_id
            if s_id not in self._recent_telemetry:
                self._recent_telemetry[s_id] = []
            
            self._recent_telemetry[s_id].append(reading.model_copy(deep=True))
            
            # Bound cache size
            if len(self._recent_telemetry[s_id]) > self._max_cache_size:
                self._recent_telemetry[s_id].pop(0)

    def get_recent_readings(self, sensor_id: str) -> List[SensorReading]:
        with self._lock:
            if sensor_id not in self._recent_telemetry:
                return []
            return [r.model_copy(deep=True) for r in self._recent_telemetry[sensor_id]]

    def get_last_sensor_reading(self, sensor_id: str) -> Optional[SensorReading]:
        with self._lock:
            readings = self._recent_telemetry.get(sensor_id, [])
            if not readings:
                return None
            return readings[-1].model_copy(deep=True)

# Singleton state engine
twin_state = DigitalTwinStateEngine()

import time
import math
from typing import Dict
from backend.hardware.base import BaseHAL
from backend.services.simulator import run_hydraulic_step

class SimulationDriver(BaseHAL):
    def __init__(self):
        # Simulated physical state registers
        self._valve_positions: Dict[str, float] = {"A": 100.0, "B": 100.0, "C": 100.0}
        self._target_valves: Dict[str, float] = {"A": 100.0, "B": 100.0, "C": 100.0}
        
        self._pump_status = "OFF"
        self._pump_speed = 0.0
        self._target_pump_speed = 0.0
        self._pump_current = 0.0
        
        self._tank_level = 100.0
        self._leak_coefficient = 0.0
        self._pump_degradation = 1.0
        
        # Mock faulty sensors for demo scenarios
        # Structure: { sensor_id: override_value }
        self._sensor_faults: Dict[str, float] = {}

        self._last_tick_time = time.time()

    def set_fault(self, sensor_id: str, value: Optional[float]):
        """Sets a sensor fault override. If value is None, clears the fault."""
        if value is None:
            self._sensor_faults.pop(sensor_id, None)
        else:
            self._sensor_faults[sensor_id] = value

    def set_leak(self, coefficient: float):
        """Alters the physical leak coefficient in the simulation."""
        self._leak_coefficient = coefficient

    def set_pump_degradation(self, degradation: float):
        """Sets pump degradation factor (e.g. 0.7 for degraded)."""
        self._pump_degradation = degradation

    def set_tank_level(self, level: float):
        """Sets the simulated tank level."""
        self._tank_level = max(0.0, min(100.0, level))

    def _update_physical_transitions(self):
        """
        Simulates slow physical transitions for valve positions (servo rotation delay)
        and pump speed ramp-ups. Moves them towards targets.
        """
        now = time.time()
        dt = max(0.1, min(1.0, now - self._last_tick_time))
        self._last_tick_time = now

        # 1. Servo movement rate: max 25% opening/closing change per second
        servo_speed = 25.0 # % per second
        for zone in ["A", "B", "C"]:
            target = self._target_valves[zone]
            current = self._valve_positions[zone]
            if abs(current - target) > 0.1:
                direction = 1.0 if target > current else -1.0
                change = direction * servo_speed * dt
                # Clamp to avoid overshoot
                if direction > 0:
                    self._valve_positions[zone] = min(target, current + change)
                else:
                    self._valve_positions[zone] = max(target, current + change)

        # 2. Pump speed transition: max 40% change per second
        pump_ramp_speed = 40.0
        if self._pump_status == "ON":
            target_speed = self._target_pump_speed
        else:
            target_speed = 0.0
            
        current_speed = self._pump_speed
        if abs(current_speed - target_speed) > 0.1:
            direction = 1.0 if target_speed > current_speed else -1.0
            change = direction * pump_ramp_speed * dt
            if direction > 0:
                self._pump_speed = min(target_speed, current_speed + change)
            else:
                self._pump_speed = max(target_speed, current_speed + change)

    def read_sensor_state(self) -> dict:
        self._update_physical_transitions()
        
        # Demands for physical system (fixed expectations for standard calculations)
        demands = {"A": 2.0, "B": 2.0, "C": 2.0}
        
        # Run hydraulic step
        q_main, p_main, z_flows, z_pressures, _, leak_flow = run_hydraulic_step(
            valve_positions=self._valve_positions,
            zone_demands=demands,
            tank_level=self._tank_level,
            pump_speed=self._pump_speed,
            pump_degradation=self._pump_degradation,
            leak_coefficient=self._leak_coefficient
        )

        # Update electrical current draw
        if self._pump_speed > 0.0:
            self._pump_current = (self._pump_speed / 100.0) * 2.8 * (1.0 + q_main / 15.0)
        else:
            self._pump_current = 0.0

        # Inject realistic noise (deterministic sine wave to avoid random jumps)
        t = time.time()
        noise_f = 0.05 * math.sin(t * 1.5)  # Flow noise (+/- 0.05 L/m)
        noise_p = 0.02 * math.cos(t * 2.0)  # Pressure noise (+/- 0.02 bar)

        # Build telemetry state payload
        telemetry = {
            "level_tank": round(max(0.0, self._tank_level + 0.1 * math.sin(t * 0.1)), 1),
            "flow_main": round(max(0.0, q_main + (noise_f if q_main > 0.1 else 0.0)), 2),
            "pressure_main": round(max(0.2, p_main + (noise_p if p_main > 0.21 else 0.0)), 2),
            "flow_A": round(max(0.0, z_flows["A"] + (noise_f if z_flows["A"] > 0.1 else 0.0)), 2),
            "pressure_A": round(max(0.2, z_pressures["A"] + (noise_p if z_pressures["A"] > 0.21 else 0.0)), 2),
            "flow_B": round(max(0.0, z_flows["B"] + (noise_f if z_flows["B"] > 0.1 else 0.0)), 2),
            "pressure_B": round(max(0.2, z_pressures["B"] + (noise_p if z_pressures["B"] > 0.21 else 0.0)), 2),
            "flow_C": round(max(0.0, z_flows["C"] + (noise_f if z_flows["C"] > 0.1 else 0.0)), 2),
            "pressure_C": round(max(0.2, z_pressures["C"] + (noise_p if z_pressures["C"] > 0.21 else 0.0)), 2),
        }

        # Apply sensor overrides (simulating sensor faults)
        for s_id, val in self._sensor_faults.items():
            if s_id in telemetry:
                telemetry[s_id] = val

        return telemetry

    def get_valve_state(self, zone_id: str) -> float:
        return round(self._valve_positions.get(zone_id, 100.0), 1)

    def set_valve_position(self, zone_id: str, position: float) -> bool:
        if zone_id in self._target_valves:
            self._target_valves[zone_id] = max(0.0, min(100.0, position))
            return True
        return False

    def get_pump_state(self) -> dict:
        return {
            "speed": round(self._pump_speed, 1),
            "status": self._pump_status,
            "current": round(self._pump_current, 2)
        }

    def set_pump_state(self, status: str, speed: float) -> bool:
        if status in ["ON", "OFF"]:
            self._pump_status = status
            self._target_pump_speed = max(0.0, min(100.0, speed))
            return True
        return False

    def get_connection_status(self) -> bool:
        # Simulated driver is always "connected" to its registers
        return True

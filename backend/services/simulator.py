import math
import uuid
from typing import Dict, List, Tuple, Optional
from datetime import datetime
from backend.models.pydantic_models import Scenario, DigitalTwinState, SourceType

# Network constants
R_PIPE = 0.045       # Main pipe friction coefficient (bar/(L/min)^2)
R_NOZZLE = 0.08      # Zone nozzle flow resistance (bar/(L/min)^2)
C_MAX = 2.4          # Max valve discharge coefficient at 100% open
P_GRAV_MAX = 1.5     # Gravity head pressure at 100% tank level (bar)
P_PUMP_MAX = 4.5     # Max pump boost pressure (bar)
P_OUTLET_MIN = 0.2   # Minimum atmospheric pressure reference (bar)

# Constraint thresholds
MIN_ZONE_PRESSURE = 0.21        # bar
MAX_ZONE_PRESSURE = 2.5         # bar

def compute_valve_cv(position: float) -> float:
    """
    Computes the non-linear discharge coefficient (Cv) based on valve opening %.
    Uses an equal-percentage type exponential curve where opening a valve from
    0% -> 50% yields very little flow, and 50% -> 100% yields rapid flow.
    """
    if position <= 0.0:
        return 0.0
    if position >= 100.0:
        return C_MAX
    # Equal-percentage characteristic equation
    x = position / 100.0
    return C_MAX * (math.exp(3.0 * x) - 1.0) / (math.exp(3.0) - 1.0)

def run_hydraulic_step(
    valve_positions: Dict[str, float],
    zone_demands: Dict[str, float],
    tank_level: float,          # 0 - 100 %
    pump_speed: float,          # 0 - 100 %
    pump_degradation: float = 1.0, # 1.0 = brand new, 0.0 = completely broken
    leak_coefficient: float = 0.0  # Leak flow coefficient (0.0 = no leak)
) -> Tuple[float, float, Dict[str, float], Dict[str, float], Dict[str, float], float]:
    """
    Solves the hydraulic network equations.
    Returns: (main_flow, main_pressure, zone_flows, zone_pressures, zone_satisfactions, leak_flow)
    """
    p_grav = (tank_level / 100.0) * P_GRAV_MAX if tank_level > 0.0 else 0.0
    speed_fraction = pump_speed / 100.0
    p_pump = speed_fraction * speed_fraction * P_PUMP_MAX * pump_degradation
    p_source_ideal = p_grav + p_pump
    
    if p_source_ideal <= P_OUTLET_MIN:
        return (
            0.0,
            P_OUTLET_MIN,
            {z: 0.0 for z in valve_positions},
            {z: P_OUTLET_MIN for z in valve_positions},
            {z: 0.0 for z in valve_positions},
            0.0
        )
        
    cvs = {zone: compute_valve_cv(pos) for zone, pos in valve_positions.items()}
    s_valves = sum(cvs.values())
    s_effective = s_valves + leak_coefficient
    
    if s_effective <= 0.0:
        return (
            0.0,
            p_source_ideal,
            {z: 0.0 for z in valve_positions},
            {z: p_source_ideal for z in valve_positions},
            {z: 0.0 for z in valve_positions},
            0.0
        )

    numerator = (s_effective ** 2) * (p_source_ideal - P_OUTLET_MIN)
    denominator = 1.0 + (s_effective ** 2) * R_PIPE
    q_main_sq = max(0.0, numerator / denominator)
    q_main = math.sqrt(q_main_sq)
    
    p_main = max(P_OUTLET_MIN, p_source_ideal - R_PIPE * q_main_sq)
    
    zone_flows = {}
    zone_pressures = {}
    zone_satisfactions = {}
    
    for zone, cv in cvs.items():
        if s_effective > 0.0:
            q_zone = q_main * (cv / s_effective)
        else:
            q_zone = 0.0
            
        zone_flows[zone] = q_zone
        p_zone = P_OUTLET_MIN + R_NOZZLE * (q_zone ** 2)
        zone_pressures[zone] = p_zone
        
        demand = zone_demands.get(zone, 2.0)
        if demand > 0.0:
            satisfaction = min(1.0, q_zone / demand)
        else:
            satisfaction = 1.0
            
        zone_satisfactions[zone] = satisfaction
        
    if s_effective > 0.0:
        leak_flow = q_main * (leak_coefficient / s_effective)
    else:
        leak_flow = 0.0
        
    return q_main, p_main, zone_flows, zone_pressures, zone_satisfactions, leak_flow


class WhatIfSimulationEngine:
    def __init__(self):
        pass

    def run_scenario(
        self,
        name: str,
        description: str,
        overrides: Dict[str, float],
        current_state: DigitalTwinState,
        leak_coefficient: float = 0.0
    ) -> Scenario:
        """
        Runs a simulated what-if scenario based on overrides against the current state.
        Overrides can include:
        - 'demand_A', 'demand_B', 'demand_C'
        - 'valve_A', 'valve_B', 'valve_C'
        - 'pump_speed'
        - 'tank_level'
        """
        # Resolve valve configurations
        valve_positions = {
            "A": overrides.get("valve_A", current_state.zones["A"].valve_position),
            "B": overrides.get("valve_B", current_state.zones["B"].valve_position),
            "C": overrides.get("valve_C", current_state.zones["C"].valve_position)
        }
        
        # Resolve demands
        zone_demands = {
            "A": overrides.get("demand_A", current_state.zones["A"].demand),
            "B": overrides.get("demand_B", current_state.zones["B"].demand),
            "C": overrides.get("demand_C", current_state.zones["C"].demand)
        }
        
        # Resolve pump speed and tank level
        tank_level = overrides.get("tank_level", current_state.tank.level)
        pump_speed = overrides.get("pump_speed", current_state.pump.speed)
        
        # Get pump status to check degradation
        pump_degradation = 1.0
        if current_state.pump.status == "DEGRADED":
            pump_degradation = 0.70
            
        # Run calculation
        q_main, p_main, z_flows, z_pressures, z_satisfactions, leak_flow = run_hydraulic_step(
            valve_positions=valve_positions,
            zone_demands=zone_demands,
            tank_level=tank_level,
            pump_speed=pump_speed,
            pump_degradation=pump_degradation,
            leak_coefficient=leak_coefficient
        )
        
        # Validate constraints
        violations = []
        for zone, p in z_pressures.items():
            if zone_demands.get(zone, 0.0) > 0.1 and p < MIN_ZONE_PRESSURE:
                violations.append(f"Zone {zone} pressure drops below {MIN_ZONE_PRESSURE} bar threshold")
            if p > MAX_ZONE_PRESSURE:
                violations.append(f"Zone {zone} pressure exceeds safety threshold of {MAX_ZONE_PRESSURE} bar")
                
        if q_main > 14.5:
            violations.append("Main flow rate exceeds pump design capacity")
            
        # Calculate overall scenario score
        avg_sat = sum(z_satisfactions.values()) / len(z_satisfactions) if z_satisfactions else 0.0
        min_sat = min(z_satisfactions.values()) if z_satisfactions else 0.0
        
        # Penalties:
        # - Deduct for low minimum satisfaction (inequity)
        # - Deduct for water loss rate (leak)
        # - Deduct heavily for safety violations
        leak_penalty = leak_flow * 10.0
        violation_penalty = len(violations) * 20.0
        equity_penalty = (1.0 - min_sat) * 15.0
        
        score = (avg_sat * 100.0) - leak_penalty - violation_penalty - equity_penalty
        score = max(0.0, min(100.0, score))
        
        inputs = {
            "demand_A": zone_demands["A"],
            "demand_B": zone_demands["B"],
            "demand_C": zone_demands["C"],
            "valve_A": valve_positions["A"],
            "valve_B": valve_positions["B"],
            "valve_C": valve_positions["C"],
            "tank_level": tank_level,
            "pump_speed": pump_speed
        }
        
        return Scenario(
            scenario_id=uuid.uuid4().hex[:8].upper(),
            name=name,
            description=description,
            inputs=inputs,
            predicted_flows={
                "main": q_main,
                "A": z_flows["A"],
                "B": z_flows["B"],
                "C": z_flows["C"]
            },
            predicted_pressures={
                "main": p_main,
                "A": z_pressures["A"],
                "B": z_pressures["B"],
                "C": z_pressures["C"]
            },
            demand_satisfaction=z_satisfactions,
            water_loss_estimate=leak_flow,
            confidence=95.0 if current_state.network_confidence > 80.0 else current_state.network_confidence,
            constraint_violations=violations,
            score=score
        )

# Singleton scenario simulator
simulation_engine = WhatIfSimulationEngine()

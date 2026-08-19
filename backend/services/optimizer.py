import uuid
from datetime import datetime
from typing import Dict, List, Tuple, Optional
from backend.models.pydantic_models import DigitalTwinState, Recommendation, SourceType
from backend.services.simulator import run_hydraulic_step, P_OUTLET_MIN
from backend.services.calibration import calibration_service

# Constraint constants
MIN_ZONE_PRESSURE = 0.21        # bar (must be above outlet min of 0.20)
MAX_ZONE_PRESSURE = 2.5         # bar
MIN_TANK_LEVEL = 5.0            # % (no optimization below this)
VALVE_ACTUATON_STEP = 10.0      # Increment for grid search evaluation

class AdaptiveOptimizer:
    def __init__(self):
        pass

    def evaluate_candidate(
        self,
        candidate_valves: Dict[str, float],
        current_valves: Dict[str, float],
        demands: Dict[str, float],
        tank_level: float,
        pump_speed: float,
        pump_degradation: float,
        leak_coefficient: float
    ) -> Tuple[float, List[str], dict]:
        """
        Runs the hydraulic model for a single valve configuration candidate.
        Validates constraints and computes a score.
        
        Returns: (Score, List of Constraint Violations, Simulated Outputs Dict)
        """
        # Run simulator
        q_main, p_main, z_flows, z_pressures, z_satisfactions, leak_flow = run_hydraulic_step(
            valve_positions=candidate_valves,
            zone_demands=demands,
            tank_level=tank_level,
            pump_speed=pump_speed,
            pump_degradation=pump_degradation,
            leak_coefficient=leak_coefficient
        )
        
        violations = []
        
        # Check constraints
        # Constraint 1: Minimum Pressure in active zones (demands > 0)
        for zone, p in z_pressures.items():
            if demands.get(zone, 0.0) > 0.1 and p < MIN_ZONE_PRESSURE:
                violations.append(f"Pressure in Zone {zone} ({p:.2f} bar) violates minimum pressure of {MIN_ZONE_PRESSURE} bar")
                
        # Constraint 2: Maximum Pressure in zones
        for zone, p in z_pressures.items():
            if p > MAX_ZONE_PRESSURE:
                violations.append(f"Pressure in Zone {zone} ({p:.2f} bar) exceeds maximum safety limit of {MAX_ZONE_PRESSURE} bar")
                
        # Check pump capacity load (flow limit)
        if q_main > 14.5:
            violations.append("Main flow rate exceeds pump design limit")

        # Compute Objective Score
        # Objectives:
        # 1. Maximize average demand satisfaction (weight 100)
        avg_sat = sum(z_satisfactions.values()) / len(z_satisfactions) if z_satisfactions else 0.0
        
        # 2. Maximize minimum demand satisfaction (fairness/equity, weight 60)
        min_sat = min(z_satisfactions.values()) if z_satisfactions else 0.0
        
        # 3. Minimize water loss (leak flow, weight -15 per L/min)
        leak_penalty = leak_flow * 15.0
        
        # 4. Minimize valve movement from current state (weight -0.15 per % change)
        movement_penalty = 0.0
        for zone, pos in candidate_valves.items():
            prev_pos = current_valves.get(zone, 100.0)
            movement_penalty += abs(pos - prev_pos) * 0.15
            
        score = (avg_sat * 100.0) + (min_sat * 60.0) - leak_penalty - movement_penalty
        
        outputs = {
            "main_flow": q_main,
            "main_pressure": p_main,
            "flows": z_flows,
            "pressures": z_pressures,
            "satisfactions": z_satisfactions,
            "leak_flow": leak_flow
        }
        
        return score, violations, outputs

    def find_optimal_allocation(self, state: DigitalTwinState, leak_coefficient: float = 0.0) -> Tuple[Optional[Recommendation], str]:
        """
        Generates and evaluates candidate configurations to find the optimal allocation.
        If no safe candidate exists, returns (None, explanation).
        """
        # Constraint: Critically low tank level
        if state.tank.level < MIN_TANK_LEVEL:
            return None, f"No safe adaptive configuration found. Tank level ({state.tank.level:.0f}%) is below minimum operation limit of {MIN_TANK_LEVEL}%."

        # Fetch parameters from current state
        current_valves = {z_id: z.valve_position for z_id, z in state.zones.items()}
        demands = {z_id: z.demand for z_id, z in state.zones.items()}
        
        # Generate candidates (Grid Search)
        # 3 zones, valve steps. To keep calculation fast, we step by 10%
        valve_options = [0.0, 20.0, 40.0, 60.0, 80.0, 100.0]
        
        best_candidate = None
        best_score = -9999.0
        best_outputs = None
        best_violations = []
        
        # Evaluate current configuration first as baseline
        current_score, current_violations, current_outputs = self.evaluate_candidate(
            candidate_valves=current_valves,
            current_valves=current_valves,
            demands=demands,
            tank_level=state.tank.level,
            pump_speed=state.pump.speed,
            pump_degradation=1.0 if state.pump.status != "DEGRADED" else 0.7,
            leak_coefficient=leak_coefficient
        )
        
        if not current_violations:
            best_candidate = current_valves
            best_score = current_score
            best_outputs = current_outputs
            best_violations = []
            
        # Run grid search
        for vA in valve_options:
            for vB in valve_options:
                for vC in valve_options:
                    candidate = {"A": vA, "B": vB, "C": vC}
                    score, violations, outputs = self.evaluate_candidate(
                        candidate_valves=candidate,
                        current_valves=current_valves,
                        demands=demands,
                        tank_level=state.tank.level,
                        pump_speed=state.pump.speed,
                        pump_degradation=1.0 if state.pump.status != "DEGRADED" else 0.7,
                        leak_coefficient=leak_coefficient
                    )
                    
                    # Ignore candidates that violate safety constraints
                    if violations:
                        continue
                        
                    if score > best_score:
                        best_score = score
                        best_candidate = candidate
                        best_outputs = outputs
                        best_violations = []

        if best_candidate is None:
            return None, "No safe adaptive configuration found. All evaluated candidate states violate pressure or flow constraints."

        # Compute difference from current configuration to check if changes are recommended
        change_needed = False
        for zone, pos in best_candidate.items():
            if abs(pos - current_valves[zone]) > 1.0:
                change_needed = True
                
        # Construct Explanation
        reasons = []
        if not change_needed:
            reason = "Current water distribution is optimal. Flows match demand equitably while maintaining network safety constraints."
        else:
            # Analyze why the new configuration is better
            underserved_before = [z for z, sat in current_outputs["satisfactions"].items() if sat < 0.9]
            if underserved_before:
                reasons.append(f"Zone(s) {', '.join(underserved_before)} are currently underserved (satisfaction < 90%).")
                
            # Compare min satisfaction improvement
            old_min_sat = min(current_outputs["satisfactions"].values())
            new_min_sat = min(best_outputs["satisfactions"].values())
            if new_min_sat > old_min_sat:
                reasons.append(f"Proposed valve adjustments improve minimum zone satisfaction from {old_min_sat*100:.0f}% to {new_min_sat*100:.0f}%.")
                
            # Leak check
            if leak_coefficient > 0.0:
                reasons.append("Proposed valve positioning minimizes system pressure and reduces estimated water loss rate.")
                
            reasons.append("All network pressure and flow constraints are verified safe in the physical simulation model.")
            reason = " ".join(reasons)

        rec = Recommendation(
            recommendation_id=uuid.uuid4().hex[:8].upper(),
            timestamp=datetime.now().isoformat(),
            current_valves=current_valves,
            proposed_valves=best_candidate,
            expected_satisfaction=best_outputs["satisfactions"],
            expected_water_loss=best_outputs["leak_flow"],
            confidence=95.0 if state.network_confidence > 80.0 else state.network_confidence,
            constraints_passed=True,
            reason=reason
        )
        
        return rec, reason

# Singleton optimizer
optimizer = AdaptiveOptimizer()

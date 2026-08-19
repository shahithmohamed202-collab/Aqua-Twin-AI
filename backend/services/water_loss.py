from typing import Dict, List, Tuple, Optional
from backend.models.pydantic_models import WaterLossState, DigitalTwinState
from backend.services.twin_state import twin_state

# Parameters for leak analysis
LEAK_TOLERANCE_PERCENT = 5.0  # Safe range for normal sensor discrepancies
WATCH_THRESHOLD_PERCENT = 10.0
POSSIBLE_LOSS_THRESHOLD_PERCENT = 20.0
HIGH_RISK_THRESHOLD_PERCENT = 35.0

class WaterLossService:
    def __init__(self):
        # Track persistent cycles where discrepancy exceeds thresholds
        # Structure: { threshold_name: count_of_cycles }
        self._consecutive_cycles = 0

    def analyze_water_balance(self, state: DigitalTwinState) -> Tuple[WaterLossState, float, float, float, str]:
        """
        Analyzes the flow balance of the network.
        Difference = Main Flow - Sum(Zone Flows)
        
        Considers:
        - Sensor trust (reduces confidence if sensor trust is degraded/suspicious)
        - Discrepancy persistence
        - Measurement tolerances
        
        Returns: (WaterLossState, difference_flow, difference_percent, confidence, explanation)
        """
        main_flow = state.main_flow
        
        # 1. Sum up zone flows, but note their trust scores
        zone_flows_sum = 0.0
        zone_trusts = []
        for zone_id, zone in state.zones.items():
            zone_flows_sum += zone.flow
            zone_trusts.append(zone.trust)
            
        # Get main flow sensor trust (assumes it is stored in database/history)
        # We fetch the last reading of main flow sensor from twin_state cache
        main_reading = twin_state.get_last_sensor_reading("flow_main")
        main_trust = main_reading.trust_score if main_reading else 100.0
        
        # Calculate raw difference
        diff_flow = main_flow - zone_flows_sum
        
        # If flow is near zero, difference is negligible
        if main_flow < 0.2:
            self._consecutive_cycles = 0
            return (
                WaterLossState.NORMAL, 
                0.0, 
                0.0, 
                100.0, 
                "System idle or very low flow. Water balance is normal."
            )
            
        # Percentage difference relative to main flow
        diff_percent = (diff_flow / main_flow) * 100.0
        
        # 2. Evaluate Sensor Trust Weighting
        # If any sensor is suspicious/degraded, we reduce the confidence of our assessment
        min_zone_trust = min(zone_trusts) if zone_trusts else 100.0
        avg_trust = (main_trust + sum(zone_trusts)) / (1 + len(zone_trusts))
        
        # 3. Persistence Checks
        if diff_percent >= WATCH_THRESHOLD_PERCENT:
            self._consecutive_cycles += 1
        else:
            self._consecutive_cycles = max(0, self._consecutive_cycles - 1)
            
        # 4. State Classification (incorporates persistence and tolerance)
        if diff_percent < LEAK_TOLERANCE_PERCENT:
            status = WaterLossState.NORMAL
            explanation = "Main flow matches sum of zone flows within safe tolerance."
            base_confidence = 100.0
        elif diff_percent < WATCH_THRESHOLD_PERCENT:
            status = WaterLossState.NORMAL
            explanation = f"Minor flow discrepancy of {diff_percent:.1f}% detected. Within sensor measurement tolerance."
            base_confidence = 90.0
        elif diff_percent < POSSIBLE_LOSS_THRESHOLD_PERCENT:
            status = WaterLossState.WATCH
            explanation = f"Discrepancy of {diff_percent:.1f}% ({diff_flow:.2f} L/min) observed. Monitoring for persistence."
            base_confidence = 80.0
        elif diff_percent < HIGH_RISK_THRESHOLD_PERCENT:
            if self._consecutive_cycles >= 3:
                status = WaterLossState.POSSIBLE_WATER_LOSS
                explanation = f"Discrepancy of {diff_percent:.1f}% sustained for {self._consecutive_cycles} cycles. High likelihood of water loss."
                base_confidence = 85.0
            else:
                status = WaterLossState.WATCH
                explanation = f"Significant discrepancy of {diff_percent:.1f}% detected. Awaiting persistence verification ({self._consecutive_cycles}/3 cycles)."
                base_confidence = 65.0
        else:
            # High risk
            if self._consecutive_cycles >= 2:
                status = WaterLossState.HIGH_WATER_LOSS_RISK
                explanation = f"Critical discrepancy of {diff_percent:.1f}% ({diff_flow:.2f} L/min) verified. Immediate inspection recommended."
                base_confidence = 95.0
            else:
                status = WaterLossState.POSSIBLE_WATER_LOSS
                explanation = f"Critical discrepancy of {diff_percent:.1f}% detected. Verifying persistence ({self._consecutive_cycles}/2 cycles)."
                base_confidence = 75.0
                
        # 5. Apply Trust Penalty to Confidence
        # If sensors have low trust, we scale down the leak detection confidence
        # For example, if average trust is 60%, the leak detection confidence is scaled by 0.6
        trust_factor = avg_trust / 100.0
        final_confidence = base_confidence * trust_factor
        
        # Adjust explanation if trust is low
        if min_zone_trust < 50.0:
            explanation += f" Note: Assessment confidence reduced due to low trust on some zone sensors (min trust: {min_zone_trust:.0f}%)."
        elif main_trust < 50.0:
            explanation += f" Note: Assessment confidence reduced due to suspicious main flow sensor (trust: {main_trust:.0f}%)."
            
        return status, diff_flow, diff_percent, final_confidence, explanation

# Singleton water-loss service
water_loss_service = WaterLossService()

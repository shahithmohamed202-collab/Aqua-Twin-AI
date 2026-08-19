from typing import Dict, List, Tuple
from backend.database.db_client import db_client
from backend.services.simulator import compute_valve_cv

class ValveCalibrationService:
    def __init__(self):
        # Local cache of calibration points: { zone_id: [(valve_position, cv), ...] }
        self._cache: Dict[str, List[Tuple[float, float]]] = {}
        self._load_all_calibration_points()

    def _load_all_calibration_points(self):
        """Loads calibration data from SQLite and computes Cv for each point."""
        for zone in ["A", "B", "C"]:
            points = db_client.get_calibration_points(zone)
            cv_points = []
            
            # Ensure boundaries are explicitly added if not present
            has_zero = False
            has_hundred = False
            
            for pt in points:
                pos = pt["valve_position"]
                flow = pt["observed_flow"]
                p_diff = pt["pressure_diff"]
                
                if pos == 0.0:
                    has_zero = True
                if pos == 100.0:
                    has_hundred = True
                
                # Compute empirical Cv = Q / sqrt(dP)
                # Avoid division by zero
                dp = max(0.001, p_diff)
                cv = flow / (dp ** 0.5)
                cv_points.append((pos, cv))
                
            # Add boundary points if not in database
            if not has_zero:
                cv_points.append((0.0, 0.0))
            if not has_hundred and not cv_points:
                # If no data at all, let load_all_calibration_points keep it empty
                pass
                
            # Sort by valve position
            cv_points.sort(key=lambda item: item[0])
            self._cache[zone] = cv_points

    def add_calibration_point(self, zone_id: str, valve_position: float, observed_flow: float, pressure_diff: float, pump_speed: float):
        """Saves a new calibration measurement to SQLite and refreshes the cache."""
        db_client.save_calibration_point(zone_id, valve_position, observed_flow, pressure_diff, pump_speed)
        self._load_all_calibration_points()

    def get_calibrated_cv(self, zone_id: str, valve_position: float) -> Tuple[float, bool]:
        """
        Retrieves the discharge coefficient Cv for a given zone and valve position.
        If calibration data exists, performs linear interpolation.
        Returns: (Cv value, is_calibrated)
        """
        points = self._cache.get(zone_id, [])
        
        # We need at least 2 points (e.g. 0% and 100%) to interpolate safely
        # If database has no entries, points will only contain (0.0, 0.0) from helper
        if len(points) < 2:
            # Fall back to theoretical non-linear model
            theoretical_cv = compute_valve_cv(valve_position)
            return theoretical_cv, False
            
        # Perform 1D Linear Interpolation
        # Since points are sorted by position:
        # Edge cases
        if valve_position <= points[0][0]:
            return points[0][1], True
        if valve_position >= points[-1][0]:
            return points[-1][1], True
            
        # Find interval
        for i in range(len(points) - 1):
            x0, y0 = points[i]
            x1, y1 = points[i+1]
            if x0 <= valve_position <= x1:
                # Interpolation formula: y = y0 + (x - x0) * (y1 - y0) / (x1 - x0)
                if x1 == x0:
                    return y0, True
                y = y0 + (valve_position - x0) * (y1 - y0) / (x1 - x0)
                return y, True
                
        # Final fallback
        return compute_valve_cv(valve_position), False

    def preload_baseline_calibration(self):
        """Preloads realistic calibration points if none exist in the database."""
        for zone in ["A", "B", "C"]:
            existing = db_client.get_calibration_points(zone)
            if not existing:
                # Preload 5 standard points: 0%, 25%, 50%, 75%, 100%
                # Based on simulator default with minor variance
                # Pump speed=100%, Tank=100% => p_source = 6.0bar
                # Let's say dP across valve is around 1.5bar
                dp = 1.74
                for pos in [0.0, 25.0, 50.0, 75.0, 100.0]:
                    # Compute theoretical Cv
                    cv = compute_valve_cv(pos)
                    # Q = Cv * sqrt(dP)
                    # Add minor variance for realism (e.g. -2% to +2%)
                    variance = 1.0 + (hash(zone + str(pos)) % 5 - 2) * 0.015
                    flow = cv * (dp ** 0.5) * variance
                    self.add_calibration_point(zone, pos, flow, dp, 100.0)

# Singleton calibration service
calibration_service = ValveCalibrationService()

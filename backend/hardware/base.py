from abc import ABC, abstractmethod

class BaseHAL(ABC):
    @abstractmethod
    def read_sensor_state(self) -> dict:
        """
        Reads values from sensors.
        Returns:
            dict: {
                "level_tank": float,     # %
                "flow_main": float,      # L/min
                "pressure_main": float,  # bar
                "flow_A": float,         # L/min
                "pressure_A": float,     # bar
                "flow_B": float,         # L/min
                "pressure_B": float,     # bar
                "flow_C": float,         # L/min
                "pressure_C": float,     # bar
            }
        """
        pass

    @abstractmethod
    def get_valve_state(self, zone_id: str) -> float:
        """
        Returns the current position (0 - 100 %) of the valve in the specified zone.
        """
        pass

    @abstractmethod
    def set_valve_position(self, zone_id: str, position: float) -> bool:
        """
        Commands the valve in the specified zone to move to the target position (0 - 100 %).
        Returns True if command was successfully dispatched.
        """
        pass

    @abstractmethod
    def get_pump_state(self) -> dict:
        """
        Returns:
            dict: {
                "speed": float,   # 0 - 100 %
                "status": str,    # "ON" or "OFF"
                "current": float  # Amperes
            }
        """
        pass

    @abstractmethod
    def set_pump_state(self, status: str, speed: float) -> bool:
        """
        Controls the pump status ("ON"/"OFF") and speed percentage.
        Returns True if command was successfully dispatched.
        """
        pass

    @abstractmethod
    def get_connection_status(self) -> bool:
        """
        Returns True if the driver is successfully connected to the physical/simulated hardware.
        """
        pass

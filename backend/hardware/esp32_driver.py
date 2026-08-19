import httpx
import logging
from typing import Dict, Optional
from backend.hardware.base import BaseHAL

LOGGER = logging.getLogger("hardware.esp32")

class ESP32Driver(BaseHAL):
    def __init__(self, host_ip: str = "192.168.1.100", timeout_s: float = 2.0):
        self._host_ip = host_ip
        self._timeout = timeout_s
        self._connected = False
        
        # Local registers tracking last sent targets
        self._valves = {"A": 100.0, "B": 100.0, "C": 100.0}
        self._pump_status = "OFF"
        self._pump_speed = 0.0

    @property
    def host_ip(self) -> str:
        return self._host_ip

    @host_ip.setter
    def host_ip(self, ip: str):
        self._host_ip = ip

    def _get_url(self, path: str) -> str:
        return f"http://{self._host_ip}{path}"

    def read_sensor_state(self) -> dict:
        """Queries the ESP32 endpoint for live sensor telemetry."""
        default_zero_telemetry = {
            "level_tank": 0.0,
            "flow_main": 0.0,
            "pressure_main": 0.2,
            "flow_A": 0.0,
            "pressure_A": 0.2,
            "flow_B": 0.0,
            "pressure_B": 0.2,
            "flow_C": 0.0,
            "pressure_C": 0.2,
        }
        
        try:
            # Send GET request to microcontroller
            r = httpx.get(self._get_url("/telemetry"), timeout=self._timeout)
            if r.status_code == 200:
                self._connected = True
                data = r.json()
                # Ensure all required keys exist, fill defaults if missing
                telemetry = {}
                for key, default in default_zero_telemetry.items():
                    telemetry[key] = float(data.get(key, default))
                return telemetry
            else:
                self._connected = False
                LOGGER.warning(f"ESP32 returned error status code: {r.status_code}")
        except (httpx.RequestError, httpx.TimeoutException) as e:
            self._connected = False
            # Silently throttle log spam
            # LOGGER.debug(f"ESP32 Connection failed: {e}")
            pass
            
        return default_zero_telemetry

    def get_valve_state(self, zone_id: str) -> float:
        # If connected, we might query the ESP32 directly:
        # In a real ESP32 implementation, we check local register caching first
        return self._valves.get(zone_id, 100.0)

    def set_valve_position(self, zone_id: str, position: float) -> bool:
        """Sends a POST command to move a specific servo valve."""
        if zone_id not in self._valves:
            return False
            
        self._valves[zone_id] = max(0.0, min(100.0, position))
        
        # Prepare POST data
        payload = {
            "valve_id": zone_id,
            "position": self._valves[zone_id]
        }
        
        try:
            r = httpx.post(self._get_url("/control/valve"), json=payload, timeout=self._timeout)
            if r.status_code == 200:
                self._connected = True
                return True
            else:
                self._connected = False
        except (httpx.RequestError, httpx.TimeoutException):
            self._connected = False
            
        return False

    def get_pump_state(self) -> dict:
        return {
            "speed": self._pump_speed,
            "status": self._pump_status,
            "current": 0.0  # Estimated if ESP32 does not support current sensing
        }

    def set_pump_state(self, status: str, speed: float) -> bool:
        """Sends POST command to trigger the relays/speed controllers."""
        self._pump_status = status
        self._pump_speed = max(0.0, min(100.0, speed))
        
        payload = {
            "status": self._pump_status,
            "speed": self._pump_speed
        }
        
        try:
            r = httpx.post(self._get_url("/control/pump"), json=payload, timeout=self._timeout)
            if r.status_code == 200:
                self._connected = True
                return True
            else:
                self._connected = False
        except (httpx.RequestError, httpx.TimeoutException):
            self._connected = False
            
        return False

    def get_connection_status(self) -> bool:
        """Queries the /ping endpoint or checks latest heartbeat."""
        try:
            r = httpx.get(self._get_url("/ping"), timeout=1.0)
            self._connected = (r.status_code == 200)
        except (httpx.RequestError, httpx.TimeoutException):
            self._connected = False
        return self._connected

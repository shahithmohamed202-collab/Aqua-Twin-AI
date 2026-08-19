import uuid
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional
from backend.models.pydantic_models import ControlCommand, CommandStatus, SourceType, EventLog
from backend.database.db_client import db_client
from backend.hardware.base import BaseHAL

LOGGER = logging.getLogger("services.control")

class ControlManager:
    def __init__(self):
        # In-memory reference to the active command being dispatched and verified
        self._active_command: Optional[ControlCommand] = None
        self._baseline_flow = 0.0
        self._dispatch_time = 0.0
        self._timeout_limit_s = 10.0  # 10 second timeout window for physical feedback

    def get_active_command(self) -> Optional[ControlCommand]:
        return self._active_command

    def create_command(self, zone_id: str, current_position: float, target_position: float, source: SourceType = SourceType.SIMULATED) -> ControlCommand:
        """Creates a new command in DRAFT state."""
        # Determine expected response
        if target_position < current_position:
            expected = f"Expect flow rate reduction in Zone {zone_id}"
        elif target_position > current_position:
            expected = f"Expect flow rate increase in Zone {zone_id}"
        else:
            expected = f"Expect no flow rate change in Zone {zone_id}"

        cmd = ControlCommand(
            command_id=uuid.uuid4().hex[:8].upper(),
            zone_id=zone_id,
            previous_position=current_position,
            target_position=target_position,
            created_at=datetime.now().isoformat(),
            status=CommandStatus.DRAFT,
            expected_response=expected,
            verification_status="PENDING",
            source=source
        )
        
        db_client.save_command(cmd)
        
        # Log event
        db_client.log_event(EventLog(
            event_id=uuid.uuid4().hex[:8].upper(),
            timestamp=datetime.now().isoformat(),
            severity="INFO",
            zone_id=zone_id,
            event_type="COMMAND_DRAFTED",
            message=f"Command {cmd.command_id} drafted: Zone {zone_id} valve {current_position}% -> {target_position}%"
        ))
        
        return cmd

    def submit_for_approval(self, command_id: str) -> Optional[ControlCommand]:
        cmd = db_client.get_command(command_id)
        if not cmd or cmd.status != CommandStatus.DRAFT:
            return None
            
        cmd.status = CommandStatus.PENDING_APPROVAL
        db_client.save_command(cmd)
        return cmd

    def reject_command(self, command_id: str) -> Optional[ControlCommand]:
        cmd = db_client.get_command(command_id)
        if not cmd or cmd.status != CommandStatus.PENDING_APPROVAL:
            return None
            
        cmd.status = CommandStatus.REJECTED
        db_client.save_command(cmd)
        
        # Log event
        db_client.log_event(EventLog(
            event_id=uuid.uuid4().hex[:8].upper(),
            timestamp=datetime.now().isoformat(),
            severity="WARNING",
            zone_id=cmd.zone_id,
            event_type="COMMAND_REJECTED",
            message=f"Command {cmd.command_id} was rejected during review."
        ))
        
        return cmd

    def approve_and_dispatch(self, command_id: str, hal: BaseHAL) -> Optional[ControlCommand]:
        """Approves a command, triggers the HAL, and transitions status to VERIFYING."""
        cmd = db_client.get_command(command_id)
        if not cmd or cmd.status != CommandStatus.PENDING_APPROVAL:
            LOGGER.warning(f"Cannot approve command {command_id} in state {cmd.status if cmd else 'None'}")
            return None

        # 1. Update status to APPROVED
        cmd.status = CommandStatus.APPROVED
        cmd.approved_at = datetime.now().isoformat()
        db_client.save_command(cmd)
        
        # Set as active command
        self._active_command = cmd
        
        # Record baseline flow for verification comparison
        sensor_data = hal.read_sensor_state()
        zone_flow_key = f"flow_{cmd.zone_id}"
        self._baseline_flow = float(sensor_data.get(zone_flow_key, 0.0))
        
        # 2. Transition to DISPATCHING
        self._active_command.status = CommandStatus.DISPATCHING
        db_client.save_command(self._active_command)
        
        # 3. Command the HAL
        success = hal.set_valve_position(cmd.zone_id, cmd.target_position)
        
        if success:
            # 4. Transition to ACKNOWLEDGED -> APPLIED -> VERIFYING
            self._active_command.status = CommandStatus.VERIFYING
            self._dispatch_time = time.time()
            db_client.save_command(self._active_command)
            
            db_client.log_event(EventLog(
                event_id=uuid.uuid4().hex[:8].upper(),
                timestamp=datetime.now().isoformat(),
                severity="INFO",
                zone_id=cmd.zone_id,
                event_type="COMMAND_DISPATCHED",
                message=f"Command {cmd.command_id} dispatched: Valve {cmd.zone_id} set to {cmd.target_position}%. Awaiting telemetry feedback."
            ))
        else:
            # Command dispatch failed (connection error)
            self._active_command.status = CommandStatus.DISPATCH_FAILED
            self._active_command.observed_response = "No response from actuator endpoint."
            self._active_command.verification_status = "FAILED"
            db_client.save_command(self._active_command)
            
            db_client.log_event(EventLog(
                event_id=uuid.uuid4().hex[:8].upper(),
                timestamp=datetime.now().isoformat(),
                severity="CRITICAL",
                zone_id=cmd.zone_id,
                event_type="DISPATCH_FAILED",
                message=f"Failed to dispatch command {cmd.command_id} to microcontroller. Endpoint offline."
            ))
            self._active_command = None

        return cmd

    def tick_verification(self, current_telemetry: Dict[str, float]) -> Optional[ControlCommand]:
        """
        Runs on each system update tick to verify physical feedback for active command.
        Transitions status to VERIFIED or VERIFICATION_FAILED based on flow metrics.
        """
        if not self._active_command or self._active_command.status != CommandStatus.VERIFYING:
            return None
            
        cmd = self._active_command
        zone_id = cmd.zone_id
        target = cmd.target_position
        prev = cmd.previous_position
        
        # Read current flow for target zone
        flow_key = f"flow_{zone_id}"
        current_flow = current_telemetry.get(flow_key, 0.0)
        
        # Determine duration since dispatch
        elapsed = time.time() - self._dispatch_time
        
        # Determine expectation
        expected_decrease = target < prev
        expected_increase = target > prev
        
        # Check difference from baseline flow
        flow_diff = current_flow - self._baseline_flow
        
        verified = False
        reason = ""
        
        if expected_decrease:
            # Flow must decrease by a noticeable margin (e.g. 0.15 L/min or 10% of baseline)
            decrease_margin = max(0.12, self._baseline_flow * 0.05)
            if flow_diff < -decrease_margin:
                verified = True
                reason = f"Flow decreased from baseline {self._baseline_flow:.2f} to {current_flow:.2f} L/min (Margin: {abs(flow_diff):.2f})"
        elif expected_increase:
            # Flow must increase by a margin
            increase_margin = max(0.12, self._baseline_flow * 0.05)
            if flow_diff > increase_margin:
                verified = True
                reason = f"Flow increased from baseline {self._baseline_flow:.2f} to {current_flow:.2f} L/min (Margin: {flow_diff:.2f})"
        else:
            # Expected NO_CHANGE
            if abs(flow_diff) < 0.1:
                verified = True
                reason = f"Flow remained stable near baseline {self._baseline_flow:.2f} L/min"

        if verified:
            # Success!
            cmd.status = CommandStatus.VERIFIED
            cmd.verification_status = "VERIFIED"
            cmd.observed_response = reason
            db_client.save_command(cmd)
            
            db_client.log_event(EventLog(
                event_id=uuid.uuid4().hex[:8].upper(),
                timestamp=datetime.now().isoformat(),
                severity="INFO",
                zone_id=zone_id,
                event_type="COMMAND_VERIFIED",
                message=f"Command {cmd.command_id} verified successfully: {reason}"
            ))
            
            self._active_command = None
            return cmd
            
        # Check if timeout window is exceeded
        if elapsed > self._timeout_limit_s:
            # Timeout failure!
            cmd.status = CommandStatus.VERIFICATION_FAILED
            cmd.verification_status = "FAILED"
            cmd.observed_response = f"Timeout: no matching flow rate response observed after {self._timeout_limit_s}s. Expected change not seen."
            db_client.save_command(cmd)
            
            db_client.log_event(EventLog(
                event_id=uuid.uuid4().hex[:8].upper(),
                timestamp=datetime.now().isoformat(),
                severity="CRITICAL",
                zone_id=zone_id,
                event_type="VERIFICATION_FAILED",
                message=f"Actuation verification failed for command {cmd.command_id}. Flow rate did not respond to valve change."
            ))
            
            self._active_command = None
            return cmd
            
        # If not verified and not timeout, it continues VERIFYING
        return None

# Singleton control manager
control_manager = ControlManager()

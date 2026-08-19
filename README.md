# AquaTwin — Smart Water Distribution Digital Twin

AquaTwin is an engineering-grade closed-loop Digital Twin prototype designed for small-scale gravity-driven and pump-boosted municipal water distribution systems. It implements an authoritative physical solver and continuous sensor quality verification loop to optimize supply equity and detect water losses.

---

## 🚀 Core Loop: Sense ➔ Trust ➔ Detect ➔ Simulate ➔ Recommend ➔ Approve ➔ Control ➔ Verify ➔ Feedback

AquaTwin bridges the gap between hardware telemetry and simulated hydraulics. The digital twin state operates authority on the server, continuously running this sequence:

```mermaid
graph TD
    A[Physical Network / HAL] -->|1. Sensor Readings| B[Sensor Ingestion & Validation]
    B -->|2. Range/Null Checks| C[Sensor Trust Engine]
    C -->|3. Grade Trust Scores & Flags| D[Authoritative Digital Twin State]
    D -->|4. Compute Flow Discrepancy| E[Water-Loss / Leak Detection]
    D -->|5. Grid-Search Evaluation| F[Constraint-Aware Optimizer]
    F -->|6. Recommend Valve Allocations| G[Engineer Operational Approval]
    G -->|7. Approve & Apply| H[Control Command Dispatcher]
    H -->|8. Control Actuators| A
    A -->|9. Pull Transient Flows| I[Closed-Loop Feedback Verifier]
    I -->|10. Check Expected Response| J[Mark VERIFIED or TIMEOUT]
```

---

## 🛠️ Key Mathematical Formulations

### 1. Steady-State Hydraulics
Instead of relying on simplified linear approximations ($Q = k \cdot V$), AquaTwin models physical hydraulic behavior utilizing pipe friction factors and orifice outlet constraints:

$$Q_{\text{main}} = \sqrt{\frac{S^2 (P_{\text{source\_ideal}} - P_{\text{outlet\_min}})}{1 + S^2 R_{\text{pipe}}}}$$

Where:
- $S = \sum C_{v\_z} + C_{\text{leak}}$ (Sum of active discharge coefficients and leak coefficient).
- $P_{\text{source\_ideal}} = P_{\text{grav}} + P_{\text{pump}}$ (Gravity head from tank + pump boost).
- $R_{\text{pipe}} = 0.045$ (Main trunk friction coefficient).
- $P_{\text{outlet\_min}} = 0.2$ bar (Reference atmospheric head).

### 2. Equal-Percentage Valve Characteristic
Valves are modeled using an exponential opening curve matching industrial butterfly valves:

$$C_v = C_{\text{max}} \cdot \frac{e^{3 \cdot x} - 1}{e^3 - 1}$$

Where $x = \text{position} / 100$.

### 3. Sensor Trust Grades
Each sensor reading begins with a trust score of $100\%$ and receives penalties for anomalies:
- **Soft limits violation**: $-15\%$ (Value slightly outside normal bounds).
- **Physical Inconsistency**: $-50\%$ (E.g., positive flow measured when a valve is closed or pump is off).
- **Stuck Sensor**: $-40\%$ (Value does not fluctuate at all over 5 cycles).
- **Stale telemetry**: Drops to $0\%$ (Marks sensor `OFFLINE` if no heartbeat is received in 15 seconds).

---

## 🗄️ SQLite Database Schema

The Digital Twin persists data across four structured relational tables:

1. **`telemetry_history`**: Records validated time-series sensor readings, trust scores, and anomaly justifications.
2. **`control_commands`**: Tracks command state machine history (`DRAFT` ➔ `PENDING_APPROVAL` ➔ `APPROVED` ➔ `DISPATCHING` ➔ `VERIFYING` ➔ `VERIFIED`/`TIMEOUT`).
3. **`event_logs`**: Logs critical warnings, sensor degradation alerts, and system configuration updates.
4. **`valve_calibration`**: Stores empirical flow-pressure data-points to calibrate zone discharge curves.

---

## 📡 API Interface Map

### Digital Twin State
- `GET /api/state` - Retrieves current authoritative Digital Twin states (tank level, pump speed, flow rates, alert messages, and network confidence).

### Adaptive Optimization
- `GET /api/recommendation` - Retrieves active rebalancing recommendations.
- `POST /api/control/approve/{command_id}` - Dispatches valve command verification.
- `POST /api/control/reject/{command_id}` - Rejects optimization command.
- `POST /api/control/create` - Drafts a manual valve command.

### Scenario Modeling
- `POST /api/simulation/whatif` - Solves network hydraulics for custom valve overrides, demands, or tank levels without impacting current system state.
- `POST /api/system/trigger-scenario` - Triggers deterministic demo failures in the Simulation driver.

---

## 💻 Setup Instructions

1. **Python Virtual Environment**:
   Ensure virtual dependencies are installed. In PowerShell:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. **Run Backend Server**:
   Start the FastAPI app locally:
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 5000
   ```

3. **Open UI**:
   Navigate to `http://127.0.0.1:5000/` in any modern web browser.

---

## ⚖️ Judge Demonstration Walkthrough

Use the **Judge Demo Sequence Controllers** located at the bottom of the overview dashboard to simulate real-world digital twin scenarios:

1. **Normal Balanced**: Resets the system. Pipes flow green and demand satisfaction is $100\%$.
2. **Zone Imbalance (USP)**:
   - Sets Zone B demand to 4.0 L/m while its valve is restricted to 20%.
   - Notice the orange/red alert banner.
   - Click **Review Allocations**. Notice that the optimizer recommends opening Zone B and throttling Zones A and C to rebalance resources.
   - Click **Approve & Apply**.
   - Navigate to the **Control Queue**. Observe the step-by-step progress tracking the slow valve transitions. Within seconds, the telemetry confirms the flow rate has changed and marks the command **VERIFIED**.
3. **Leak Outflow**:
   - Injects a water leak.
   - The Digital Twin detects a mismatch between main flow and zone flows.
   - After a 3-second temporal persistence verification, the water loss alert escalates to **POSSIBLE WATER LOSS**, warning the operator.
4. **Sensor Anomaly**:
   - Mocks a stuck sensor reading 0.0 L/m.
   - The Trust Engine detects flow contradiction (valves are open but flow is zero) and degrades the sensor trust to **SUSPICIOUS**, adjusting the network confidence.

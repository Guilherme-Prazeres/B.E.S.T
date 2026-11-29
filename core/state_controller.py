from PyQt6.QtCore import QObject, pyqtSignal

# The firmware sends one telemetry line every 50 ms (REPORT_INTERVAL_MS in the .ino)
REPORT_INTERVAL_MS = 50

class StateController(QObject):
    """
    Acompanha o estado da máquina e processa o fluxo de dados.
    """
    # Signal emitted when the FSM state changes
    state_changed = pyqtSignal(str)

    # Signal emitted when new telemetry arrives so other controllers can react
    telemetry_updated = pyqtSignal(float, float, float)

    # Status bar message for the operator: (text, is_error)
    message = pyqtSignal(str, bool)

    # Emitted when the count of lost telemetry lines changes
    lost_samples_changed = pyqtSignal(int)

    # For the serial monitor window: every line exactly as received / sent
    line_received = pyqtSignal(str)
    line_sent = pyqtSignal(str)

    # A firmware constant announced on connection: (name, value, unit)
    param_received = pyqtSignal(str, str, str)

    def __init__(self):
        super().__init__()
        self.current_state = "DISCONNECTED"

        self.latest_torque = 0.0
        self.latest_current = 0.0
        self.latest_voltage = 0.0

        # Only sent by firmware v3 and later; None with older firmware
        self.latest_time_ms = None
        self.latest_raw_current = None
        self.latest_raw_voltage = None

        self.lost_samples = 0
        self._previous_time_ms = None

    def notify(self, text, error=False):
        self.message.emit(text, error)

    def process_incoming_data(self, raw_string):
        """
        Parses the incoming string from Arduino. Accepted shapes:
          "STATE"                                    handshake / status
          "STATE,torque,current,voltage"             firmware v1 and v2
          "STATE,torque,current,voltage,millis,rawCurrent,rawVoltage"   firmware v3
          "PARAM,name,value,unit"                    firmware v3, on connection
        Anything else (malformed lines, the firmware's VCC / IZERO information
        lines) is dropped so the UI keeps the last good value.
        """
        self.line_received.emit(raw_string)

        parts = raw_string.split(',')
        new_state = parts[0].strip()

        # "PARAM,name,value,unit": a firmware constant, not a state
        if new_state == "PARAM":
            if len(parts) in (3, 4):
                unit = parts[3].strip() if len(parts) == 4 else ""
                self.param_received.emit(parts[1].strip(), parts[2].strip(), unit)
            return

        if not new_state or len(parts) not in (1, 4, 7):
            return

        telemetry = None
        extras = (None, None, None)
        if len(parts) >= 4:
            try:
                telemetry = (float(parts[1]), float(parts[2]), float(parts[3]))
                if len(parts) == 7:
                    extras = (int(parts[4]), float(parts[5]), float(parts[6]))
            except ValueError:
                return

        if self.update_state(new_state):
            # A state change can come with a legitimate pause (taring blocks the
            # firmware), so the gap check starts over.
            self._previous_time_ms = None
        if telemetry:
            self.latest_time_ms, self.latest_raw_current, self.latest_raw_voltage = extras
            self._check_timing(extras[0])
            self.update_telemetry(*telemetry)

    def _check_timing(self, time_ms):
        """Counts telemetry lines that never arrived, using the firmware timestamps."""
        previous, self._previous_time_ms = self._previous_time_ms, time_ms
        if time_ms is None or previous is None or time_ms < previous:
            return  # old firmware, first line, or the board restarted
        missing = round((time_ms - previous) / REPORT_INTERVAL_MS) - 1
        if missing > 0:
            self.lost_samples += missing
            self.lost_samples_changed.emit(self.lost_samples)

    def reset_lost_samples(self):
        self.lost_samples = 0
        self._previous_time_ms = None
        self.lost_samples_changed.emit(0)

    def update_state(self, new_state):
        """Updates the state and emits a signal only if it changed. Returns True if it did."""
        if self.current_state == new_state:
            return False
        self.current_state = new_state
        if new_state == "CONNECTING":
            self.reset_lost_samples()
        self.state_changed.emit(self.current_state)
        return True

    def update_telemetry(self, torque, current, voltage):
        """Stores the absolute latest data points and broadcasts them."""
        self.latest_torque = torque
        self.latest_current = current
        self.latest_voltage = voltage

        # Broadcast to any UI elements, plots, or loggers listening
        self.telemetry_updated.emit(torque, current, voltage)

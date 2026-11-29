from PyQt6.QtCore import QTimer

from core.analysis import TestRecord, compute_results
from core.main_window import TEST_STATES

READINGS_REFRESH_MS = 100  # reading cards repaint at 10 Hz so digits stay readable


class TelemetryController:
    def __init__(self, ui, com_controller, graph_controller, state_controller):
        self.ui = ui
        self.com_controller = com_controller
        self.graph_controller = graph_controller
        self.state_controller = state_controller

        self.ui.pauseButton.clicked.connect(self.pause)
        self.ui.tareButton.clicked.connect(self.tare_scale)

        self.state_controller.telemetry_updated.connect(self.update_telemetry)
        self.state_controller.state_changed.connect(self.handle_state_change)

        # Raw samples of the test in progress, split by phase. Results are
        # always recomputed from these, never from filtered or displayed data.
        self.record = TestRecord()
        self._previous_state = self.state_controller.current_state

        self._latest = None
        self._readings_timer = QTimer()
        self._readings_timer.setInterval(READINGS_REFRESH_MS)
        self._readings_timer.timeout.connect(self._refresh_readings)
        self._readings_timer.start()

        self.ui.set_readings(None)
        self.ui.set_results(None)

    def _refresh_readings(self):
        if self._latest is not None:
            self.ui.set_readings(self._latest)
            self._latest = None

    def pause(self):
        """Toggles between measuring (RUNNING) and paused (IDLE). The label follows the state."""
        if not self.com_controller.is_open:
            return
        if self.state_controller.current_state == "IDLE":
            self.com_controller.send_command("RUNNING")
        else:
            self.com_controller.send_command("IDLE")

    def tare_scale(self):
        if self.com_controller.is_open:
            self.com_controller.send_command("TARE")

    def handle_state_change(self, new_state):
        """Reacts to changes in the FSM state."""
        was_testing = self._previous_state in TEST_STATES
        self._previous_state = new_state

        if new_state in TEST_STATES:
            if not was_testing:
                self.record.clear()  # a new test starts
            else:
                self._show_results()  # a phase just ended: the rest points refine the Kt fit
        elif was_testing:
            self._show_results()  # test finished or stopped: final numbers

        if new_state == "DISCONNECTED":
            self._latest = None
            self.ui.set_readings(None)

    def update_telemetry(self, torque, current, voltage):
        """Called every time new telemetry data arrives from the StateController."""
        state = self.state_controller.current_state
        if state == "IDLE":
            return

        # 1. Reading cards (painted by the 10 Hz timer)
        self._latest = {"torque": torque, "current": current, "voltage": voltage}

        # 2. Update the graphs at the full rate
        sc = self.state_controller
        self.graph_controller.update_plots(
            torque, current, voltage, sc.latest_time_ms, sc.latest_raw_current, sc.latest_raw_voltage
        )

        # 3. Keep the raw sample for the test results
        if state in TEST_STATES:
            self.record.add(state, torque, current, voltage)
            if state == "PULLING":
                self._show_results()  # live update while the servo is pulling

    def _show_results(self):
        result = compute_results(self.record)
        if result["pulls"] == 0:
            self.ui.set_results(None)
            return

        pulls = result["pulls"]
        note = [f"Média de {pulls} tração" if pulls == 1 else f"Média de {pulls} trações"]
        if result["kt_method"] == "fit":
            note.append(f"Kt por ajuste linear (R² = {result['kt_r2']:.3f})")
        elif result["kt_method"] == "ratio":
            note.append("Kt pela razão torque ÷ corrente")
        self.ui.set_results(result["values"], " · ".join(note))

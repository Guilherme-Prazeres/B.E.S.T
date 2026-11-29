from PyQt6.QtCore import QTimer

from core.main_window import TEST_STATES

# (label, firmware command, implemented in firmware)
AVAILABLE_TESTS = [
    ("Torque máximo", "MAX_TORQUE_TEST", True),
    ("Fadiga — em breve", "FATIGUE_TEST", False),
    ("Descarga — em breve", "DISCHARGE_TEST", False),
]

# From the firmware timings: 0.3 + 0.6 + 0.5 s direction check, 1 s stabilize,
# 3 x 2 s pull, 3 x 15 s cooldown.
MAX_TORQUE_DURATION_S = 54
TOTAL_PULLS = 3

PHASE_SEGMENT = {"DIRECTION_CHECK": 0, "STARTING": 1, "PULLING": 2, "COOLDOWN": 3}


class TestController:
    def __init__(self, ui, com_controller, graph, state_controller):
        self.ui = ui
        self.com_controller = com_controller
        self.graph = graph
        self.state_controller = state_controller

        self.in_test = False
        self.confirmed = False  # True once the firmware itself reports a test phase
        self.stop_requested = False
        self.pull_count = 0
        self.seconds_left = 0

        combo = self.ui.testCombo
        for label, command, implemented in AVAILABLE_TESTS:
            combo.addItem(label, command)
            if not implemented:
                combo.model().item(combo.count() - 1).setEnabled(False)

        self.countdown = QTimer()
        self.countdown.setInterval(1000)
        self.countdown.timeout.connect(self._tick)

        self.state_controller.state_changed.connect(self.handle_state_change)
        self.ui.startTestButton.clicked.connect(self.on_button_clicked)

    def on_button_clicked(self):
        """The same button starts a test and stops the one in progress."""
        if self.state_controller.current_state in TEST_STATES:
            self.stop_test()
        else:
            self.start_test()

    def stop_test(self):
        """Asks the firmware to abort. It answers by going to IDLE."""
        if self.stop_requested or not self.com_controller.is_open:
            return
        self.stop_requested = True
        self.com_controller.send_command("STOP")
        self.countdown.stop()
        self.ui.phaseTimeLabel.clear()
        self.ui.phaseCaption.setText("Parando…")
        self.ui.set_stop_pending()

    def start_test(self):
        command = self.ui.testCombo.currentData()
        if not command or not self.com_controller.is_open:
            return

        self.state_controller.notify("")
        self.graph.reset_plots()
        self.ui.set_results({})
        self.in_test = True
        self.confirmed = False
        self.stop_requested = False
        self.pull_count = 0
        self.seconds_left = MAX_TORQUE_DURATION_S

        self.com_controller.send_command(command)

        self.ui.phaseBox.show()
        self._update_time_label()
        self.countdown.start()
        # Lock the controls right away; the firmware confirms this state on its next line
        self.state_controller.update_state("DIRECTION_CHECK")

    def handle_state_change(self, new_state):
        """Follows the test phases reported by the firmware."""
        if new_state in TEST_STATES:
            self.in_test = True
            # DIRECTION_CHECK is also set locally on click, so it does not count as confirmation
            if new_state != "DIRECTION_CHECK":
                self.confirmed = True
            if new_state == "PULLING":
                self.pull_count = min(self.pull_count + 1, TOTAL_PULLS)
            self.ui.phaseBox.show()
            self.ui.phaseProgress.set_active(PHASE_SEGMENT[new_state])
            if self.stop_requested:
                return  # keep "Parando…" until the firmware lands in IDLE
            self.ui.phaseCaption.setText({
                "DIRECTION_CHECK": "Verificação de direção",
                "STARTING": "Estabilização",
                "PULLING": f"Tração {self.pull_count} de {TOTAL_PULLS}",
                "COOLDOWN": "Resfriamento",
            }[new_state])
        elif self.in_test and new_state == "IDLE" and self.stop_requested:
            self._finish("Interrompido")
            self.state_controller.notify("Ensaio interrompido. Retome para voltar a medir.")
        elif self.in_test and self.confirmed and new_state == "IDLE":
            # The firmware lands in IDLE when the test finishes
            self._finish("Concluído")
            self.state_controller.notify("Ensaio concluído. Retome para voltar a medir.")
        elif self.in_test and new_state == "DISCONNECTED":
            self._finish("Interrompido")

    def _finish(self, caption):
        self.in_test = False
        self.stop_requested = False
        self.countdown.stop()
        if caption == "Concluído":
            self.ui.phaseProgress.set_done()
        self.ui.phaseCaption.setText(caption)
        self.ui.phaseTimeLabel.clear()

    def _tick(self):
        self.seconds_left = max(0, self.seconds_left - 1)
        self._update_time_label()

    def _update_time_label(self):
        self.ui.phaseTimeLabel.setText(f"~{self.seconds_left} s restantes" if self.seconds_left else "Finalizando…")

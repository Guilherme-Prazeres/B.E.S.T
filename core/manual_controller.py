from PyQt6.QtCore import QTimer

# Must match PWM_MIN / PWM_MAX in the firmware: 0% -> 2000 µs, 100% -> 1000 µs
PULSE_AT_0 = 2000
PULSE_AT_100 = 1000
SEND_INTERVAL_MS = 50


class ManualController:
    def __init__(self, ui, com_controller):
        self.ui = ui
        self.com_controller = com_controller
        self._last_sent = None

        # Limits how often SERVO commands go out while the slider is dragged
        self._throttle = QTimer()
        self._throttle.setSingleShot(True)
        self._throttle.setInterval(SEND_INTERVAL_MS)
        self._throttle.timeout.connect(self._flush)

        self.ui.servoSlider.valueChanged.connect(self.on_value_changed)
        self.ui.presetGroup.idClicked.connect(self.on_preset)

        self._sync_labels(self.ui.servoSlider.value())

    def on_value_changed(self, value):
        self._sync_labels(value)
        if not self._throttle.isActive():
            self._flush()

    def on_preset(self, value):
        # Always resend on a preset click, even if the slider is already there
        self._last_sent = None
        self.ui.servoSlider.setValue(value)
        self._sync_presets()
        self._flush()

    def _sync_presets(self):
        value = self.ui.servoSlider.value()
        for preset, button in self.ui.presetButtons.items():
            button.setChecked(preset == value)

    def _sync_labels(self, value):
        pulse = PULSE_AT_0 + (PULSE_AT_100 - PULSE_AT_0) * value / 100
        self.ui.servoValueLabel.setText(f"{value} %")
        self.ui.servoPulseLabel.setText(f"{pulse:.0f} µs")
        self._sync_presets()

    def _flush(self):
        value = self.ui.servoSlider.value()
        if value == self._last_sent:
            return
        self._last_sent = value
        # Format the string as "SERVO,<value>". Example: "SERVO,0.50"
        self.com_controller.send_command(f"SERVO,{value / 100.0:.2f}")
        self._throttle.start()

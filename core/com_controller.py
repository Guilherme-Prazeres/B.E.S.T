import serial
import serial.tools.list_ports
from PyQt6.QtCore import QTimer

from core.main_window import BAUD_RATE, TEST_STATES

HANDSHAKE_TIMEOUT_MS = 5000
NO_PORTS_TEXT = "Nenhuma porta encontrada"


class COMController:
    """"Lida com a comunicação com a maquina"""
    def __init__(self, ui, state_controller):
        self.ui = ui
        self.state_controller = state_controller
        self.serial_connection = None
        self.port_name = ""

        self.update_ports()

        self.ui.refreshPortsButton.clicked.connect(self.update_ports)
        self.ui.connectButton.clicked.connect(self.toggle_connection)

        self.read_timer = QTimer()
        self.read_timer.timeout.connect(self.read_serial_data)

        self.handshake_timer = QTimer()
        self.handshake_timer.timeout.connect(self.send_handshake)

        # Gives up if the bench never answers the handshake
        self.handshake_timeout = QTimer()
        self.handshake_timeout.setSingleShot(True)
        self.handshake_timeout.timeout.connect(self.on_handshake_timeout)

        self.state_controller.state_changed.connect(self.handle_init_COM)

    @property
    def is_open(self):
        return bool(self.serial_connection and self.serial_connection.is_open)

    def handle_init_COM(self, new_state):
        """Reacts to state changes to manage the handshake."""
        if new_state == "ACK_CONNECT":
            self.handshake_timer.stop()
            self.handshake_timeout.stop()
        elif new_state == "INIT_COMPLETE":
            self.send_command("RUNNING")

    def send_handshake(self):
        if self.is_open:
            try:
                self.serial_connection.write(b'C')
                self.state_controller.line_sent.emit("C")
            except (serial.SerialException, OSError):
                self.disconnect(f"Conexão perdida com {self.port_name}.", error=True)

    def on_handshake_timeout(self):
        if self.state_controller.current_state == "CONNECTING":
            self.disconnect(
                f"A bancada não respondeu em {self.port_name}. Verifique o cabo e o firmware.",
                error=True,
            )

    def update_ports(self):
        combo = self.ui.portCombo
        combo.clear()
        ports = sorted(serial.tools.list_ports.comports(), key=lambda p: p.device)
        for port in ports:
            description = port.description or ""
            # Windows repeats the device name inside the description: "USB-SERIAL CH340 (COM4)"
            description = description.replace(f"({port.device})", "").strip()
            text = f"{port.device} · {description}" if description and description != "n/a" else port.device
            combo.addItem(text, port.device)
            combo.setItemData(combo.count() - 1, text, 3)  # 3 = Qt.ItemDataRole.ToolTipRole

        has_ports = bool(ports)
        if not has_ports:
            combo.addItem(NO_PORTS_TEXT, "")
        combo.setProperty("hasPorts", has_ports)
        disconnected = self.state_controller.current_state == "DISCONNECTED"
        combo.setEnabled(has_ports and disconnected)
        self.ui.connectButton.setEnabled(has_ports or not disconnected)
        self.ui.connectButton.setToolTip("" if has_ports else "Nenhuma porta serial encontrada")

    def toggle_connection(self):
        if self.state_controller.current_state == "DISCONNECTED":
            self.connect()
        else:
            self.disconnect()

    def connect(self):
        port = self.ui.portCombo.currentData()
        if not port:
            self.ui.flag_port_error()
            self.state_controller.notify("Selecione uma porta", error=True)
            return

        try:
            self.serial_connection = serial.Serial(port, BAUD_RATE, timeout=0)
        except serial.SerialException:
            self.ui.flag_port_error()
            self.state_controller.notify(
                f"Não foi possível abrir {port}. A porta está em uso por outro programa?", error=True
            )
            return

        self.port_name = port
        self.ui.set_port_info(port)
        self.state_controller.notify("")
        self.state_controller.update_state("CONNECTING")

        self.read_timer.start(20)
        self.handshake_timer.start(500)
        self.handshake_timeout.start(HANDSHAKE_TIMEOUT_MS)

    def disconnect(self, message="", error=False):
        self.read_timer.stop()
        self.handshake_timer.stop()
        self.handshake_timeout.stop()

        if self.serial_connection:
            try:
                # Never leave the servo cycling with nobody watching it
                if self.serial_connection.is_open and self.state_controller.current_state in TEST_STATES:
                    self.serial_connection.write(b"STOP\n")
                    self.serial_connection.flush()
                    self.state_controller.line_sent.emit("STOP")
                self.serial_connection.close()
            except (serial.SerialException, OSError):
                pass
        self.serial_connection = None

        self.state_controller.update_state("DISCONNECTED")
        self.state_controller.notify(message, error)

    def send_command(self, command):
        if self.is_open:
            try:
                formatted_message = f"{command}\n"
                self.serial_connection.write(formatted_message.encode('utf-8'))
                self.state_controller.line_sent.emit(command)
            except (serial.SerialException, OSError):
                # Disconnects if the cable was pulled during a write
                self.disconnect(f"Conexão perdida com {self.port_name}.", error=True)

    def read_serial_data(self):
        """Reads incoming data and passes it straight to the StateController."""
        if self.is_open:
            try:
                # If the USB is disconnected, checking in_waiting will raise an exception
                while self.serial_connection.in_waiting > 0:
                    line = self.serial_connection.readline().decode('utf-8', errors='ignore').strip()
                    if line:
                        self.state_controller.process_incoming_data(line)
                    if not self.is_open:
                        return
            except (serial.SerialException, OSError):
                # This triggers when the Arduino is physically disconnected
                self.disconnect(f"Conexão perdida com {self.port_name}.", error=True)

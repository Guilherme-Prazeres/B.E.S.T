import sys
from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from core import icons
from core.com_controller import COMController
from core.graph_controller import GraphController
from core.main_window import MainWindow
from core.manual_controller import ManualController
from core.serial_monitor import SerialMonitorWindow
from core.state_controller import StateController
from core.telemetry_controller import TelemetryController
from core.test_controller import TestController
from core.theme import build_qss

APP_VERSION = "2.0.0"

# --- PyInstaller Path Fix ---
def get_base_path():
    """ Get absolute path to resource, works for dev and for PyInstaller """
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        # Running as compiled executable
        return Path(sys._MEIPASS)
    else:
        # Running as a normal Python script
        return Path(__file__).resolve().parent

MAIN_DIR = get_base_path()
UI_DIR = MAIN_DIR / "UI"

icon_path = str(UI_DIR / "icon_best.ico")


class AppWindow(MainWindow):
    def __init__(self):
        super().__init__(APP_VERSION)

        self.state_controller = StateController()
        self.state_controller.state_changed.connect(self.apply_state)
        self.state_controller.message.connect(self.show_message)
        self.state_controller.lost_samples_changed.connect(self.set_lost_samples)

        # Created before the serial port is ever opened, so it logs from the first byte
        self.serial_monitor = SerialMonitorWindow(self, self.state_controller)
        self.monitorButton.clicked.connect(self.serial_monitor.open)

        self.com_controller = COMController(self, self.state_controller)

        self.manual_controller = ManualController(self, self.com_controller)
        self.graph_controller = GraphController(self, self.state_controller)
        self.telemetry_controller = TelemetryController(self, self.com_controller, self.graph_controller, self.state_controller)
        self.test_controller = TestController(self, self.com_controller, self.graph_controller, self.state_controller)

    def closeEvent(self, event):
        self.com_controller.disconnect()
        super().closeEvent(event)


if __name__ == "__main__":

    if sys.platform == "win32":
        import ctypes
        myappid = 'daq_hub.best.1_0' # Arbitrary unique string
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)

    try:
        import pyi_splash
        # Fecha a imagem de carregamento pois a janela principal já está pronta
        pyi_splash.close()
    except ImportError:
        # Se rodar direto pelo uv/python (sem compilar), ele ignora e segue a vida
        pass

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(build_qss(icons.chevron_file()))
    app.setWindowIcon(QIcon(icon_path))
    window = AppWindow()
    window.show()
    sys.exit(app.exec())
